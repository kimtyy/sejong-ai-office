"""
발주 제안 에이전트 모듈.
Open-Meteo 날씨 예보, 매출 통계, 매장 이벤트, 인기 메뉴 판매량을 근거로
발주 가능 품목 목록 범위 내에서 발주를 제안하고 코드로 수량 검증 및 총액을 계산한다.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import pandas as pd
from pydantic import BaseModel, Field

from .core import AgentResult, ask_llm, log, today_kst
from .datasource import get_events, get_liquor_orders, get_purchases, get_top_menus
from .faults import FAULTS
from .sales import sales_stats
from .store_config import get_config
from .store_profile import get_order_catalog


class OrderItem(BaseModel):
    """개별 발주 품목 형식"""

    item: str = Field(description="품목명 (발주 가능 품목 목록에 있는 이름 그대로)")
    qty: int = Field(description="권장 수량 (정수, max_qty 이하)")
    unit: str = Field(description="발주 단위 (발주 가능 품목 목록의 unit 그대로)")
    reason: str = Field(description="데이터 기반 근거 한 줄 (평소 주문량 대비 증감 사유 포함)")


class OrderPlan(BaseModel):
    """발주 제안 전체 응답 형식"""

    summary: str = Field(description="발주 방향 한 줄 요약")
    items: List[OrderItem]


def get_weather(days: int = 4) -> List[dict]:
    """Open-Meteo 무료 API(키 불필요)로 매장 위치의 날씨 예보를 가져온다."""
    if FAULTS.get("weather"):
        raise ConnectionError("시연용 고장")

    import requests

    cfg = get_config()
    lat = cfg.get("lat", 37.5665)
    lon = cfg.get("lon", 126.9780)
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}&daily=temperature_2m_max,temperature_2m_min,"
        "precipitation_probability_max&timezone=Asia%2FSeoul&forecast_days=" + str(days)
    )
    r = requests.get(url, timeout=8)
    r.raise_for_status()
    d = r.json()["daily"]
    return [
        {
            "날짜": d["time"][i],
            "최고": d["temperature_2m_max"][i],
            "최저": d["temperature_2m_min"][i],
            "강수확률": d["precipitation_probability_max"][i],
        }
        for i in range(len(d["time"]))
    ]


def seasonal_weather_guess(days: int = 4) -> List[dict]:
    """날씨 API 실패 시 폴백: 월별 평년 기온으로 대체한다."""
    normal = {
        1: (-1, -12),
        2: (3, -9),
        3: (10, -3),
        4: (18, 4),
        5: (24, 10),
        6: (28, 16),
        7: (29, 21),
        8: (30, 21),
        9: (26, 14),
        10: (20, 6),
        11: (11, -1),
        12: (3, -8),
    }
    out = []
    for i in range(days):
        d = today_kst() + timedelta(days=i)
        hi, lo = normal[d.month]
        out.append({"날짜": str(d), "최고": hi, "최저": lo, "강수확률": None, "비고": "평년값(추정)"})
    return out


def _serialize_events() -> List[dict]:
    """매장 이벤트 DataFrame을 프롬프트 전달용 딕셔너리 목록으로 변환한다."""
    df = get_events()
    if df.empty:
        return []
    out = []
    for _, row in df.head(10).iterrows():
        out.append(
            {
                "start_date": str(row["start_date"].date()) if hasattr(row["start_date"], "date") else str(row["start_date"]),
                "end_date": str(row["end_date"].date()) if hasattr(row["end_date"], "date") else str(row["end_date"]),
                "title": str(row["title"]),
                "type": str(row["type"]),
                "impact": str(row["impact"]),
            }
        )
    return out


def _parse_ordered_weeks(raw) -> Tuple[Optional[int], Optional[int]]:
    """'15주 중 13주', '13/15', 정수 등 다양한 ordered_weeks 표현을 (주문주수, 전체주수)로 해석한다."""
    if raw is None:
        return None, None
    if isinstance(raw, (int, float)):
        return int(raw), 15
    text = str(raw).strip()
    m_ko = re.search(r"(\d+)\s*주\s*중\s*(\d+)", text)
    if m_ko:
        return int(m_ko.group(2)), int(m_ko.group(1))
    m_slash = re.search(r"(\d+)\s*/\s*(\d+)", text)
    if m_slash:
        return int(m_slash.group(1)), int(m_slash.group(2))
    nums = re.findall(r"\d+", text)
    if len(nums) == 1:
        return int(nums[0]), 15
    return None, None


def _is_frequent_item(spec: dict) -> bool:
    """전체 기간의 절반 이상 주문한 기본 품목인지 판별한다."""
    cnt, total = _parse_ordered_weeks(spec.get("ordered_weeks"))
    if cnt is None or not total:
        return False
    return cnt >= (total / 2)


def _is_infrequent_item(spec: dict) -> bool:
    """전체 기간의 절반 미만으로 주문한 비정기 품목인지 판별한다."""
    cnt, total = _parse_ordered_weeks(spec.get("ordered_weeks"))
    if cnt is None or not total:
        return False
    return cnt < (total / 2)


def _parse_typical_upper(raw) -> Optional[int]:
    """typical 값('3~5', '1', 2 등)에서 평소 주문량 상한(int)을 추출한다."""
    if raw is None:
        return None
    nums = re.findall(r"\d+", str(raw))
    if not nums:
        return None
    return max(int(n) for n in nums)


def _is_item_mentioned_in_request(item_name: str, req_task: str) -> bool:
    """사장님 요청문에 해당 품목 이름이 직접 포함되어 있는지 확인한다."""
    if not req_task or not item_name:
        return False
    if item_name in req_task:
        return True
    # '진로 20병'처럼 수량/단위가 붙은 품목명일 경우 앞쪽 핵심 브랜드명(2글자 이상)도 확인
    first_token = item_name.split("(")[0].strip().split()[0]
    return len(first_token) >= 2 and first_token in req_task


def _has_upcoming_up_event(days: int = 14) -> bool:
    """오늘(KST)~days일 이내 시작하는 매장 사정 중 impact가 'up'인 일정이 있는지 확인한다."""
    df = get_events()
    if df.empty:
        return False
    today = today_kst()
    horizon = today + timedelta(days=days)
    for _, row in df.iterrows():
        if str(row.get("impact", "")).strip().lower() != "up":
            continue
        sd = row["start_date"].date() if hasattr(row["start_date"], "date") else date.fromisoformat(str(row["start_date"])[:10])
        recurring = bool(row.get("recurring_yearly", False))
        candidates = [sd]
        if recurring:
            candidates = []
            for yr in (today.year, today.year + 1):
                try:
                    candidates.append(sd.replace(year=yr))
                except ValueError:
                    candidates.append(sd.replace(year=yr, day=28))
        if any(today <= c <= horizon for c in candidates):
            return True
    return False


def _get_recent_alcohol_weekly_avg(weeks: int = 8) -> Optional[int]:
    """최근 N주 동안 category='alcohol' 매입의 주별 합계 평균을 계산한다."""
    purchases = get_purchases()
    if purchases.empty:
        return None
    alc = purchases[purchases["category"] == "alcohol"].copy()
    if alc.empty:
        return None
    end_date = alc["date"].max()
    start_date = end_date - pd.Timedelta(days=weeks * 7 - 1)
    recent = alc[(alc["date"] >= start_date) & (alc["date"] <= end_date)]
    if recent.empty:
        return None
    weekly_sums = recent.groupby(recent["date"].dt.to_period("W"))["amount"].sum()
    if weekly_sums.empty:
        return None
    return int(round(float(weekly_sums.mean())))


def _get_liquor_order_history(max_orders: int = 8) -> Tuple[Optional[int], str, List[dict], Optional[dict]]:
    """liquor_order_items에서 최근 8회 발주 평균과 최근 2회 발주 내역을 가져온다.
    조회 실패 시 purchases 기반으로 대체하고 참고용 기준 문구를 반환한다.
    """
    try:
        df = get_liquor_orders()
        if not df.empty:
            by_date = df.groupby("date")["amount"].sum().sort_index()
            recent_dates = by_date.tail(max_orders)
            avg = int(round(float(recent_dates.mean())))
            basis = "부가세 포함, 보증금 제외"

            # 최근 발주 2회(최신순) 상세 구성
            last_two_dates = list(by_date.tail(2).index)[::-1]
            recent_two: List[dict] = []
            for dt in last_two_dates:
                sub = df[df["date"] == dt]
                items = [
                    {
                        "name": str(r["name"]),
                        "quantity": int(r["quantity"]),
                        "amount": int(round(float(r["amount"]))),
                    }
                    for _, r in sub.iterrows()
                ]
                recent_two.append(
                    {
                        "date": str(dt.date()) if hasattr(dt, "date") else str(dt)[:10],
                        "items": items,
                        "total": int(round(float(sub["amount"].sum()))),
                    }
                )
            last_order = recent_two[0] if recent_two else None
            return avg, basis, recent_two, last_order
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ order: liquor_order_items 조회 실패 → purchases 기준으로 대체 ({type(e).__name__})")

    fallback_avg = _get_recent_alcohol_weekly_avg(weeks=max_orders)
    return fallback_avg, "(부가세 제외·보증금 차감, 참고용)", [], None


def _evaluate_cost_warning(total_cost: int, recent_weekly_avg: Optional[int]) -> Optional[str]:
    """발주 총액이 최근 8회 발주 평균의 130%를 넘으면 경고 문구를 생성하고 로그를 남긴다."""
    if not recent_weekly_avg or recent_weekly_avg <= 0:
        return None
    if total_cost > recent_weekly_avg * 1.3:
        over_pct = round((total_cost / recent_weekly_avg - 1) * 100)
        warning = f"평소(주 평균 {recent_weekly_avg:,}원)보다 {over_pct}% 많음"
        log(f"⚠️ order: 발주 총액 경고 — {warning} (제안 총액 {total_cost:,}원)")
        return warning
    return None


def _calc_total_cost(items: List[dict], catalog_map: Dict[str, dict]) -> Tuple[int, List[str]]:
    """코드로 발주 총액(qty × unit_price 합)을 계산하고 단가가 없는 품목을 별도로 반환한다."""
    total_cost = 0
    price_excluded: List[str] = []

    for it in items:
        spec = catalog_map.get(it["item"], {})
        unit_price = spec.get("unit_price")
        if unit_price is not None and unit_price > 0:
            price = int(unit_price)
            cost = int(it["qty"]) * price
            it["unit_price"] = price
            it["cost"] = cost
            total_cost += cost
        else:
            it["unit_price"] = None
            it["cost"] = None
            price_excluded.append(it["item"])

    return total_cost, price_excluded


def order_agent(req: dict) -> AgentResult:
    """날씨·매출 통계·이벤트·인기 메뉴 데이터를 근거로 발주 계획을 제안하고 코드로 검증한다."""
    weather_source = "Open-Meteo 실시간 예보"
    try:
        weather = get_weather()
    except Exception as e:  # noqa: BLE001  - 도구 단위 폴백
        log(f"⚠️ order: 날씨 API 실패 → 평년 기온으로 대체 ({type(e).__name__})")
        weather, weather_source = seasonal_weather_guess(), "평년 기온(날씨 API 실패로 대체)"

    stats = sales_stats()
    cfg = get_config()
    history_label = str(cfg.get("order_history_label") or "거래처 발주")
    catalog = get_order_catalog()
    top_menus = get_top_menus(days=28, n=15).to_dict(orient="records")
    events = _serialize_events()
    frequent_items = [c["item"] for c in catalog if _is_frequent_item(c)]
    recent_weekly_avg, avg_basis, recent_two_orders, last_order = _get_liquor_order_history(max_orders=8)
    avg_text = f"{recent_weekly_avg:,}원 ({avg_basis})" if recent_weekly_avg is not None else "산출 불가"

    from langchain_core.output_parsers import PydanticOutputParser

    parser = PydanticOutputParser(pydantic_object=OrderPlan)
    prompt = f"""당신은 소상공인 매장의 발주 담당 비서입니다.
