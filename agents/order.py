"""
발주 제안 에이전트 모듈.
Open-Meteo 날씨 예보, 매출 통계, 매장 이벤트, 인기 메뉴 판매량을 근거로
발주 가능 품목 목록 범위 내에서 발주를 제안하고 코드로 수량 검증 및 총액을 계산한다.
"""

from __future__ import annotations

import json
import math
import re
import statistics
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import pandas as pd
from pydantic import BaseModel, Field

from .core import AgentResult, ask_llm, log, today_kst
from .datasource import get_daily, get_events, get_liquor_orders, get_purchases, get_top_menus
from .faults import FAULTS
from .sales import sales_stats
from .store_config import get_config, next_order, open_weekdays, weekday_ko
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


def _parse_typical_range(raw) -> Tuple[Optional[int], Optional[int]]:
    """typical 값('3~5', '1', 2 등)에서 (하한, 상한) 튜플을 추출한다."""
    if raw is None:
        return None, None
    nums = [int(n) for n in re.findall(r"\d+", str(raw))]
    if not nums:
        return None, None
    return min(nums), max(nums)


def _parse_typical_upper(raw) -> Optional[int]:
    """typical 값('3~5', '1', 2 등)에서 평소 주문량 상한(int)을 추출한다."""
    _, upper = _parse_typical_range(raw)
    return upper


def _extract_requested_qty(item_name: str, req_task: str) -> Optional[int]:
    """사장님 요청문에 특정 품목의 수량(예: '참이슬 6박스', '진로 2')이 직접 지정됐으면 추출한다."""
    if not req_task or not item_name:
        return None
    candidates = [item_name]
    first_tok = item_name.split("(")[0].strip().split()[0]
    if len(first_tok) >= 2 and first_tok not in candidates:
        candidates.append(first_tok)
    for token in candidates:
        m = re.search(rf"{re.escape(token)}\s*(?:[:×xX]\s*)?(\d+)\s*(?:박스|케그|kg|팩|봉|개|통)?", req_task)
        if m:
            val = int(m.group(1))
            if val > 0:
                return val
    return None


def _norm_item_key(name: str) -> str:
    """영수증 품목명과 카탈로그 품목명을 비교하기 위해 공백·괄호·공통 단위를 정규화한다."""
    s = str(name).lower()
    s = re.sub(r"\([^)]*\)", "", s)
    s = re.sub(r"[\s_\-]", "", s)
    s = s.replace("생맥주", "생").replace("병맥주", "맥주")
    return s


def _history_matches_item(hist_name: str, catalog_item: str) -> bool:
    """거래처 영수증 품목명(hist_name)이 카탈로그 품목(catalog_item)에 해당하는지 판별한다."""
    if str(hist_name).strip() == str(catalog_item).strip():
        return True
    hn = _norm_item_key(hist_name)
    cn = _norm_item_key(catalog_item)
    if not hn or not cn:
        return False
    if hn == cn:
        return True
    # '카스생20l' == '카스생20l', '참이슬후레쉬' in '참이슬후레쉬'
    if hn in cn or cn in hn:
        # '생' vs '병' 혼동 방지 (예: 카스생20L vs 카스병맥주500)
        if ("생" in cn) != ("생" in hn):
            return False
        return True
    # '카스맥주(중,유)' vs '카스 병맥주 500 (중)' 같이 '500' 유무만 다른 경우
    if "카스" in hn and "카스" in cn and ("생" not in hn) and ("생" not in cn):
        return True
    return False


def _recent_4w_weekly_sales_avg(daily: pd.DataFrame) -> Optional[float]:
    """최근 4주 실제 주간 매출 평균을 계산한다."""
    if daily is None or daily.empty:
        return None
    df = daily.sort_values("date")
    open_days = max(len(open_weekdays()), 1)
    need = open_days * 4
    if len(df) < open_days:
        return None
    tail = df.tail(min(len(df), need))
    weeks = max(len(tail) / open_days, 1.0)
    return float(tail["sales"].sum()) / weeks


