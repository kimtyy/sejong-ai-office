"""
현재 데이터 모드에 맞는 매장 설정·정보·발주 목록 파일 경로와 설정값을 한 곳에서 제공한다.
store 모드는 store_info/, demo 계열(demo, demo(대체))은 store_info/demo/ 폴더를 사용한다.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from .core import log, today_kst

# 프로젝트 루트의 store_info 디렉터리 경로
STORE_INFO_ROOT = Path(__file__).resolve().parent.parent / "store_info"

# 설정 파일 필수 키 목록
REQUIRED_KEYS = (
    "store_name",
    "business_type",
    "region_tags",
    "lat",
    "lon",
    "closed_weekdays",
    "supplier",
    "orders",
    "order_history_label",
    "image_style",
    "fallback_hashtags",
)

# 설정 파일 누락 시 사용하는 중립 기본값 (특정 매장 하드코딩 금지)
_SAFE_DEFAULT_CONFIG: Dict = {
    "store_name": "우리 매장",
    "business_type": "매장",
    "region_tags": [],
    "lat": 37.5665,
    "lon": 126.9780,
    "closed_weekdays": [],
    "supplier": "거래처",
    "orders": [
        {"order_weekday": 2, "order_time_label": "저녁", "delivery_weekday": 3},
    ],
    "order_history_label": "거래처 발주",
    "image_style": "Photorealistic photo of a cozy Korean neighborhood restaurant table with signature dishes and warm evening lighting.",
    "fallback_hashtags": ["동네맛집", "주말외식"],
}

# 모드별 설정 캐시
_CONFIG_CACHE: Dict[str, Dict] = {}


def _resolve_mode(mode: Optional[str] = None) -> str:
    """mode 인자가 없으면 datasource.current_mode()를 지연 조회해 반환한다."""
    if mode is not None:
        return mode
    from .datasource import current_mode

    return current_mode()


def store_dir(mode: Optional[str] = None) -> Path:
    """현재 데이터 모드에 해당하는 매장 설정 폴더 경로를 반환한다."""
    m = _resolve_mode(mode)
    return STORE_INFO_ROOT if m == "store" else (STORE_INFO_ROOT / "demo")


def clear_config_cache() -> None:
    """모드별 매장 설정 캐시를 초기화한다."""
    _CONFIG_CACHE.clear()


def get_config(mode: Optional[str] = None) -> Dict:
    """현재 모드의 store_config.json을 읽어 딕셔너리로 반환한다 (모드별 캐시)."""
    m = _resolve_mode(mode)
    cache_key = "store" if m == "store" else "demo"
    if cache_key in _CONFIG_CACHE:
        return dict(_CONFIG_CACHE[cache_key])

    cfg_path = store_dir(m) / "store_config.json"
    if not cfg_path.exists():
        log(f"⚠️ 매장 설정 파일 누락: {cfg_path} (필수 키 기본값으로 대체)")
        return dict(_SAFE_DEFAULT_CONFIG)

    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ 매장 설정 파일 파싱 실패: {cfg_path} ({type(e).__name__})")
        return dict(_SAFE_DEFAULT_CONFIG)

    raw_has_orders = isinstance(raw.get("orders"), list) and len(raw["orders"]) > 0
    raw_has_legacy = any(k in raw for k in ("order_weekday", "order_time_label", "delivery_weekday"))
    if raw_has_orders and raw_has_legacy:
        log(f"ℹ️ 매장 설정({cfg_path.name}): orders와 단일 발주 키가 함께 있어 orders를 우선 사용합니다.")

    missing = [k for k in REQUIRED_KEYS if k not in raw and not (k == "orders" and raw_has_legacy)]
    if missing:
        log(f"⚠️ 매장 설정 필수 키 누락({cfg_path.name}): {', '.join(missing)}")

    merged = dict(_SAFE_DEFAULT_CONFIG)
    merged.update(raw)
    merged["orders"] = normalize_orders(raw)
    _CONFIG_CACHE[cache_key] = merged
    return dict(merged)


def normalize_orders(cfg: Dict) -> List[Dict]:
    """설정의 orders 목록을 정규화한다. 단일 발주 키만 있으면 1개짜리 orders로 변환한다."""
    raw_orders = cfg.get("orders")
    has_orders = isinstance(raw_orders, list) and len(raw_orders) > 0
    has_legacy = any(k in cfg for k in ("order_weekday", "order_time_label", "delivery_weekday"))

    if has_orders:
        if has_legacy:
            log("ℹ️ store_config: orders와 단일 발주 키가 함께 있어 orders를 우선 사용합니다.")
        out: List[Dict] = []
        for entry in raw_orders:
            if not isinstance(entry, dict):
                continue
            out.append(
                {
                    "order_weekday": int(entry.get("order_weekday", 2)) % 7,
                    "order_time_label": str(entry.get("order_time_label") or "저녁").strip(),
                    "delivery_weekday": int(entry.get("delivery_weekday", 3)) % 7,
                }
            )
        if out:
            return out

    if has_legacy:
        return [
            {
                "order_weekday": int(cfg.get("order_weekday", 2)) % 7,
                "order_time_label": str(cfg.get("order_time_label") or "저녁").strip(),
                "delivery_weekday": int(cfg.get("delivery_weekday", 3)) % 7,
            }
        ]

    return [dict(o) for o in _SAFE_DEFAULT_CONFIG["orders"]]


def get_orders(mode: Optional[str] = None, cfg: Optional[Dict] = None) -> List[Dict]:
    """현재 매장(또는 전달된 cfg)의 발주 일정 목록(orders)을 반환한다."""
    c = cfg if cfg is not None else get_config(mode)
    return normalize_orders(c)


def weekday_ko(i: int) -> str:
    """파이썬 weekday 정수(0=월 ~ 6=일)를 한글 요일 한 글자로 변환한다."""
    return "월화수목금토일"[int(i) % 7]


def open_weekdays(mode: Optional[str] = None, cfg: Optional[Dict] = None) -> List[int]:
    """휴무일(closed_weekdays)을 제외한 영업 요일 정수 목록(0~6)을 반환한다."""
    c = cfg if cfg is not None else get_config(mode)
    closed = {int(d) for d in (c.get("closed_weekdays") or [])}
    return [i for i in range(7) if i not in closed]


def next_order(
    today: Optional[date] = None,
    mode: Optional[str] = None,
    cfg: Optional[Dict] = None,
) -> Dict:
    """오늘 기준 가장 가까운 발주(오늘 발주일이면 오늘)와 입고일·덮는 기간·영업일 목록을 계산한다."""
    cur = today or today_kst()
    orders = get_orders(mode=mode, cfg=cfg)

    # 오늘 기준 남은 일수(0~6)가 가장 짧은 발주를 선택
    best = min(orders, key=lambda o: (int(o["order_weekday"]) - cur.weekday()) % 7)
    order_wd = int(best["order_weekday"]) % 7
    time_label = str(best.get("order_time_label") or "저녁").strip()
    delivery_wd = int(best["delivery_weekday"]) % 7

    days = (order_wd - cur.weekday()) % 7
    order_date = cur + timedelta(days=days)
    deliv_offset = (delivery_wd - order_wd) % 7
    delivery_date = order_date + timedelta(days=deliv_offset)

    # 이번 입고일부터 다음 입고일 전날까지 덮는 일수(cover_days) 계산
    deliv_wds = sorted({int(o["delivery_weekday"]) % 7 for o in orders})
    if len(deliv_wds) <= 1:
        cover_days = 7
        next_delivery_wd = delivery_wd
    else:
        cover_days = min((wd - delivery_wd) % 7 for wd in deliv_wds if wd != delivery_wd)
        next_delivery_wd = (delivery_wd + cover_days) % 7

    ow_set = set(open_weekdays(mode=mode, cfg=cfg))
    cover_open_wds = [(delivery_wd + i) % 7 for i in range(cover_days) if (delivery_wd + i) % 7 in ow_set]

    return {
        "order_weekday": order_wd,
        "order_time_label": time_label,
        "delivery_weekday": delivery_wd,
        "next_delivery_weekday": next_delivery_wd,
        "days": days,
        "order_date": order_date,
        "delivery_date": delivery_date,
        "cover_days": cover_days,
        "cover_open_weekdays": cover_open_wds,
        "orders_per_week": len(deliv_wds),
    }


def next_order_info(
    today: Optional[date] = None,
    mode: Optional[str] = None,
    cfg: Optional[Dict] = None,
) -> Dict:
    """다음 발주일까지 남은 일수(D-day)와 표시 문구를 계산해 반환한다."""
    no = next_order(today=today, mode=mode, cfg=cfg)
    days = no["days"]
    order_wd = no["order_weekday"]
    time_label = no["order_time_label"]

    if days == 0:
        label = f"오늘 {time_label} 발주"
    else:
        label = f"발주 {weekday_ko(order_wd)}({time_label}) D-{days}"

    return {
        "label": label,
        "days": days,
        "weekday": order_wd,
        "time_label": time_label,
        "delivery_weekday": no["delivery_weekday"],
        "order_date": no["order_date"],
        "delivery_date": no["delivery_date"],
        "cover_days": no["cover_days"],
    }
