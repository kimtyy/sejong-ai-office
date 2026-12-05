"""
매장 시뮬레이션 데이터 및 매장 안내 정보(FAQ) 모듈.
수제맥주 펍 '설맥'의 운영 패턴을 반영한 일별 매출/매입 데이터를 생성하고,
매장 기본 정보와 메뉴/정책 텍스트(MENU_FAQ)를 제공한다.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

import numpy as np
import pandas as pd

from .core import today_kst


def make_sample_data(
    days: int = 180,
    end: Optional[date] = None,
    seed: int = 7,
) -> pd.DataFrame:
    """
    설맥 운영 패턴을 반영한 일별 매출/매입 시뮬레이션 데이터를 생성한다.
      - 월요일 정기 휴무
      - 금·토 매출 집중 (군부대 외출·외박 손님)
      - 여름 성수기, 겨울 비수기 계절성 반영
      - 월말(급여일 전후) 매출 소폭 상승
    """
    rng = np.random.default_rng(seed)
    end = end or today_kst() - timedelta(days=1)
    dates = [end - timedelta(days=i) for i in range(days)][::-1]

    # 요일별 가중치 (0=월요일 휴무 ~ 6=일요일)
    weekday_factor = {0: 0.0, 1: 0.55, 2: 0.6, 3: 0.75, 4: 1.45, 5: 1.7, 6: 0.85}

    rows = []
    for d in dates:
        wf = weekday_factor[d.weekday()]
        if wf == 0:
            # 월요일은 휴무이므로 건너뜀
            continue

        # 계절성(여름 성수기) 및 급여일 효과 계산
        season = 1 + 0.25 * np.cos((d.timetuple().tm_yday - 200) / 365 * 2 * np.pi)
        payday = 1.12 if d.day >= 24 or d.day <= 2 else 1.0
        base = 620_000

        sales = base * wf * season * payday * rng.normal(1, 0.12)
        guests = max(3, int(sales / rng.normal(23_000, 2_000)))
        beer_ratio = rng.normal(0.62, 0.04)
        cost = sales * rng.normal(0.36, 0.035)

        rows.append(
            {
                "date": pd.Timestamp(d),
                "weekday": "월화수목금토일"[d.weekday()],
                "sales": int(round(sales, -2)),
                "guests": guests,
                "beer_sales": int(round(sales * beer_ratio, -2)),
                "food_sales": int(round(sales * (1 - beer_ratio), -2)),
                "purchase": int(round(cost, -2)),
            }
        )

    return pd.DataFrame(rows)


# 매장 기본 정보, 대표 메뉴, 이벤트 및 정책 안내 텍스트
MENU_FAQ = """
[매장 정보]
- 상호: 설맥 (가평 현리점), 수제맥주 펍
- 위치: 경기도 가평군 조종면 현리 (현리 터미널 도보 3분)
- 영업시간: 화~일 18:00 ~ 02:00 (라스트오더 01:00), 월요일 정기 휴무
- 좌석: 4인 테이블 8개, 바 좌석 6석. 최대 단체 30명까지 (단체는 하루 전 예약)
- 주차: 매장 앞 공영주차장 이용 (무료)

[대표 메뉴]
- 설맥 라거 500cc 5,500원 / 1,000cc 9,900원
- 현리 IPA 500cc 7,000원 (쌉쌀한 홉 향, 도수 6.2%)
- 바이젠 500cc 6,500원
- 흑맥주 스타우트 500cc 7,000원
- 치킨 반반 21,000원 / 감자튀김 9,000원 / 소시지 모둠 18,000원 / 노가리 8,000원

[이벤트/정책]
- 군 장병 할인: 신분증 제시 시 맥주 10% 할인 (금·토 포함)
- 생일 손님: 생일 당일 신분증 제시 시 라거 1잔 무료
- 예약: 전화(031-000-0000) 또는 네이버 예약. 4인 이상 예약 권장
- 미성년자 출입 불가, 신분증 확인 필수
- 반려동물: 테라스석(여름철)만 가능
- 결제: 카드, 현금, 제로페이 가능
"""

# 실제 발주 가능한 품목 목록 (품목명, 발주 단위, 최대 발주 수량)
ORDER_CATALOG = [
    {"item": "설맥 라거 케그", "unit": "통(20L)", "max_qty": 6},
    {"item": "현리 IPA 케그", "unit": "통(20L)", "max_qty": 3},
    {"item": "바이젠 케그", "unit": "통(20L)", "max_qty": 3},
    {"item": "스타우트 케그", "unit": "통(20L)", "max_qty": 2},
    {"item": "냉동 치킨", "unit": "팩(1kg)", "max_qty": 15},
    {"item": "감자튀김", "unit": "봉(2kg)", "max_qty": 8},
    {"item": "소시지 모둠 재료", "unit": "팩(1kg)", "max_qty": 8},
    {"item": "노가리", "unit": "봉(500g)", "max_qty": 10},
]

# 기본 매출 데이터프레임 (초기 로드 시 예시 데이터 사용)
DATA: pd.DataFrame = make_sample_data()


def set_data(df: pd.DataFrame) -> None:
    """전역 매출 데이터를 새로운 데이터프레임으로 교체한다."""
    global DATA
    DATA = df