def _short_unit(unit: str) -> str:
    """단위 문자열에서 괄호 설명을 빼고 짧은 단위를 돌려준다. 예: '박스(30병)' -> '박스'."""
    return str(unit or "").split("(")[0].strip()


def _format_trend_note(
    trend_pct: Optional[float],
    adjust: int,
    decided_items: Optional[List[dict]] = None,
) -> str:
    """5일선 대비 20일선 추세 보정 설명 문구를 실제로 바뀐 품목 기준으로 생성한다."""
    if trend_pct is None:
        return "이동평균 데이터가 부족해 기본 수량을 유지했어요."
    if adjust == 0:
        return f"최근 5일 평균이 20일 평균 대비 {trend_pct:+.1f}%로 변동 폭이 작아 기본 수량을 유지했어요."

    if adjust < 0:
        prefix = f"최근 5일 평균이 20일 평균보다 {abs(trend_pct):.1f}% 낮아 "
        if decided_items is None:
            return prefix + "1단계 줄였어요."
        changed = [
            d for d in decided_items
            if int(d.get("final_qty", d.get("qty", 0))) < int(d.get("base_qty", d.get("final_qty", 0)))
        ]
        if not changed:
            return prefix + "줄이려 했지만, 모든 품목이 평소 최소 수량이라 그대로예요."
        parts = [
            f"{d['item']} {int(d['base_qty']) - int(d.get('final_qty', d.get('qty', 0)))}{_short_unit(d.get('unit', ''))}"
            for d in changed
        ]
        body = ", ".join(parts) + " 줄였어요."
        if len(changed) < len(decided_items):
            return prefix + body + " 나머지는 평소 최소 수량이라 그대로예요."
        return prefix + body

    prefix = f"최근 5일 평균이 20일 평균보다 {abs(trend_pct):.1f}% 높아 "
    if decided_items is None:
        return prefix + "1단계 늘렸어요."
    changed = [
        d for d in decided_items
        if int(d.get("final_qty", d.get("qty", 0))) > int(d.get("base_qty", d.get("final_qty", 0)))
    ]
    if not changed:
        return prefix + "늘리려 했지만, 모든 품목이 평소 최대 수량이라 그대로예요."
    parts = [
        f"{d['item']} {int(d.get('final_qty', d.get('qty', 0))) - int(d['base_qty'])}{_short_unit(d.get('unit', ''))}"
        for d in changed
    ]
    body = ", ".join(parts) + " 늘렸어요."
    if len(changed) < len(decided_items):
        return prefix + body + " 나머지는 평소 최대 수량이라 그대로예요."
    return prefix + body


STOCK_OPTIONS: Tuple[str, ...] = ("보통", "넉넉함", "거의 없음")

_STOCK_ALIASES: Dict[str, str] = {
    "보통": "보통",
    "그대로": "보통",
    "넉넉함": "넉넉함",
    "재고 넉넉함": "넉넉함",
    "충분": "넉넉함",
    "재고 충분": "넉넉함",
    "거의 없음": "거의 없음",
    "재고 거의 없음": "거의 없음",
    "없음": "거의 없음",
    "재고 없음": "거의 없음",
}

_STOCK_DISPLAY_LABELS: Dict[str, str] = {
    "보통": "보통",
    "넉넉함": "재고 넉넉함",
    "거의 없음": "재고 거의 없음",
}


def apply_stock(items: List[dict], choices: Dict[str, str]) -> List[dict]:
    """사장님이 선택한 품목별 재고 상태(3단계)에 따라 최종 발주 수량(user_qty)을 계산하는 순수 함수.

    규칙:
      - 보통(기본): final_qty 유지
      - 넉넉함: 0 (이번엔 건너뜀)
      - 거의 없음: final_qty + 1 (max_qty > 0이면 max_qty 이하)
    """
    choices = choices or {}
    out: List[dict] = []
    for raw in items:
        it = dict(raw)
        name = str(it.get("item", ""))
        base_final = int(it.get("final_qty", it.get("qty", 0)))
        max_qty = int(it.get("max_qty") or 0)

        raw_choice = str(choices.get(name, "보통") or "보통").strip()
        choice = _STOCK_ALIASES.get(raw_choice, "보통")

        if choice == "넉넉함":
            user_qty = 0
        elif choice == "거의 없음":
            user_qty = base_final + 1
            if max_qty > 0:
                user_qty = min(user_qty, max_qty)
        else:
            user_qty = base_final

        unit_price = it.get("unit_price")
        price_val = int(unit_price) if (unit_price is not None and int(unit_price) > 0) else None
        it["final_qty"] = base_final
        it["stock_choice"] = choice
        it["user_qty"] = user_qty
        it["user_cost"] = (user_qty * price_val) if price_val is not None else None
        out.append(it)
    return out


