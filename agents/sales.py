"""
매출 분석 에이전트 모듈.
매출 데이터에서 이동평균선·전주 대비 증감률·요일별 평균·원가율 통계를 계산하고,
LLM 해석 또는 API 실패 시 규칙 기반 폴백 결과를 반환한다.
"""

from __future__ import annotations

import json
import re
from typing import List, Optional

import pandas as pd

from .core import AgentResult, ask_llm, log
from .datasource import current_mode, get_daily, get_purchases
from .store_config import open_weekdays, weekday_ko
from .store_profile import get_store_name


def sales_stats(
    df: Optional[pd.DataFrame] = None,
    purchases: Optional[pd.DataFrame] = None,
) -> dict:
    """매출·매입 데이터프레임에서 주요 경영 지표와 이동평균선 신호를 계산한다."""
    if df is None:
        df = get_daily()
    if purchases is None:
        purchases = get_purchases()

    df = df.sort_values("date").reset_index(drop=True)
    s = df.set_index("date")["sales"]

    # 5일, 20일, 60일 이동평균 계산
    ma = {
        f"ma{n}": int(s.rolling(n).mean().iloc[-1])
        for n in (5, 20, 60)
        if len(s) >= n
    }

    # 매장 설정의 영업 요일 수(7 - 휴무일 수)를 1주 기준으로 계산
    open_wds = open_weekdays()
    open_days = max(len(open_wds), 1)
    last7 = df.tail(open_days)
    prev7 = df.iloc[-(open_days * 2):-open_days]

    # 매장 설정의 영업 요일 순서대로 평균 매출 정렬 (천 원 단위 반올림)
    wd_labels = [weekday_ko(i) for i in open_wds]
    by_wd = df.groupby("weekday")["sales"].mean().reindex(wd_labels).round(-3)

    # 5일선과 20일선 교차 신호 판별
    cross = None
    if len(s) >= 21:
        m5, m20 = s.rolling(5).mean(), s.rolling(20).mean()
        if m5.iloc[-2] <= m20.iloc[-2] and m5.iloc[-1] > m20.iloc[-1]:
            cross = "골든크로스 (단기 상승 전환)"
        elif m5.iloc[-2] >= m20.iloc[-2] and m5.iloc[-1] < m20.iloc[-1]:
            cross = "데드크로스 (단기 하락 전환)"
        else:
            cross = "5일선이 20일선 위" if m5.iloc[-1] > m20.iloc[-1] else "5일선이 20일선 아래"

    # 최근 30일(달력 기준) 원가율: 재료비(alcohol + food_ingredients) 합 ÷ 같은 기간 순매출 합
    # 휴무일이나 매출 없는 날의 매입도 분자에 포함
    end_date = df["date"].max()
    start_date = end_date - pd.Timedelta(days=29)
    recent_sales_sum = df[(df["date"] >= start_date) & (df["date"] <= end_date)]["sales"].sum()
    material_cats = {"alcohol", "food_ingredients"}
    if not purchases.empty:
        recent_mat_sum = purchases[
            (purchases["date"] >= start_date)
            & (purchases["date"] <= end_date)
            & (purchases["category"].isin(material_cats))
        ]["amount"].sum()
    else:
        recent_mat_sum = 0
    cost_ratio = round(float(recent_mat_sum) / float(recent_sales_sum) * 100, 1) if recent_sales_sum > 0 else None

    # guests가 NaN인 날은 제외하고 합산(포스기 계산 건수), 전부 NaN이면 None
    valid_guests = last7["guests"].dropna()
    recent_checks = int(valid_guests.sum()) if len(valid_guests) > 0 else None
    valid_prev_guests = prev7["guests"].dropna()
    prev_checks = int(valid_prev_guests.sum()) if len(valid_prev_guests) > 0 else None

    recent_sales_won = int(last7["sales"].sum())
    prev_sales_won = int(prev7["sales"].sum())
    avg_per_check_disp = (
        f"약 {recent_sales_won / recent_checks / 10000:.1f}만원"
        if (recent_checks is not None and recent_checks > 0)
        else None
    )

    def _fmt_man(won: float) -> str:
        return f"{won / 10000:.1f}만원"

    by_wd_dict = {k: int(v) for k, v in by_wd.items() if not pd.isna(v)}

    return {
        "데이터모드": current_mode(),
        "기간": f"{df['date'].min().date()} ~ {df['date'].max().date()}",
        "최근1주_매출": recent_sales_won,
        "전주_매출": prev_sales_won,
        "최근1주_매출_표시": _fmt_man(recent_sales_won),
        "전주_매출_표시": _fmt_man(prev_sales_won),
        "전주대비_증감률(%)": round((recent_sales_won / max(prev_sales_won, 1) - 1) * 100, 1),
        "이동평균": ma,
        "이동평균_표시": {k: _fmt_man(v) for k, v in ma.items()},
        "이평선_신호": cross,
        "요일별_평균매출": by_wd_dict,
        "요일별_평균매출_표시": {k: _fmt_man(v) for k, v in by_wd_dict.items()},
        "최근30일_원가율(%)": cost_ratio,
        "최근1주_계산건수": recent_checks,
        "전주_계산건수": prev_checks,
        "건당_평균_표시": avg_per_check_disp,
    }