아래 제공된 실제 데이터(매출 통계, 매장 이벤트, 날씨, 인기 메뉴, 최근 발주 내역, 발주 가능 품목 목록)만 근거로 발주 품목을 제안하세요.
[규칙]
1. 반드시 [발주 가능 품목 목록]에 있는 품목만, unit 단위로, max_qty 이하로 제안하세요. 목록에 없는 품목은 절대 제안하지 마세요.
2. 각 품목은 catalog의 typical(평소 주문량)과 [최근 발주 2회 내역]을 기준으로 삼고, 지난 발주와 비교해 수량을 늘리거나 줄인 이유(요일별 평균매출, 이평선 신호, 전주 대비 증감률, 매장 이벤트, 날씨, 인기 메뉴 등)를 reason에 구체적으로 쓰세요.
3. 절반 이상 주문한 자주 주문 품목([자주 주문 기본 품목])은 데이터상 줄일 이유가 없으면 typical 수량으로 기본 포함하세요. 만약 자주 주문 품목을 빼는 경우에는 summary나 근거에 그 이유를 명확히 적으세요.
4. ordered_weeks가 전체 기간(15주)의 절반 미만인 품목은 기본 포함하지 마세요. 재고가 떨어질 명확한 데이터 근거가 있을 때만 포함하세요.
5. 발주 총액이 [최근 8회 {history_label} 평균]과 비슷하도록 수량을 조정하세요. 평균을 크게 넘길 경우 그 이유를 reason에 명확히 쓰세요.
6. 데이터에 없는 손님층·요일 특성·매장 특징을 절대 지어내지 마세요.
7. 모든 설명과 reason은 한국어로 작성하세요.

