"""
데이터 소스 연결 모듈 (데모 모드 / 매장 모드 읽기 전용).
환경변수(DATA_MODE, DATABASE_URL) 및 설정 오버라이드(set_mode_override)에 따라
데모 매장(갈비집) 데이터 또는 실제 매장 DB(store)의 읽기 전용 view를 동일한 형식으로 조회한다.
"""

from __future__ import annotations

import json
import re
import time
from datetime import timedelta
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

import pandas as pd

from .core import get_secret, log, today_kst
from .data import make_sample_data
from .faults import FAULTS

# 메모리 캐시 유효 시간 (10분 = 600초)
CACHE_TTL_SECONDS = 600

# (모드, 키) -> (저장 시각, DataFrame) 형태의 인메모리 캐시
_CACHE: Dict[Tuple[str, str], Tuple[float, pd.DataFrame]] = {}

# store 모드에서 DB 연결/조회 실패로 데모 데이터로 대체 중인지 여부
_fallback_active: bool = False

# UI 설정 화면 등에서 지정하는 프로세스 레벨 모드 오버라이드 ("store" | "demo" | None)
_mode_override: Optional[str] = None

# 데모 매장 파일 디렉터리
_DEMO_DIR = Path(__file__).resolve().parent.parent / "store_info" / "demo"


def set_mode_override(mode: Optional[str]) -> None:
    """데이터 모드를 런타임에 전환한다 ('store', 'demo', 또는 None으로 해제).
    모드가 바뀌면 데이터 캐시와 매장 설정 캐시를 함께 비운다.
    """
    global _mode_override, _fallback_active
    norm = mode.strip().lower() if isinstance(mode, str) and mode.strip() else None
    if norm not in ("store", "demo", None):
        norm = None
    if norm != _mode_override:
        _mode_override = norm
        _fallback_active = False
        _CACHE.clear()
        from .store_config import clear_config_cache

        clear_config_cache()


def _requested_mode() -> str:
    """오버라이드 -> 환경변수/secrets의 DATA_MODE -> DATABASE_URL 유무 순으로 요청 모드를 결정한다."""
    if _mode_override in ("demo", "store"):
        return _mode_override
    explicit = get_secret("DATA_MODE").lower()
    if explicit in ("demo", "store"):
        return explicit
    return "store" if get_secret("DATABASE_URL") else "demo"


def current_mode() -> str:
    """현재 실제로 사용 중인 데이터 모드('demo', 'store', 'demo(대체)')를 반환한다."""
    req = _requested_mode()
    if req == "demo":
        return "demo"
    return "demo(대체)" if _fallback_active else "store"


def clear_cache() -> None:
    """메모리 캐시와 폴백 상태를 초기화한다."""
    global _fallback_active
    _CACHE.clear()
    _fallback_active = False


def _get_cached(mode: str, key: str) -> pd.DataFrame | None:
    """TTL(10분) 내 유효한 캐시가 있으면 복사본을 반환한다."""
    entry = _CACHE.get((mode, key))
    if entry is None:
        return None
    ts, df = entry
    if time.time() - ts < CACHE_TTL_SECONDS:
        return df.copy()
    _CACHE.pop((mode, key), None)
    return None


def _set_cached(mode: str, key: str, df: pd.DataFrame) -> None:
    """조회 결과를 10분간 메모리 캐시에 저장한다."""
    _CACHE[(mode, key)] = (time.time(), df.copy())


# ------------------------------------------------------------------
# 데모 모드 데이터 생성기 (한마당 숯불갈비 가상 매장)
# ------------------------------------------------------------------
def _demo_daily() -> pd.DataFrame:
    """예시 데이터에서 일별 매출 DataFrame[date, weekday, sales, guests]을 만든다."""
    raw = make_sample_data()
    return raw[["date", "weekday", "sales", "guests"]].copy()


def _demo_purchases() -> pd.DataFrame:
    """예시 데이터의 purchase 열을 주류(20%)와 식자재(80%)로 나눠 매입 DataFrame을 만든다."""
    raw = make_sample_data()
    rows = []
    for _, row in raw.iterrows():
        total = int(row["purchase"])
        alc = int(round(total * 0.2, -2))
        food = total - alc
        rows.append({"date": row["date"], "category": "alcohol", "amount": alc})
        rows.append({"date": row["date"], "category": "food_ingredients", "amount": food})
    return pd.DataFrame(rows, columns=["date", "category", "amount"])


