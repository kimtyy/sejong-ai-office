"""
데모 매장(한마당 숯불갈비) 시뮬레이션 매출 데이터 생성 모듈.
월요일 정기 휴무, 평일 120~180만원·주말(금·토·일 가족 외식) 300~400만원 규모의
일별 매출/매입 시뮬레이션 데이터를 생성하며, 하위 호환용 MENU_FAQ·ORDER_CATALOG를 데모 파일에서 로드한다.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from .core import today_kst

_DEMO_DIR = Path(__file__).resolve().parent.parent / "store_info" / "demo"


def make_sample_data(
    days: int = 180,
    end: Optional[date] = None,
    seed: int = 7,
) -> pd.DataFrame:
    """
    데모 갈비집 운영 패턴을 반영한 일별 매출/매입 시뮬레이션 데이터를 생성한다.
      - 월요일 정기 휴무 (0.0)
      - 평일(화~목) 120~180만원, 주말(금·토·일 가족 외식·단체) 300~400만원 규모
      - 계절성 및 월말 급여일 소폭 상승 반영
    """
    rng = np.random.default_rng(seed)
    end = end or today_kst() - timedelta(days=1)
    dates = [end - timedelta(days=i) for i in range(days)][::-1]

    # 요일별 가중치 (0=월요일 휴무, 화~목 평일, 금·토·일 주말 가족 외식)
    weekday_factor = {0: 0.0, 1: 0.72, 2: 0.78, 3: 0.88, 4: 1.65, 5: 1.95, 6: 1.75}

    rows = []
    for d in dates:
        wf = weekday_factor[d.weekday()]
        if wf == 0:
            continue

        season = 1 + 0.12 * np.cos((d.timetuple().tm_yday - 150) / 365 * 2 * np.pi)
        payday = 1.08 if d.day >= 24 or d.day <= 2 else 1.0
        base = 1_850_000

        sales = base * wf * season * payday * rng.normal(1, 0.10)
        guests = max(5, int(sales / rng.normal(52_000, 4_000)))
        drink_ratio = rng.normal(0.18, 0.03)
        cost = sales * rng.normal(0.39, 0.03)

        rows.append(
            {
                "date": pd.Timestamp(d),
                "weekday": "월화수목금토일"[d.weekday()],
                "sales": int(round(sales, -2)),
                "guests": guests,
                "beer_sales": int(round(sales * drink_ratio, -2)),
                "food_sales": int(round(sales * (1 - drink_ratio), -2)),
                "purchase": int(round(cost, -2)),
            }
        )

    return pd.DataFrame(rows)


# 하위 호환용 상수 (실제 내용은 store_info/demo/ 파일에서 로드)
MENU_FAQ: str = (
    (_DEMO_DIR / "info.md").read_text(encoding="utf-8").strip()
    if (_DEMO_DIR / "info.md").exists()
    else ""
)

ORDER_CATALOG = (
    json.loads((_DEMO_DIR / "catalog.json").read_text(encoding="utf-8"))
    if (_DEMO_DIR / "catalog.json").exists()
    else []
)

# 기본 매출 데이터프레임 (하위 호환용)
DATA: pd.DataFrame = make_sample_data()


def set_data(df: pd.DataFrame) -> None:
    """전역 매출 데이터를 새로운 데이터프레임으로 교체한다."""
    global DATA
    DATA = df
