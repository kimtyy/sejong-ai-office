"""
데이터 소스 연결 모듈 (데모 모드 / 매장 모드 읽기 전용).
환경변수(DATA_MODE, DATABASE_URL)에 따라 예시 데이터(demo) 또는 매장닥터 Supabase DB(store)의
읽기 전용 view에서 매출·매입·이벤트·인기 메뉴 데이터를 동일한 형식으로 조회한다.
"""

from __future__ import annotations

import os
import time
from datetime import date, timedelta
from typing import Callable, Dict, Tuple

import pandas as pd

from .core import log
from .data import make_sample_data
from .faults import FAULTS

# 메모리 캐시 유효 시간 (10분 = 600초)
CACHE_TTL_SECONDS = 600

# (모드, 키) -> (저장 시각, DataFrame) 형태의 인메모리 캐시
_CACHE: Dict[Tuple[str, str], Tuple[float, pd.DataFrame]] = {}

# store 모드에서 DB 연결/조회 실패로 데모 데이터로 대체 중인지 여부
_fallback_active: bool = False


def _requested_mode() -> str:
    """환경변수 DATA_MODE와 DATABASE_URL을 확인해 요청된 데이터 모드를 결정한다."""
    explicit = os.environ.get("DATA_MODE", "").strip().lower()
    if explicit in ("demo", "store"):
        return explicit
    return "store" if os.environ.get("DATABASE_URL", "").strip() else "demo"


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
# 데모 모드 데이터 생성기
# ------------------------------------------------------------------
def _demo_daily() -> pd.DataFrame:
    """예시 데이터에서 일별 매출 DataFrame[date, weekday, sales, guests]을 만든다."""
    raw = make_sample_data()
    return raw[["date", "weekday", "sales", "guests"]].copy()


def _demo_purchases() -> pd.DataFrame:
    """예시 데이터의 purchase 열을 주류(40%)와 식자재(60%)로 나눠 매입 DataFrame을 만든다."""
    raw = make_sample_data()
    rows = []
    for _, row in raw.iterrows():
        total = int(row["purchase"])
        alc = int(round(total * 0.4, -2))
        food = total - alc
        rows.append({"date": row["date"], "category": "alcohol", "amount": alc})
        rows.append({"date": row["date"], "category": "food_ingredients", "amount": food})
    return pd.DataFrame(rows, columns=["date", "category", "amount"])


def _demo_events() -> pd.DataFrame:
    """MENU_FAQ 및 매장 특성에 맞춘 예시 이벤트 목록을 반환한다."""
    today = date.today()
    rows = [
        {
            "start_date": pd.Timestamp(today - timedelta(days=5)),
            "end_date": pd.Timestamp(today - timedelta(days=4)),
            "title": "군 장병 주말 외출·외박 집중 기간",
            "type": "local",
            "impact": "high",
            "recurring_yearly": False,
        },
        {
            "start_date": pd.Timestamp(today - timedelta(days=12)),
            "end_date": pd.Timestamp(today - timedelta(days=10)),
            "title": "월말 급여일 프로모션 (라거 1,000cc 인기)",
            "type": "promotion",
            "impact": "medium",
            "recurring_yearly": False,
        },
        {
            "start_date": pd.Timestamp(today - timedelta(days=25)),
            "end_date": pd.Timestamp(today - timedelta(days=25)),
            "title": "현리 지역 단체 회식 예약 (24명)",
            "type": "group",
            "impact": "high",
            "recurring_yearly": False,
        },
        {
            "start_date": pd.Timestamp(today - timedelta(days=40)),
            "end_date": pd.Timestamp(today - timedelta(days=33)),
            "title": "현리 IPA 홉 향 강조 시음 이벤트",
            "type": "promotion",
            "impact": "medium",
            "recurring_yearly": False,
        },
        {
            "start_date": pd.Timestamp(today - timedelta(days=60)),
            "end_date": pd.Timestamp(today - timedelta(days=58)),
            "title": "지역 축제 및 주말 유동인구 증가",
            "type": "local",
            "impact": "high",
            "recurring_yearly": True,
        },
    ]
    return pd.DataFrame(rows, columns=["start_date", "end_date", "title", "type", "impact", "recurring_yearly"])


def _demo_top_menus(days: int = 28, n: int = 15) -> pd.DataFrame:
    """MENU_FAQ 대표 메뉴를 기반으로 최근 판매량 순 예시 데이터를 만든다."""
    scale = max(days / 28.0, 0.25)
    base_menus = [
        ("설맥 라거 500cc", "beer", 420, 5500),
        ("치킨 반반", "food", 165, 21000),
        ("감자튀김", "food", 150, 9000),
        ("설맥 라거 1,000cc", "beer", 135, 9900),
        ("현리 IPA 500cc", "beer", 118, 7000),
        ("바이젠 500cc", "beer", 92, 6500),
        ("소시지 모둠", "food", 84, 18000),
        ("노가리", "food", 78, 8000),
        ("흑맥주 스타우트 500cc", "beer", 64, 7000),
    ]
    rows = []
    for name, cat, qty, price in base_menus:
        q = max(1, int(round(qty * scale)))
        rows.append({"name": name, "category": cat, "quantity": q, "amount": q * price})
    df = pd.DataFrame(rows, columns=["name", "category", "quantity", "amount"])
    return df.sort_values("quantity", ascending=False).head(n).reset_index(drop=True)


def _demo_liquor_orders() -> pd.DataFrame:
    """데모 모드용 최근 8주 주류 발주 영수증 품목 예시를 생성한다."""
    today = date.today()
    # 가장 최근 목요일 기준으로 8주치 생성
    days_since_thu = (today.weekday() - 3) % 7
    last_thu = today - timedelta(days=days_since_thu)
    demo_items = [
        ("설맥 라거 케그", 3, 78000),
        ("현리 IPA 케그", 1, 95000),
        ("바이젠 케그", 1, 85000),
        ("스타우트 케그", 1, 92000),
    ]
    rows = []
    for w in range(7, -1, -1):
        d = pd.Timestamp(last_thu - timedelta(weeks=w))
        for idx, (name, base_qty, unit_price) in enumerate(demo_items):
            # 주차별로 약간의 변동 부여
            qty = base_qty + (1 if (w + idx) % 4 == 0 else 0)
            rows.append({"date": d, "name": name, "quantity": qty, "amount": qty * unit_price})
    return pd.DataFrame(rows, columns=["date", "name", "quantity", "amount"])


# ------------------------------------------------------------------
# 매장 모드 (Supabase PostgreSQL 읽기 전용 view 조회)
# ------------------------------------------------------------------
def _query_store(sql: str, params: tuple = ()) -> Tuple[list, list]:
    """DATABASE_URL에 연결해 파라미터 바인딩된 SELECT 쿼리만 실행한다."""
    if FAULTS.get("db"):
        raise ConnectionError("시연용 고장")

    db_url = os.environ.get("DATABASE_URL", "").strip()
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

    # store 모드 캐시 확인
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
        cutoff = date.today() - timedelta(days=int(days))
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
    """풍원식품 주류 발주 영수증 품목 DataFrame[date, name, quantity, amount]을 반환한다 (부가세 포함, 보증금 제외)."""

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