def build_final_order(
    stocked_items: List[dict],
    extra_items: Optional[List[dict]] = None,
    custom_items: Optional[List[dict]] = None,
) -> Dict:
    """재고 반영 품목 + 가끔 주문 품목 + 직접 추가 품목을 합쳐 최종 주문표와 비교 데이터를 만든다."""
    final_items: List[dict] = []
    changed_lines: List[str] = []
    comparison_rows: List[dict] = []
    total_cost = 0
    unpriced_items: List[str] = []

    for it in stocked_items:
        name = str(it.get("item", ""))
        unit = str(it.get("unit", ""))
        app_qty = int(it.get("final_qty", it.get("qty", 0)))
        user_qty = int(it.get("user_qty", app_qty))
        choice = str(it.get("stock_choice", "보통"))
        choice_disp = _STOCK_DISPLAY_LABELS.get(choice, choice)
        unit_price = it.get("unit_price")
        price_val = int(unit_price) if (unit_price is not None and int(unit_price) > 0) else None
        cost_val = (user_qty * price_val) if price_val is not None else None

        if user_qty != app_qty:
            changed_lines.append(f"{name} {app_qty} → {user_qty} ({choice_disp})")

        comparison_rows.append(
            {
                "품목": name,
                "앱 제안": app_qty,
                "재고 선택": choice_disp,
                "최종": user_qty,
                "단가": price_val if price_val is not None else "",
                "금액": cost_val if cost_val is not None else "",
            }
        )

        if user_qty > 0:
            if cost_val is not None:
                total_cost += cost_val
            else:
                unpriced_items.append(name)
            final_items.append(
                {
                    "item": name,
                    "unit": unit,
                    "qty": user_qty,
                    "unit_price": price_val,
                    "cost": cost_val,
                    "source": "제안",
                }
            )

    for ext in extra_items or []:
        qty = int(ext.get("qty", 0))
        if qty <= 0:
            continue
        name = str(ext.get("item", "")).strip()
        if not name:
            continue
        unit = str(ext.get("unit", ""))
        unit_price = ext.get("unit_price")
        price_val = int(unit_price) if (unit_price is not None and int(unit_price) > 0) else None
        cost_val = (qty * price_val) if price_val is not None else None

        changed_lines.append(f"{name} 0 → {qty} (가끔 품목 추가)")
        comparison_rows.append(
            {
                "품목": name,
                "앱 제안": 0,
                "재고 선택": "가끔 품목 추가",
                "최종": qty,
                "단가": price_val if price_val is not None else "",
                "금액": cost_val if cost_val is not None else "",
            }
        )
        if cost_val is not None:
            total_cost += cost_val
        else:
            unpriced_items.append(name)
        final_items.append(
            {
                "item": name,
                "unit": unit,
                "qty": qty,
                "unit_price": price_val,
                "cost": cost_val,
                "source": "가끔 품목",
            }
        )

    for cus in custom_items or []:
        qty = int(cus.get("qty", 0))
        name = str(cus.get("item", "")).strip()
        if qty <= 0 or not name:
            continue
        unit = str(cus.get("unit", "")).strip()
        changed_lines.append(f"{name} 0 → {qty} (직접 추가)")
        comparison_rows.append(
            {
                "품목": name,
                "앱 제안": 0,
                "재고 선택": "직접 추가",
                "최종": qty,
                "단가": "",
                "금액": "",
            }
        )
        unpriced_items.append(name)
        final_items.append(
            {
                "item": name,
                "unit": unit,
                "qty": qty,
                "unit_price": None,
                "cost": None,
                "source": "직접 추가",
            }
        )

    return {
        "final_items": final_items,
        "changed_lines": changed_lines,
        "comparison_rows": comparison_rows,
        "total_cost": total_cost,
        "unpriced_count": len(unpriced_items),
        "unpriced_items": unpriced_items,
    }