def _stats_based_insight(stats: dict) -> str:
    """통계 표시용 값만으로 안전한 기본 매출 해석 문장을 생성한다."""
    cost_str = f"{stats['최근30일_원가율(%)']}%" if stats.get("최근30일_원가율(%)") is not None else "산출 불가"
    parts = [
        f"최근 1주 매출은 {stats['최근1주_매출_표시']}으로 전주({stats['전주_매출_표시']}) 대비 {stats['전주대비_증감률(%)']:+.1f}%입니다.",
        f"이동평균선 신호는 '{stats['이평선_신호']}'이며, 최근 30일 원가율은 {cost_str}입니다.",
    ]
    rc = stats.get("최근1주_계산건수")
    pc = stats.get("전주_계산건수")
    avg_c = stats.get("건당_평균_표시")
    if rc is not None:
        if pc is not None:
            parts.append(f"최근 1주 계산 건수는 {rc}건(전주 {pc}건), 건당 평균은 {avg_c}입니다.")
        else:
            parts.append(f"최근 1주 계산 건수는 {rc}건, 건당 평균은 {avg_c}입니다.")
    return " ".join(parts)


def _allowed_man_values(stats: dict) -> List[float]:
    """stats의 표시용 금액 문자열에서 허용되는 만원 단위 실수 목록을 추출한다."""
    vals: List[float] = []
    texts: List[str] = []
    for k in ("최근1주_매출_표시", "전주_매출_표시", "건당_평균_표시"):
        if stats.get(k):
            texts.append(str(stats[k]))
    for dkey in ("이동평균_표시", "요일별_평균매출_표시"):
        d = stats.get(dkey) or {}
        if isinstance(d, dict):
            texts.extend(str(v) for v in d.values())
    for t in texts:
        for m in re.finditer(r"(\d+(?:,\d+)*(?:\.\d+)?)\s*만", t):
            vals.append(float(m.group(1).replace(",", "")))
    return vals


def _validate_sales_insight(insight: str, stats: dict) -> str:
    """LLM 답변의 'N만원' 숫자가 통계 표시용 값과 어긋나면 경고 후 통계 기반 문장으로 대체한다."""
    allowed = _allowed_man_values(stats)
    for m in re.finditer(r"(\d+(?:,\d+)*(?:\.\d+)?)\s*만\s*원?", insight):
        num = float(m.group(1).replace(",", ""))
        if not any(abs(num - a) <= 0.15 for a in allowed):
            log(f"⚠️ sales: 금액 단위 불일치 감지 ({m.group(0)}) → 통계 기반 문장으로 대체")
            return _stats_based_insight(stats)
    # '손님 수' 표현이 남아 있으면 '계산 건수'로 정리
    cleaned = re.sub(r"손님\s*수", "계산 건수", insight)
    return cleaned


def sales_agent(req: dict) -> AgentResult:
    """매출 통계를 바탕으로 LLM에게 사장님용 3~4줄 해석을 요청한다."""
    stats = sales_stats()
    # 원 단위 숫자를 빼고 코드가 만든 만원 표시용 값만 LLM에 전달
    llm_stats = {
        "데이터모드": stats["데이터모드"],
        "기간": stats["기간"],
        "최근1주_매출_표시": stats["최근1주_매출_표시"],
        "전주_매출_표시": stats["전주_매출_표시"],
        "전주대비_증감률(%)": stats["전주대비_증감률(%)"],
        "이동평균_표시": stats["이동평균_표시"],
        "이평선_신호": stats["이평선_신호"],
        "요일별_평균매출_표시": stats["요일별_평균매출_표시"],
        "최근30일_원가율(%)": stats["최근30일_원가율(%)"],
        "최근1주_계산건수": stats["최근1주_계산건수"],
        "전주_계산건수": stats["전주_계산건수"],
        "건당_평균_표시": stats["건당_평균_표시"],
    }
    prompt = f"""당신은 소상공인 매장의 매출 분석가입니다.
아래 [통계]를 보고 사장님이 바로 이해할 수 있게 3~4줄로 해석하세요.

[규칙]
1. 금액은 [통계]의 표시용 값('○○.○만원')을 그대로 옮겨 쓰고, 직접 계산하거나 단위를 변환하지 마세요.
2. 이동평균선 신호와 원가율에 대한 판단을 꼭 포함하세요.
3. 계산 건수를 '손님 수'라고 부르지 마세요. 계산 건수가 많다/적다 판단은 전주 계산 건수와 비교한 숫자가 있을 때만 말하세요.

[매장] {get_store_name()}
[사장님 요청] {req.get('task', '')}
[통계] {json.dumps(llm_stats, ensure_ascii=False)}"""
    raw_insight = ask_llm(prompt)
    insight = _validate_sales_insight(raw_insight, stats)
    return AgentResult(
        agent="sales",
        success=True,
        data={"stats": stats, "insight": insight},
        message="매출 분석 완료",
    )


def sales_fallback(req: dict, err: str) -> AgentResult:
    """LLM 호출 실패 시 AI 해석 없이 핵심 통계 요약만 반환하는 폴백 함수."""
    stats = sales_stats()
    insight = _stats_based_insight(stats)
    return AgentResult(
        agent="sales",
        success=True,
        data={"stats": stats, "insight": insight},
        message="AI 해석 없이 통계만 제공 (폴백)",
        error=err,
    )