def _demo_events() -> pd.DataFrame:
    """데모 갈비집 매장 특성에 맞춘 가상 이벤트 목록을 반환한다."""
    today = today_kst()
    rows = [
        {
            "start_date": pd.Timestamp(today + timedelta(days=3)),
            "end_date": pd.Timestamp(today + timedelta(days=4)),
            "title": "주말 가족 외식·단체 룸 예약 집중",
            "type": "group",
            "impact": "up",
            "recurring_yearly": False,
        },
        {
            "start_date": pd.Timestamp(today - timedelta(days=6)),
            "end_date": pd.Timestamp(today - timedelta(days=5)),
            "title": "지역 단체 회식 예약 (룸 24명)",
            "type": "group",
            "impact": "up",
            "recurring_yearly": False,
        },
        {
            "start_date": pd.Timestamp(today - timedelta(days=18)),
            "end_date": pd.Timestamp(today - timedelta(days=17)),
            "title": "가족 외식 주말 프로모션",
            "type": "promotion",
            "impact": "medium",
            "recurring_yearly": False,
        },
        {
            "start_date": pd.Timestamp(today - timedelta(days=35)),
            "end_date": pd.Timestamp(today - timedelta(days=33)),
            "title": "지역 축제 방문객 증가",
            "type": "local",
            "impact": "up",
            "recurring_yearly": True,
        },
    ]
    return pd.DataFrame(rows, columns=["start_date", "end_date", "title", "type", "impact", "recurring_yearly"])


def _demo_top_menus(days: int = 28, n: int = 15) -> pd.DataFrame:
    """store_info/demo/info.md 메뉴를 기반으로 최근 판매량 순 예시 데이터를 만든다."""
    scale = max(days / 28.0, 0.25)
    base_menus = [
        ("돼지갈비(양념)", "고기", 540, 17000),
        ("생삼겹살", "고기", 310, 16000),
        ("소갈비살", "고기", 220, 32000),
        ("물냉면", "식사", 210, 9000),
        ("된장찌개", "식사", 195, 3000),
        ("공기밥", "식사", 380, 1000),
        ("참이슬", "주류", 260, 5000),
        ("비빔냉면", "식사", 130, 9000),
        ("카스", "주류", 145, 5000),
        ("음료수", "음료", 160, 2000),
    ]
    rows = []
    for name, cat, qty, price in base_menus:
        q = max(1, int(round(qty * scale)))
        rows.append({"name": name, "category": cat, "quantity": q, "amount": q * price})
    df = pd.DataFrame(rows, columns=["name", "category", "quantity", "amount"])
    return df.sort_values("quantity", ascending=False).head(n).reset_index(drop=True)