def format_order_sms(
    final_items: List[dict],
    cfg: Optional[Dict] = None,
    today: Optional[date] = None,
    target_order: Optional[Dict] = None,
) -> str:
    """거래처에 보낼 발주 문자 형식을 생성한다."""
    c = cfg or get_config()
    cur = today or today_kst()
    store_name = str(c.get("store_name") or "매장").strip()
    supplier = str(c.get("supplier") or "거래처").strip()

    no = target_order if target_order is not None else next_order(today=cur, cfg=c)
    order_wd = int(no.get("order_weekday", 2)) % 7
    raw_odt = no.get("order_date")
    if isinstance(raw_odt, date):
        order_dt = raw_odt
    elif isinstance(raw_odt, str) and len(raw_odt) >= 10:
        order_dt = date.fromisoformat(raw_odt[:10])
    else:
        days_until = (order_wd - cur.weekday()) % 7
        order_dt = cur + timedelta(days=days_until)
    date_label = f"{order_dt.month}/{order_dt.day} {weekday_ko(order_wd)}"

    lines = [f"[{store_name}] {supplier} 발주 ({date_label})"]
    for it in final_items:
        qty = int(it.get("qty", 0))
        if qty <= 0:
            continue
        name = str(it.get("item", "")).strip()
        u = _short_unit(it.get("unit", ""))
        if u:
            lines.append(f"{name} {u} {qty}")
        else:
            lines.append(f"{name} {qty}")
    return "\n".join(lines)


def compute_delivery_share(
    target_order: Optional[Dict],
    sales_summary: dict,
    open_wds: Optional[List[int]] = None,
) -> float:
    """이번 입고일부터 다음 입고일 전날까지 덮는 영업일 매출 비중(share)을 계산한다. 주 1회 매장은 1.0."""
    if not target_order or int(target_order.get("orders_per_week", 1)) <= 1:
        return 1.0

    cover_wds = [int(w) % 7 for w in (target_order.get("cover_open_weekdays") or [])]
    all_open = [int(w) % 7 for w in (open_wds if open_wds is not None else open_weekdays())]
    if not cover_wds or not all_open:
        return 1.0

    by_wd = sales_summary.get("요일별_평균매출") or {}

    def _wd_val(wd_i: int) -> float:
        ko = weekday_ko(wd_i)
        v = by_wd.get(f"{ko}요일", by_wd.get(ko))
        return float(v) if v is not None else 0.0

    week_sum = sum(_wd_val(w) for w in all_open)
    cover_sum = sum(_wd_val(w) for w in cover_wds)
    if week_sum > 0 and cover_sum > 0:
        return cover_sum / week_sum
    return len(cover_wds) / max(len(all_open), 1)


def format_cover_period(target_order: Optional[Dict]) -> str:
    """주 1회 / 주 여러 회에 맞는 덮는 기간 표현 문구를 생성한다."""
    if not target_order:
        return "다음 입고 후 일주일"
    deliv_ko = weekday_ko(int(target_order.get("delivery_weekday", 3)))
    if int(target_order.get("orders_per_week", 1)) <= 1:
        return f"다음 입고({deliv_ko}) 후 일주일"
    next_ko = weekday_ko(int(target_order.get("next_delivery_weekday", 3)))
    return f"다음 입고({deliv_ko})부터 {next_ko}요일 입고 전까지"


