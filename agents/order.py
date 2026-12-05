"""
발주 제안 에이전트 모듈.
Open-Meteo 날씨 예보와 매장 매출 통계를 결합해 권장 발주 품목을 제안하며,
날씨 API 실패 시 평년 기온으로 대체하고 LLM 실패 시 규칙 기반 발주표를 반환한다.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import List

from pydantic import BaseModel, Field

from .core import LAT, LON, AgentResult, ask_llm, log
from .datasource import get_top_menus
from .sales import sales_stats
from .store_profile import get_order_catalog


class OrderItem(BaseModel):
    """개별 발주 품목 형식"""

    item: str = Field(description="품목명 (발주 가능 품목 목록에 있는 이름 그대로)")
    qty: int = Field(description="권장 수량 (정수, max_qty 이하)")
    unit: str = Field(description="발주 단위 (발주 가능 품목 목록의 unit 그대로)")
    reason: str = Field(description="근거 한 줄")


class OrderPlan(BaseModel):
    """발주 제안 전체 응답 형식"""

    summary: str = Field(description="발주 방향 한 줄 요약")
    items: List[OrderItem]


def get_weather(days: int = 4) -> List[dict]:
    """Open-Meteo 무료 API(키 불필요)로 가평 날씨 예보를 가져온다."""
    import requests

    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={LAT}&longitude={LON}&daily=temperature_2m_max,temperature_2m_min,"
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
        d = date.today() + timedelta(days=i)
        hi, lo = normal[d.month]
        out.append({"날짜": str(d), "최고": hi, "최저": lo, "강수확률": None, "비고": "평년값(추정)"})
    return out


def order_agent(req: dict) -> AgentResult:
    """날씨 예보와 매출 통계를 바탕으로 LLM에게 발주 계획을 요청한다."""
    weather_source = "Open-Meteo 실시간 예보"
    try:
        weather = get_weather()
    except Exception as e:  # noqa: BLE001  - 도구 단위 폴백
        log(f"⚠️ order: 날씨 API 실패 → 평년 기온으로 대체 ({type(e).__name__})")
        weather, weather_source = seasonal_weather_guess(), "평년 기온(날씨 API 실패로 대체)"

    stats = sales_stats()
    catalog = get_order_catalog()
    top_menus_df = get_top_menus(days=28, n=15)
    top_menus = top_menus_df.to_dict(orient="records")
    from langchain_core.output_parsers import PydanticOutputParser

    parser = PydanticOutputParser(pydantic_object=OrderPlan)
    prompt = f"""당신은 수제맥주 펍의 발주 담당 비서입니다.
날씨 예보와 매출 통계, 최근 4주 인기 메뉴 판매량을 보고 이번 영업일들을 위한 발주를 5~6개 품목으로 제안하세요.
금·토 매출이 높고 군 장병 손님이 많습니다. 추울수록 따뜻한 안주, 더울수록 라거 소비가 늘어납니다.
반드시 아래 [발주 가능 품목 목록]에 있는 품목만, unit 단위로, max_qty 이하로 제안하세요.
목록에 없는 품목은 절대 제안하지 마세요.
[발주 가능 품목 목록] {json.dumps(catalog, ensure_ascii=False)}
[최근 4주 많이 팔린 메뉴] {json.dumps(top_menus, ensure_ascii=False)}
[요청] {req.get('task', '')}
[날씨({weather_source})] {json.dumps(weather, ensure_ascii=False)}
[요일별 평균매출] {json.dumps(stats['요일별_평균매출'], ensure_ascii=False)}
[이평선 신호] {stats['이평선_신호']}
{parser.get_format_instructions()}"""
    plan = parser.parse(ask_llm(prompt))

    # LLM 응답을 코드로 검증 (목록 외 품목 제거, 최대 수량 초과 조정)
    catalog_map = {c["item"]: c for c in catalog}
    validated_items = []
    adjustments = []

    for it in plan.items:
        if it.item not in catalog_map:
            log(f"⚠️ order: 목록에 없는 품목 제거: {it.item}")
            adjustments.append(f"제거: {it.item} (목록에 없는 품목)")
            continue

        spec = catalog_map[it.item]
        qty = int(it.qty)
        if qty > spec["max_qty"]:
            log(f"⚠️ order: 최대 수량 초과로 조정: {it.item} ({qty} → {spec['max_qty']})")
            adjustments.append(f"조정: {it.item} ({qty} → {spec['max_qty']} {spec['unit']}, max_qty 초과)")
            qty = spec["max_qty"]
        elif qty < 1:
            log(f"⚠️ order: 최소 수량 미만으로 조정: {it.item} ({qty} → 1)")
            adjustments.append(f"조정: {it.item} ({qty} → 1 {spec['unit']}, 최소 수량 미만)")
            qty = 1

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
        fb.data["adjustments"] = adjustments
        return fb

    return AgentResult(
        agent="order",
        success=True,
        data={
            "weather": weather,
            "weather_source": weather_source,
            "plan": {"summary": plan.summary, "items": validated_items},
            "adjustments": adjustments,
        },
        message="발주 제안 완료",
    )


def order_fallback(req: dict, err: str) -> AgentResult:
    """LLM 호출 실패 시 이동평균 추세를 반영한 규칙 기반 기본 발주표를 반환한다."""
    stats = sales_stats()
    up = "상승" in str(stats["이평선_신호"]) or "위" in str(stats["이평선_신호"])
    k = 1.15 if up else 1.0
    items = [
        {"item": "설맥 라거 케그", "qty": min(round(3 * k), 6), "unit": "통(20L)", "reason": "주말 매출 비중 최다"},
        {"item": "현리 IPA 케그", "qty": min(round(1 * k), 3), "unit": "통(20L)", "reason": "꾸준한 판매"},
        {"item": "냉동 치킨", "qty": min(round(8 * k), 15), "unit": "팩(1kg)", "reason": "대표 안주"},
        {"item": "감자튀김", "qty": min(round(4 * k), 8), "unit": "봉(2kg)", "reason": "회전율 높음"},
    ]
    return AgentResult(
        agent="order",
        success=True,
        data={
            "weather": seasonal_weather_guess(),
            "weather_source": "평년값",
            "plan": {"summary": "기본 발주표 (AI 없이 규칙 기반)", "items": items},
            "adjustments": [],
        },
        message="규칙 기반 기본 발주표 제공 (폴백)",
        error=err,
    )