def _demo_liquor_orders() -> pd.DataFrame:
    """demo/catalog.json의 주간 typical·unit_price와 orders(입고 요일별 share)로 최근 8주 발주 예시를 생성한다."""
    from .store_config import normalize_orders, open_weekdays

    today = today_kst()
    cfg_path = _DEMO_DIR / "store_config.json"
    cat_path = _DEMO_DIR / "catalog.json"

    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    orders_cfg = normalize_orders(cfg)
    deliv_wds = sorted({int(o["delivery_weekday"]) % 7 for o in orders_cfg})
    ow_set = set(open_weekdays(mode="demo", cfg=cfg))

    # 데모 일매출의 요일별 평균으로 각 입고 요일이 덮는 매출 비중(share) 계산
    daily = _demo_daily()
    wd_avg = daily.groupby(daily["date"].dt.weekday)["sales"].mean().to_dict() if not daily.empty else {}
    week_total = sum(float(wd_avg.get(w, 0.0)) for w in ow_set)

    share_by_wd: Dict[int, float] = {}
    for dwd in deliv_wds:
        if len(deliv_wds) <= 1:
            share_by_wd[dwd] = 1.0
        else:
            cover_days = min((other - dwd) % 7 for other in deliv_wds if other != dwd)
            cover_wds = [(dwd + i) % 7 for i in range(cover_days) if (dwd + i) % 7 in ow_set]
            cover_sum = sum(float(wd_avg.get(w, 0.0)) for w in cover_wds)
            share_by_wd[dwd] = (cover_sum / week_total) if (week_total > 0 and cover_sum > 0) else (len(cover_wds) / max(len(ow_set), 1))

    catalog = json.loads(cat_path.read_text(encoding="utf-8")) if cat_path.exists() else []
    rows = []
    for dwd in deliv_wds:
        days_since_deliv = (today.weekday() - dwd) % 7
        last_deliv = today - timedelta(days=days_since_deliv)
        share = share_by_wd[dwd]

        for w in range(7, -1, -1):
            d = pd.Timestamp(last_deliv - timedelta(weeks=w))
            for idx, spec in enumerate(catalog):
                # 절반 미만 빈도 품목(예: 한우 등심 4/15)은 매주 발주 내역에서는 제외
                ow_nums = re.findall(r"\d+", str(spec.get("ordered_weeks", "15/15")))
                if len(ow_nums) == 2 and int(ow_nums[0]) < int(ow_nums[1]) / 2:
                    continue
                typ_nums = [int(x) for x in re.findall(r"\d+", str(spec.get("typical", "1")))]
                mid = (sum(typ_nums) / len(typ_nums)) if typ_nums else 1.0
                base = max(1, int(round(mid * share)))
                # 소폭의 자연스러운 주차 변동(±1)
                delta = 1 if (w + idx) % 5 == 0 else (-1 if (w + idx) % 7 == 0 and base > 1 else 0)
                qty = max(1, base + delta)
                max_q = int(spec.get("max_qty", qty))
                qty = min(qty, max_q)
                price = int(spec.get("unit_price", 0))
                rows.append({"date": d, "name": spec["item"], "quantity": qty, "amount": qty * price})

    df = pd.DataFrame(rows, columns=["date", "name", "quantity", "amount"])
    return df.sort_values("date").reset_index(drop=True)


# ------------------------------------------------------------------
# 매장 모드 (PostgreSQL 읽기 전용 view 조회)
# ------------------------------------------------------------------
def _query_store(sql: str, params: tuple = ()) -> Tuple[list, list]:
    """DATABASE_URL에 연결해 파라미터 바인딩된 SELECT 쿼리만 실행한다."""
    if FAULTS.get("db"):
        raise ConnectionError("시연용 고장")

    db_url = get_secret("DATABASE_URL")
    if not db_url:
        raise ValueError("DATABASE_URL 미설정")

    import psycopg

    with psycopg.connect(db_url, connect_timeout=5) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [desc.name for desc in cur.description] if cur.description else []
            rows = cur.fetchall()
    return cols, rows


def _load_with_fallback(
    key: str,
    store_loader: Callable[[], pd.DataFrame],
    demo_loader: Callable[[], pd.DataFrame],
) -> pd.DataFrame:
    """현재 모드에 맞게 데이터를 조회하며, store 모드 실패 시 데모 데이터로 안전하게 폴백한다."""
    global _fallback_active
    mode = _requested_mode()

    if mode == "demo":
        cached = _get_cached("demo", key)
        if cached is not None:
            return cached
        df = demo_loader()
        _set_cached("demo", key, df)
        return df

    cached = _get_cached("store", key)
    if cached is not None:
        return cached

    try:
        df = store_loader()
        _fallback_active = False
        _set_cached("store", key, df)
        return df
    except Exception as e:  # noqa: BLE001
        # 보안상 DATABASE_URL이나 상세 메시지는 절대 출력하지 않고 예외 클래스 이름만 기록
        exc_name = type(e).__name__
        log(f"⚠️ 매장 DB 연결 실패 → 데모 데이터로 대체 ({exc_name})")
        _fallback_active = True
        return demo_loader()