[발주 가능 품목 목록] {json.dumps(catalog, ensure_ascii=False)}
[자주 주문 기본 품목 (절반 이상 주문)] {json.dumps(frequent_items, ensure_ascii=False)}
[최근 8회 {history_label} 평균] {avg_text}
[최근 발주 2회 내역] {json.dumps(recent_two_orders, ensure_ascii=False)}
[요청] {req.get('task', '')}
[날씨({weather_source})] {json.dumps(weather, ensure_ascii=False)}
[요일별 평균매출] {json.dumps(stats['요일별_평균매출'], ensure_ascii=False)}
[전주 대비 증감률(%)] {stats['전주대비_증감률(%)']}
[이평선 신호] {stats['이평선_신호']}
[매장 이벤트] {json.dumps(events, ensure_ascii=False)}
[최근 4주 많이 팔린 메뉴] {json.dumps(top_menus, ensure_ascii=False)}
{parser.get_format_instructions()}"""
    # 발주 에이전트는 결과 흔들림을 줄이기 위해 temperature=0.1 적용
    plan = parser.parse(ask_llm(prompt, temperature=0.1))

    # LLM 응답을 코드로 강제 검증
    # 1) 목록 외 품목 제거
    # 2) ordered_weeks 절반 미만 품목 제외 (사장님 요청문에 직접 언급된 경우만 유지)
    # 3) typical 상한 초과 시 상한으로 낮춤 (골든크로스 또는 다가오는 impact='up' 이벤트 시 max_qty까지 허용)
    req_task = str(req.get("task") or "")
    is_golden_cross = "골든크로스" in str(stats.get("이평선_신호") or "")
    allow_max_qty = is_golden_cross or _has_upcoming_up_event(days=14)

    catalog_map = {c["item"]: c for c in catalog}
    validated_items = []
    adjusted_items = []

    for it in plan.items:
        if it.item not in catalog_map:
            log(f"⚠️ order: 목록에 없는 품목 제거: {it.item}")
            adjusted_items.append(f"제거: {it.item} (목록에 없는 품목)")
            continue

        spec = catalog_map[it.item]

        if _is_infrequent_item(spec) and not _is_item_mentioned_in_request(it.item, req_task):
            log(f"⚠️ order: 자주 주문하지 않는 품목 제외: {it.item}")
            adjusted_items.append(f"제외: {it.item} (주문 빈도 절반 미만)")
            continue

        qty = int(it.qty)
        max_qty = int(spec.get("max_qty", 0))
        if max_qty > 0 and qty > max_qty:
            log(f"⚠️ order: 최대 수량 초과로 조정: {it.item} ({qty} → {max_qty})")
            adjusted_items.append(f"조정: {it.item} ({qty} → {max_qty} {spec['unit']}, max_qty 초과)")
            qty = max_qty
        elif qty < 1:
            log(f"⚠️ order: 최소 수량 미만으로 조정: {it.item} ({qty} → 1)")
            adjusted_items.append(f"조정: {it.item} ({qty} → 1 {spec['unit']}, 최소 수량 미만)")
            qty = 1

        if not allow_max_qty:
            typical_upper = _parse_typical_upper(spec.get("typical"))
            if typical_upper is not None and qty > typical_upper:
                log(f"⚠️ order: 평소 주문 상한 초과로 조정: {it.item} ({qty} → {typical_upper})")
                adjusted_items.append(
                    f"조정: {it.item} ({qty} → {typical_upper} {spec['unit']}, 평소 상한 초과)"
                )
                qty = typical_upper

        validated_items.append(
            {
                "item": it.item,
                "qty": qty,
                "unit": spec["unit"],
                "reason": it.reason,
            }
        )

    # 검증 후 남은 품목이 없으면 기본 발주표(폴백)로 대체
    if not validated_items:
        log("⚠️ order: 검증 후 남은 품목이 0개 → 기본 발주표(폴백)로 대체")
        fb = order_fallback(req, "검증 후 유효한 발주 품목 없음")
        fb.used_fallback = True
        fb.data["adjusted_items"] = adjusted_items
        fb.data["adjustments"] = adjusted_items
        return fb

    # 자주 주문하는 기본 품목이 발주 목록에서 빠졌는지 코드 검증 및 로그 기록
    selected_names = {it["item"] for it in validated_items}
    missing_frequent = [name for name in frequent_items if name not in selected_names]
    if missing_frequent:
        log(f"⚠️ order: 자주 주문 품목 누락 확인 필요: {', '.join(missing_frequent)}")

    # 발주 총액은 LLM이 아니라 코드로 계산하고, 최근 8회 발주 평균과 비교해 경고 점검
    total_cost, price_excluded = _calc_total_cost(validated_items, catalog_map)
    cost_warning = _evaluate_cost_warning(total_cost, recent_weekly_avg)

    return AgentResult(
        agent="order",
        success=True,
        data={
            "weather": weather,
            "weather_source": weather_source,
            "plan": {"summary": plan.summary, "items": validated_items},
            "total_cost": total_cost,
            "recent_weekly_avg": recent_weekly_avg,
            "avg_basis": avg_basis,
            "last_order": last_order,
            "cost_warning": cost_warning,
            "price_excluded_items": price_excluded,
            "missing_frequent_items": missing_frequent,
            "adjusted_items": adjusted_items,
            "adjustments": adjusted_items,
        },
        message="발주 제안 완료",
    )


def order_fallback(req: dict, err: str) -> AgentResult:
    """LLM 호출 실패 시 발주 목록의 typical(평소 주문량)과 이평선 추세를 반영한 규칙 기반 발주표를 반환한다."""
    stats = sales_stats()
    up = "상승" in str(stats["이평선_신호"]) or "위" in str(stats["이평선_신호"])
    k = 1.15 if up else 1.0

    try:
        catalog = get_order_catalog()
    except FileNotFoundError:
        return AgentResult(
            agent="order",
            success=False,
            data={
                "weather": seasonal_weather_guess(),
                "weather_source": "평년값",
                "plan": {"summary": "발주 목록 파일 없음으로 기본 발주표 생성 불가", "items": []},
                "total_cost": 0,
                "price_excluded_items": [],
                "adjustments": [],
            },
            message="발주 목록 파일 없음 (폴백)",
            error=err,
        )

    catalog_map = {c["item"]: c for c in catalog}
    items = []
    for spec in catalog:
        # ordered_weeks가 전체 기간의 절반 미만이면 기본 발주표에서는 제외
        cnt, total = _parse_ordered_weeks(spec.get("ordered_weeks"))
        if cnt is not None and total and cnt < (total / 2):
            continue

        max_qty = int(spec.get("max_qty", 0))
        base_qty = int(spec.get("typical") or max(1, round(max_qty * 0.5)) or 1)
        qty = max(1, round(base_qty * k))
        if max_qty > 0:
            qty = min(qty, max_qty)

        items.append(
            {
                "item": spec["item"],
                "qty": qty,
                "unit": spec["unit"],
                "reason": "평소 주문량(typical) 및 이평선 추세 반영 (규칙 기반)",
            }
        )
        if len(items) >= 5:
            break

    total_cost, price_excluded = _calc_total_cost(items, catalog_map)
    recent_weekly_avg, avg_basis, _, last_order = _get_liquor_order_history(max_orders=8)
    cost_warning = _evaluate_cost_warning(total_cost, recent_weekly_avg)

    return AgentResult(
        agent="order",
        success=True,
        data={
            "weather": seasonal_weather_guess(),
            "weather_source": "평년값",
            "plan": {"summary": "기본 발주표 (AI 없이 규칙 기반)", "items": items},
            "total_cost": total_cost,
            "recent_weekly_avg": recent_weekly_avg,
            "avg_basis": avg_basis,
            "last_order": last_order,
            "cost_warning": cost_warning,
            "price_excluded_items": price_excluded,
            "adjusted_items": [],
            "adjustments": [],
        },
        message="규칙 기반 기본 발주표 제공 (폴백)",
        error=err,
    )
