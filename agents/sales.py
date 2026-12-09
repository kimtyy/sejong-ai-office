"""
매출 분석 에이전트 모듈.
매출 데이터에서 이동평균선·전주 대비 증감률·요일별 평균·원가율 통계를 계산하고,
LLM 해석 또는 API 실패 시 규칙 기반 폴백 결과를 반환한다.
"""

from __future__ import annotations

import json
from typing import Optional

import pandas as pd

from .core import AgentResult, ask_llm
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

    # guests가 NaN인 날은 제외하고 합산, 전부 NaN이면 None
    valid_guests = last7["guests"].dropna()
    recent_guests = int(valid_guests.sum()) if len(valid_guests) > 0 else None

    return {
        "데이터모드": current_mode(),
        "기간": f"{df['date'].min().date()} ~ {df['date'].max().date()}",
        "최근1주_매출": int(last7["sales"].sum()),
        "전주_매출": int(prev7["sales"].sum()),
        "전주대비_증감률(%)": round((last7["sales"].sum() / max(prev7["sales"].sum(), 1) - 1) * 100, 1),
        "이동평균": ma,
        "이평선_신호": cross,
        "요일별_평균매출": {k: int(v) for k, v in by_wd.items() if not pd.isna(v)},
        "최근30일_원가율(%)": cost_ratio,
        "최근1주_손님수": recent_guests,
    }


def sales_agent(req: dict) -> AgentResult:
    """매출 통계를 바탕으로 LLM에게 사장님용 3~4줄 해석을 요청한다."""
    stats = sales_stats()
    prompt = f"""당신은 소상공인 매장의 매출 분석가입니다.
아래 통계를 보고 사장님이 바로 이해할 수 있게 3~4줄로 해석하세요.
숫자는 '만원' 단위로 반올림하고, 이동평균선 신호와 원가율에 대한 판단을 꼭 포함하세요.
[매장] {get_store_name()}
[사장님 요청] {req.get('task', '')}
[통계] {json.dumps(stats, ensure_ascii=False)}"""
    insight = ask_llm(prompt)
    return AgentResult(
        agent="sales",
        success=True,
        data={"stats": stats, "insight": insight},
        message="매출 분석 완료",
    )


def sales_fallback(req: dict, err: str) -> AgentResult:
    """LLM 호출 실패 시 AI 해석 없이 핵심 통계 요약만 반환하는 폴백 함수."""
    stats = sales_stats()
    cost_str = f"{stats['최근30일_원가율(%)']}%" if stats["최근30일_원가율(%)"] is not None else "산출 불가"
    insight = (
        f"최근 1주 매출 {stats['최근1주_매출']/10000:.0f}만원 "
        f"(전주 대비 {stats['전주대비_증감률(%)']:+.1f}%). "
        f"이평선 신호: {stats['이평선_신호']}. 최근 원가율 {cost_str}."
    )
    return AgentResult(
        agent="sales",
        success=True,
        data={"stats": stats, "insight": insight},
        message="AI 해석 없이 통계만 제공 (폴백)",
        error=err,
    )
