"""
3단계 데이터 연결부(데모 모드 / 매장 모드 읽기 전용) 검증 스크립트.
현재 설정된 모드에서 일별 매출·월별 합계·매입·이벤트·인기 메뉴·매출 통계를 확인한 뒤,
DATA_MODE=demo로 강제 전환해 동일 항목이 에러 없이 동작하는지 검증한다.
"""

from __future__ import annotations

import json
import os

import pandas as pd

from agents.datasource import (
    clear_cache,
    current_mode,
    get_daily,
    get_events,
    get_purchases,
    get_top_menus,
)
from agents.sales import sales_stats


def run_suite(header: str) -> None:
    """1~7번 데이터 조회 및 통계 검증 항목을 순서대로 실행하고 출력한다."""
    print("\n" + "#" * 66)
    print(f"### {header}")
    print("#" * 66)

    # 2. get_daily()를 먼저 호출해 store 모드 연결/폴백 여부를 반영한 뒤 current_mode() 출력
    daily = get_daily()
    print(f"\n[1] current_mode(): {current_mode()}")

    print("\n[2] get_daily(): 행 수, 최소·최대 날짜, 최근 7일")
    if daily.empty:
        print("  데이터 없음")
    else:
        print(f"  행 수: {len(daily)} | 기간: {daily['date'].min().date()} ~ {daily['date'].max().date()}")
        print(daily.tail(7).to_string(index=False))

    # 3. 월별 순매출 합계 표 (최근 6개월)
    print("\n[3] 월별 순매출 합계 (최근 6개월)")
    if daily.empty:
        print("  데이터 없음")
    else:
        monthly = (
            daily.assign(month=daily["date"].dt.to_period("M").astype(str))
            .groupby("month", as_index=False)["sales"]
            .sum()
            .tail(6)
        )
        monthly["sales_만원"] = (monthly["sales"] / 10000).round(1)
        print(monthly.to_string(index=False))

    # 4. get_purchases(): 최근 30일 카테고리별 합계
    print("\n[4] get_purchases(): 최근 30일 카테고리별 합계")
    purchases = get_purchases()
    if purchases.empty:
        print("  데이터 없음")
    else:
        end_date = daily["date"].max() if not daily.empty else purchases["date"].max()
        start_date = end_date - pd.Timedelta(days=29)
        recent_p = purchases[(purchases["date"] >= start_date) & (purchases["date"] <= end_date)]
        by_cat = recent_p.groupby("category", as_index=False)["amount"].sum().sort_values("amount", ascending=False)
        by_cat["amount_만원"] = (by_cat["amount"] / 10000).round(1)
        print(f"  집계 기간: {start_date.date()} ~ {end_date.date()}")
        print(by_cat.to_string(index=False))

    # 5. get_events(): 최근 5건
    print("\n[5] get_events(): 최근 5건")
    events = get_events()
    if events.empty:
        print("  데이터 없음")
    else:
        print(events.head(5).to_string(index=False))

    # 6. get_top_menus(): 상위 10개
    print("\n[6] get_top_menus(): 상위 10개")
    top_menus = get_top_menus(days=28, n=10)
    if top_menus.empty:
        print("  데이터 없음")
    else:
        print(top_menus.to_string(index=False))

    # 7. sales_stats() 결과
    print("\n[7] sales_stats() 결과")
    stats = sales_stats()
    print(json.dumps(stats, ensure_ascii=False, indent=2))


def main() -> None:
    """현재 환경변수 설정 모드와 DATA_MODE=demo 강제 모드를 차례로 검증한다."""
    # 1~7. 현재 .env / 환경변수 기준 실행
    run_suite("1차 테스트: 현재 환경 설정 모드")

    # 8. DATA_MODE=demo로 강제 전환 후 1~7 재실행
    os.environ["DATA_MODE"] = "demo"
    clear_cache()
    run_suite("2차 테스트: DATA_MODE=demo 강제 모드")


if __name__ == "__main__":
    main()