def decide_quantities(
    catalog: List[dict],
    order_history: pd.DataFrame,
    sales_summary: dict,
    request_text: str = "",
    target_order: Optional[Dict] = None,
    open_wds: Optional[List[int]] = None,
) -> List[dict]:
    """발주 품목과 수량을 코드로 결정하는 순수 함수 (같은 입력이면 항상 같은 결과).

    규칙:
      1. 품목별 기본 수량(base_qty) = 같은 입고 요일 최근 4회 발주의 수량 중앙값(정수 반올림).
         4회 미만이면 (typical 하한 × share) 반올림.
      2. 수요 보정(adjust) = 최근 추세 trend = ma5 / ma20 - 1.
         +10% 이상이면 +1, -10% 이하이면 -1, 그 사이 또는 ma5/ma20 누락 시 0.
      3. typical 범위는 share로 환산([floor(하한×share), ceil(상한×share)])해 자르고 max_qty를 넘지 않음.
      4. ordered_weeks 절반 미만 저빈도 품목은 요청문에 직접 언급되지 않으면 제외.
      5. 요청문에 품목·수량이 직접 지정된 경우 지정 수량 우선 (max_qty 제한).
    """
    # 수요 보정 계산: 5일선 대 20일선 추세 (+1 / 0 / -1)
    ma = sales_summary.get("이동평균") or {}
    ma5 = ma.get("ma5")
    ma20 = ma.get("ma20")
    trend_pct: Optional[float] = None
    adjust = 0
    if ma5 is not None and ma20 is not None and float(ma20) > 0:
        trend_ratio = float(ma5) / float(ma20) - 1.0
        trend_pct = round(trend_ratio * 100.0, 1)
        if trend_ratio >= 0.10:
            adjust = 1
        elif trend_ratio <= -0.10:
            adjust = -1

    # 대상 발주 입고 요일 및 주간 매출 비중(share)
    orders_per_week = int(target_order.get("orders_per_week", 1)) if target_order else 1
    delivery_wd = int(target_order["delivery_weekday"]) % 7 if (target_order and "delivery_weekday" in target_order) else None
    share = compute_delivery_share(target_order, sales_summary, open_wds=open_wds)

    # 최근 4회 발주 날짜 추출 (주 2회 이상이면 반드시 같은 입고 요일끼리만 필터링)
    recent_hist = pd.DataFrame()
    recent_dates: List = []
    if order_history is not None and not order_history.empty and "date" in order_history.columns:
        hist = order_history.copy()
        hist["date"] = pd.to_datetime(hist["date"])
        if delivery_wd is not None:
            same_wd = hist[hist["date"].dt.weekday == delivery_wd]
            if orders_per_week > 1:
                hist = same_wd
            elif len(same_wd["date"].dropna().unique()) >= 4:
                hist = same_wd
        all_dates = sorted(hist["date"].dropna().unique())
        recent_dates = all_dates[-4:]
        recent_hist = hist[hist["date"].isin(recent_dates)]

    decided: List[dict] = []
    for spec in catalog:
        item_name = str(spec["item"])
        unit = str(spec.get("unit") or "")
        max_qty = int(spec.get("max_qty", 0))
        typ_low, typ_high = _parse_typical_range(spec.get("typical"))

        # share 환산 typical 범위 (주 1회면 share == 1.0이라 기존과 동일)
        if share < 0.9999:
            scaled_low = max(1, math.floor(typ_low * share)) if typ_low is not None else None
            scaled_high = max(scaled_low or 1, math.ceil(typ_high * share)) if typ_high is not None else None
        else:
            scaled_low, scaled_high = typ_low, typ_high

        # 4. 저빈도 품목(ordered_weeks 절반 미만)은 요청문에 직접 언급되지 않으면 제외
        mentioned = _is_item_mentioned_in_request(item_name, request_text)
        if _is_infrequent_item(spec) and not mentioned:
            continue

        # 1. 같은 입고 요일 최근 4회 발주 수량 중앙값 (4회 미만이면 typical 하한 × share 반올림)
        item_qtys: List[int] = []
        if len(recent_dates) >= 4 and not recent_hist.empty:
            for dt in recent_dates:
                sub = recent_hist[recent_hist["date"] == dt]
                matched = sub[sub["name"].apply(lambda n: _history_matches_item(str(n), item_name))]
                if not matched.empty:
                    item_qtys.append(int(round(float(matched["quantity"].sum()))))

        if len(item_qtys) >= 4:
            base_qty = int(round(float(statistics.median(item_qtys))))
        else:
            if typ_low is not None:
                base_qty = max(1, int(round(typ_low * share))) if share < 0.9999 else typ_low
            else:
                base_qty = 1

        # 5. 요청문에 수량 직접 지정 여부 확인
        explicit_qty = _extract_requested_qty(item_name, request_text) if mentioned else None
        if explicit_qty is not None:
            final_qty = explicit_qty
            item_adjust = 0
            if max_qty > 0:
                final_qty = min(final_qty, max_qty)
            final_qty = max(1, final_qty)
        else:
            # 2 & 3. 수요 보정 적용 후 typical(share 환산) 범위 및 max_qty로 자르기
            item_adjust = adjust
            final_qty = base_qty + item_adjust
            if scaled_low is not None:
                final_qty = max(final_qty, scaled_low)
            if scaled_high is not None:
                final_qty = min(final_qty, scaled_high)
            if max_qty > 0:
                final_qty = min(final_qty, max_qty)
            final_qty = max(1, final_qty)

        unit_price = spec.get("unit_price")
        price_val = int(unit_price) if (unit_price is not None and unit_price > 0) else None
        cost_val = (final_qty * price_val) if price_val is not None else None

        decided.append(
            {
                "item": item_name,
                "unit": unit,
                "max_qty": max_qty,
                "base_qty": base_qty,
                "trend": trend_pct,
                "adjust": item_adjust,
                "final_qty": final_qty,
                "qty": final_qty,
                "share": round(share, 3),
                "unit_price": price_val,
                "cost": cost_val,
            }
        )

    return decided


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
    """수량은 코드(decide_quantities)가 확정하고, LLM은 근거 설명과 요약만 작성한다."""
    weather_source = "Open-Meteo 실시간 예보"
    try:
        weather = get_weather()
    except Exception as e:  # noqa: BLE001  - 도구 단위 폴백
        log(f"⚠️ order: 날씨 API 실패 → 평년 기온으로 대체 ({type(e).__name__})")
        weather, weather_source = seasonal_weather_guess(), "평년 기온(날씨 API 실패로 대체)"

    stats = sales_stats()
    daily_df = get_daily()
    sales_summary = dict(stats)
    sales_summary["최근4주_주간평균매출"] = _recent_4w_weekly_sales_avg(daily_df)

    cfg = get_config()
    history_label = str(cfg.get("order_history_label") or "거래처 발주")
    raw_today = req.get("today")
    if isinstance(raw_today, date):
        cur_today = raw_today
    elif isinstance(raw_today, str) and len(raw_today) >= 10:
        cur_today = date.fromisoformat(raw_today[:10])
    else:
        cur_today = today_kst()

    target_ord = next_order(today=cur_today, cfg=cfg)
    delivery_ko = weekday_ko(int(target_ord["delivery_weekday"]))
    cover_period = format_cover_period(target_ord)
    share_val = compute_delivery_share(target_ord, sales_summary)
    catalog = get_order_catalog()
    liquor_df = get_liquor_orders()
    top_menus = get_top_menus(days=28, n=15).to_dict(orient="records")
    events = _serialize_events()
    recent_weekly_avg, avg_basis, recent_two_orders, last_order = _get_liquor_order_history(max_orders=8)
    avg_text = f"{recent_weekly_avg:,}원 ({avg_basis})" if recent_weekly_avg is not None else "산출 불가"

    req_task = str(req.get("task") or "")

    # 1) 품목과 수량은 코드가 결정 (동일 입력 -> 동일 결과)
    decided = decide_quantities(
        catalog,
        liquor_df,
        sales_summary,
        request_text=req_task,
        target_order=target_ord,
    )
    if not decided:
        log("⚠️ order: 확정된 발주 품목이 0개 → 기본 발주표(폴백)로 대체")
        fb = order_fallback(req, "확정된 발주 품목 없음")
        fb.used_fallback = True
        return fb

    trend_pct = decided[0].get("trend")
    first_adjust = decided[0].get("adjust", 0)
    trend_note = _format_trend_note(trend_pct, first_adjust, decided)

    # 저빈도 품목 중 제외된 목록 기록 (화면 '가끔 주문하는 품목'용 구조화 데이터 포함)
    decided_names = {d["item"] for d in decided}
    adjusted_items: List[str] = []
    infrequent_items: List[dict] = []
    warnings: List[str] = []
    for spec in catalog:
        if _is_infrequent_item(spec) and spec["item"] not in decided_names:
            adjusted_items.append(f"제외: {spec['item']} (주문 빈도 절반 미만)")
            typ_low, _ = _parse_typical_range(spec.get("typical"))
            up = spec.get("unit_price")
            infrequent_items.append(
                {
                    "item": str(spec["item"]),
                    "unit": str(spec.get("unit") or ""),
                    "typical_low": typ_low if typ_low is not None else 1,
                    "max_qty": int(spec.get("max_qty", 0)),
                    "unit_price": int(up) if (up is not None and up > 0) else None,
                    "ordered_weeks": str(spec.get("ordered_weeks") or ""),
                }
            )

    from langchain_core.output_parsers import PydanticOutputParser

    parser = PydanticOutputParser(pydantic_object=OrderPlan)
    prompt = f"""당신은 소상공인 매장의 발주 담당 비서입니다.
아래 [확정 발주 수량표]의 품목과 수량(final_qty)은 코드로 이미 확정되었습니다.
품목이나 수량을 절대 바꾸지 말고, 각 품목의 발주 이유(reason)와 전체 요약(summary)만 자연스러운 한국어로 작성하세요.

[규칙]
1. [확정 발주 수량표]에 있는 품목과 수량(final_qty), unit을 그대로 돌려주고, 각 품목의 reason에 최근 발주(base_qty)·추세 보정(adjust)·인기 메뉴 근거를 한 줄로 쓰세요.
2. 발주는 내일 하루치가 아니라 '{cover_period}' 판매분입니다. summary와 reason에 '내일'이라는 단어를 절대 쓰지 말고, "{cover_period} 매출 흐름을 고려해 ..." 식으로 쓰세요.
3. summary에 [추세 보정 근거]("{trend_note}")를 자연스럽게 포함하세요.
4. 데이터에 없는 손님층·요일 특성·매장 특징을 절대 지어내지 마세요.
5. 모든 설명과 reason은 한국어로 작성하세요.

[입고 요일] {delivery_ko}요일 ({cover_period})
[추세 보정 근거] {trend_note}
[확정 발주 수량표] {json.dumps(decided, ensure_ascii=False)}
[최근 8회 {history_label} 평균] {avg_text}
[최근 발주 2회 내역] {json.dumps(recent_two_orders, ensure_ascii=False)}
[요청] {req_task}
[날씨({weather_source})] {json.dumps(weather, ensure_ascii=False)}
[요일별 평균매출] {json.dumps(stats['요일별_평균매출'], ensure_ascii=False)}
[전주 대비 증감률(%)] {stats['전주대비_증감률(%)']}
[이평선 신호] {stats['이평선_신호']}
[매장 이벤트] {json.dumps(events, ensure_ascii=False)}
[최근 4주 많이 팔린 메뉴] {json.dumps(top_menus, ensure_ascii=False)}
{parser.get_format_instructions()}"""

    plan = parser.parse(ask_llm(prompt, temperature=0.1))

    # 요약·이유에서 '내일' 표현이 남아 있으면 덮는 기간 표현으로 치환
    summary_text = re.sub(r"내일(?:의)?", cover_period, plan.summary or "").strip()

    # LLM 응답에서 이유(reason)만 취하고 수량은 코드 확정값으로 강제 고정
    llm_by_item = {it.item: it for it in plan.items}
    validated_items: List[dict] = []
    for d in decided:
        llm_it = llm_by_item.get(d["item"])
        if llm_it is not None:
            if int(llm_it.qty) != int(d["final_qty"]):
                w_msg = f"수량 덮어쓰기: {d['item']} (AI {llm_it.qty} → 코드 확정 {d['final_qty']})"
                log(f"⚠️ order: {w_msg}")
                warnings.append(w_msg)
                adjusted_items.append(w_msg)
            reason = re.sub(r"내일(?:의)?", cover_period, llm_it.reason or "").strip()
        else:
            adj_note = f", 추세 보정 {d['adjust']:+d}" if d["adjust"] else ""
            reason = f"최근 발주 기준 {d['base_qty']}{d['unit']}{adj_note} 반영"

        validated_items.append(
            {
                "item": d["item"],
                "qty": d["final_qty"],
                "base_qty": d["base_qty"],
                "trend": d["trend"],
                "adjust": d["adjust"],
                "final_qty": d["final_qty"],
                "max_qty": d.get("max_qty", 0),
                "unit": d["unit"],
                "reason": reason,
            }
        )

    catalog_map = {c["item"]: c for c in catalog}
    frequent_items = [c["item"] for c in catalog if _is_frequent_item(c)]
    selected_names = {it["item"] for it in validated_items}
    missing_frequent = [name for name in frequent_items if name not in selected_names]
    if missing_frequent:
        log(f"⚠️ order: 자주 주문 품목 누락 확인 필요: {', '.join(missing_frequent)}")

    # 발주 총액은 코드로 계산하고 최근 8회 평균과 비교해 경고 점검
    total_cost, price_excluded = _calc_total_cost(validated_items, catalog_map)
    cost_warning = _evaluate_cost_warning(total_cost, recent_weekly_avg)

    target_order_meta = {
        "order_weekday": target_ord["order_weekday"],
        "order_time_label": target_ord["order_time_label"],
        "delivery_weekday": target_ord["delivery_weekday"],
        "next_delivery_weekday": target_ord["next_delivery_weekday"],
        "order_date": str(target_ord["order_date"]),
        "delivery_date": str(target_ord["delivery_date"]),
        "cover_days": target_ord["cover_days"],
        "orders_per_week": target_ord["orders_per_week"],
        "share": round(share_val, 3),
        "cover_period": cover_period,
    }

    return AgentResult(
        agent="order",
        success=True,
        data={
            "weather": weather,
            "weather_source": weather_source,
            "plan": {"summary": summary_text, "items": validated_items},
            "total_cost": total_cost,
            "recent_weekly_avg": recent_weekly_avg,
            "avg_basis": avg_basis,
            "last_order": last_order,
            "target_order": target_order_meta,
            "trend": trend_pct,
            "trend_note": trend_note,
            "cost_warning": cost_warning,
            "price_excluded_items": price_excluded,
            "missing_frequent_items": missing_frequent,
            "adjusted_items": adjusted_items,
            "adjustments": adjusted_items,
            "infrequent_items": infrequent_items,
            "warnings": warnings,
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
    infrequent_items = []
    for spec in catalog:
        # ordered_weeks가 전체 기간의 절반 미만이면 기본 발주표에서는 제외
        cnt, total = _parse_ordered_weeks(spec.get("ordered_weeks"))
        if cnt is not None and total and cnt < (total / 2):
            typ_low, _ = _parse_typical_range(spec.get("typical"))
            up = spec.get("unit_price")
            infrequent_items.append(
                {
                    "item": str(spec["item"]),
                    "unit": str(spec.get("unit") or ""),
                    "typical_low": typ_low if typ_low is not None else 1,
                    "max_qty": int(spec.get("max_qty", 0)),
                    "unit_price": int(up) if (up is not None and up > 0) else None,
                    "ordered_weeks": str(spec.get("ordered_weeks") or ""),
                }
            )
            continue

        max_qty = int(spec.get("max_qty", 0))
        typ_low_fb, _ = _parse_typical_range(spec.get("typical"))
        base_qty = typ_low_fb or max(1, round(max_qty * 0.5)) or 1
        qty = max(1, round(base_qty * k))
        if max_qty > 0:
            qty = min(qty, max_qty)

        items.append(
            {
                "item": spec["item"],
                "qty": qty,
                "final_qty": qty,
                "max_qty": max_qty,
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
            "infrequent_items": infrequent_items,
        },
        message="규칙 기반 기본 발주표 제공 (폴백)",
        error=err,
    )