# ------------------------------------------------------------------
# 공개 데이터 조회 함수 (데모/매장 모드 공통 스키마)
# ------------------------------------------------------------------
def get_daily() -> pd.DataFrame:
    """일별 매출 DataFrame[date, weekday, sales, guests]을 반환한다."""

    def _store() -> pd.DataFrame:
        sql = """
            SELECT date, sales, payment_count
            FROM ai_office.daily
            ORDER BY date ASC
        """
        cols, rows = _query_store(sql)
        if not rows:
            return pd.DataFrame(columns=["date", "weekday", "sales", "guests"])
        df = pd.DataFrame(rows, columns=cols)
        df["date"] = pd.to_datetime(df["date"])
        df["weekday"] = df["date"].dt.weekday.map(lambda i: "월화수목금토일"[i])
        df["sales"] = pd.to_numeric(df["sales"], errors="coerce").fillna(0)
        df["guests"] = pd.to_numeric(df["payment_count"], errors="coerce")
        return df[["date", "weekday", "sales", "guests"]].reset_index(drop=True)

    return _load_with_fallback("daily", _store, _demo_daily)


def get_purchases() -> pd.DataFrame:
    """매입 내역 DataFrame[date, category, amount]을 반환한다."""

    def _store() -> pd.DataFrame:
        sql = """
            SELECT date, category, amount
            FROM ai_office.purchases
            ORDER BY date ASC
        """
        cols, rows = _query_store(sql)
        if not rows:
            return pd.DataFrame(columns=["date", "category", "amount"])
        df = pd.DataFrame(rows, columns=cols)
        df["date"] = pd.to_datetime(df["date"])
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0)
        return df[["date", "category", "amount"]].reset_index(drop=True)

    return _load_with_fallback("purchases", _store, _demo_purchases)


def get_events() -> pd.DataFrame:
    """매장 이벤트 DataFrame[start_date, end_date, title, type, impact, recurring_yearly]을 반환한다."""

    def _store() -> pd.DataFrame:
        sql = """
            SELECT start_date, end_date, title, type, impact, recurring_yearly
            FROM ai_office.events
            ORDER BY start_date DESC
        """
        cols, rows = _query_store(sql)
        if not rows:
            return pd.DataFrame(
                columns=["start_date", "end_date", "title", "type", "impact", "recurring_yearly"]
            )
        df = pd.DataFrame(rows, columns=cols)
        df["start_date"] = pd.to_datetime(df["start_date"])
        df["end_date"] = pd.to_datetime(df["end_date"])
        df["recurring_yearly"] = df["recurring_yearly"].fillna(False).astype(bool)
        return df[
            ["start_date", "end_date", "title", "type", "impact", "recurring_yearly"]
        ].reset_index(drop=True)

    return _load_with_fallback("events", _store, _demo_events)


def get_top_menus(days: int = 28, n: int = 15) -> pd.DataFrame:
    """최근 days일 동안 판매량 상위 n개 메뉴 DataFrame[name, category, quantity, amount]을 반환한다."""

    def _store() -> pd.DataFrame:
        cutoff = today_kst() - timedelta(days=int(days))
        sql = """
            SELECT name, category, SUM(quantity) AS quantity, SUM(amount) AS amount
            FROM ai_office.menu_sales
            WHERE date >= %s
            GROUP BY name, category
            ORDER BY quantity DESC
            LIMIT %s
        """
        cols, rows = _query_store(sql, (cutoff, int(n)))
        if not rows:
            return pd.DataFrame(columns=["name", "category", "quantity", "amount"])
        df = pd.DataFrame(rows, columns=cols)
        df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce").fillna(0).astype(int)
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0)
        return df[["name", "category", "quantity", "amount"]].reset_index(drop=True)

    return _load_with_fallback(
        f"top_menus:{int(days)}:{int(n)}",
        _store,
        lambda: _demo_top_menus(days=int(days), n=int(n)),
    )


def get_liquor_orders() -> pd.DataFrame:
    """거래처 발주 내역 DataFrame[date, name, quantity, amount]을 반환한다 (부가세 포함, 보증금 제외)."""

    def _store() -> pd.DataFrame:
        sql = """
            SELECT date, name, quantity, amount
            FROM ai_office.liquor_order_items
            ORDER BY date ASC
        """
        cols, rows = _query_store(sql)
        if not rows:
            return pd.DataFrame(columns=["date", "name", "quantity", "amount"])
        df = pd.DataFrame(rows, columns=cols)
        df["date"] = pd.to_datetime(df["date"])
        df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce").fillna(0)
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0)
        return df[["date", "name", "quantity", "amount"]].reset_index(drop=True)

    return _load_with_fallback("liquor_orders", _store, _demo_liquor_orders)
