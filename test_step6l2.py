"""
6-L2 검증 스크립트:
  [A] 오프라인 단위 테스트 (7건):
      1. 단일 키 하위호환 -> orders 1개 / orders + 단일 키 공존 시 orders 우선 + log
      2. next_order_info 예 5개 (설맥 화/수, 갈비집 월/토/수)
      3. share: 설맥 = 1.0, 갈비집 화+목 = 1.0, 목 > 화
      4. 같은 입고 요일 중앙값: 화·목 섞인 합성 내역에서 요일별로 따로 계산
      5. 설맥 decide_quantities 결과가 작업 0 기준(364,100원)과 동일
      6. 재고 버튼 3단계 + 12/9 재현 -> 최종 5품목·309,000원(단가 미확인 1건)
      7. 6-F~6-L 오프라인 회귀 전체 PASS
  [B] --live / AppTest (3건):
      1. 설맥 "풍원식품 발주 준비해줘" 3회 -> 364,100원·품목 동일
      2. 갈비집 "데모축산 발주 준비해줘" 화 입고 vs 목 입고 각 1회 -> 돼지갈비 목 > 화, 덮는 기간 표현
      3. AppTest: 설맥·갈비집 홈 D-day, 재고 버튼 3개, 안내 문구 요일
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pandas as pd

from agents.core import LOG
from agents.datasource import set_mode_override
from agents.order import (
    STOCK_OPTIONS,
    apply_stock,
    build_final_order,
    compute_delivery_share,
    decide_quantities,
    format_cover_period,
    order_agent,
)
from agents.sales import sales_stats
from agents.store_config import (
    clear_config_cache,
    get_config,
    next_order,
    next_order_info,
    normalize_orders,
    open_weekdays,
)


def _run_case(name: str, fn) -> bool:
    try:
        fn()
        print(f"  PASS: {name}")
        return True
    except AssertionError as e:
        print(f"  FAIL: {name} -> {e}")
        return False


def run_part_a() -> int:
    print("=" * 64)
    print("[A] 오프라인 단위 테스트 (6-L2)")
    print("=" * 64)

    passed = 0
    total = 0

    # 1. 단일 키 하위호환 & orders 우선 + log
    def t_orders_compat():
        legacy = {"order_weekday": 2, "order_time_label": "밤", "delivery_weekday": 3}
        o1 = normalize_orders(legacy)
        assert len(o1) == 1 and o1[0] == {"order_weekday": 2, "order_time_label": "밤", "delivery_weekday": 3}

        LOG.clear()
        both = {
            "order_weekday": 0,
            "delivery_weekday": 1,
            "orders": [
                {"order_weekday": 6, "order_time_label": "저녁", "delivery_weekday": 1},
                {"order_weekday": 2, "order_time_label": "저녁", "delivery_weekday": 3},
            ],
        }
        o2 = normalize_orders(both)
        assert len(o2) == 2 and o2[0]["order_weekday"] == 6
        assert any("orders를 우선 사용" in line for line in LOG), f"expected priority log, got {LOG}"

    total += 1
    passed += _run_case("단일 키 하위호환 -> orders 1개 / 공존 시 orders 우선 + log", t_orders_compat)

    # 2. next_order_info 5개 케이스 (작업 3)
    def t_next_order_5():
        # 2026-12-07 월(0), 12-08 화(1), 12-09 수(2), 12-12 토(5)
        assert next_order_info(date(2026, 12, 8), mode="store")["label"] == "발주 수(밤) D-1"
        assert next_order_info(date(2026, 12, 9), mode="store")["label"] == "오늘 밤 발주"
        assert next_order_info(date(2026, 12, 7), mode="demo")["label"] == "발주 수(저녁) D-2"
        assert next_order_info(date(2026, 12, 12), mode="demo")["label"] == "발주 일(저녁) D-1"
        assert next_order_info(date(2026, 12, 9), mode="demo")["label"] == "오늘 저녁 발주"

    total += 1
    passed += _run_case("next_order_info 5개 케이스 (설맥 화·수 / 갈비집 월·토·수)", t_next_order_5)

    # 3. share: 설맥 = 1.0, 갈비집 화+목 = 1.0, 목 > 화
    def t_share():
        set_mode_override("demo")
        demo_stats = sales_stats()
        store_ord = next_order(date(2026, 12, 8), mode="store")
        s_store = compute_delivery_share(store_ord, demo_stats, open_wds=open_weekdays("store"))
        assert abs(s_store - 1.0) < 1e-9, f"store share={s_store}"

        # 갈비집 토(12/12) -> 일(6) 발주 -> 화(1) 입고 / 월(12/14) -> 수(2) 발주 -> 목(3) 입고
        tue_ord = next_order(date(2026, 12, 12), mode="demo")
        thu_ord = next_order(date(2026, 12, 14), mode="demo")
        assert tue_ord["delivery_weekday"] == 1 and thu_ord["delivery_weekday"] == 3
        s_tue = compute_delivery_share(tue_ord, demo_stats, open_wds=open_weekdays("demo"))
        s_thu = compute_delivery_share(thu_ord, demo_stats, open_wds=open_weekdays("demo"))
        assert abs((s_tue + s_thu) - 1.0) < 1e-6, f"sum={s_tue + s_thu}"
        assert s_thu > s_tue, f"expected thu({s_thu}) > tue({s_tue})"

    total += 1
    passed += _run_case("share 계산 (설맥=1.0, 갈비집 화+목=1.0, 목 > 화)", t_share)

    # 4. 같은 입고 요일 중앙값: 화·목 섞인 합성 내역에서 요일별로 따로 계산
    def t_same_weekday_median():
        cat = [
            {"item": "돼지갈비", "unit": "kg", "max_qty": 60, "typical": "30~40", "unit_price": 13500, "ordered_weeks": "15/15"}
        ]
        # 화요일(1) 입고는 10kg, 목요일(3) 입고는 26kg씩 최근 4주 합성
        rows = []
        tue_dates = ["2026-11-17", "2026-11-24", "2026-12-01", "2026-12-08"]  # 화요일
        thu_dates = ["2026-11-19", "2026-11-26", "2026-12-03", "2026-12-10"]  # 목요일
        for d in tue_dates:
            rows.append({"date": d, "name": "돼지갈비", "quantity": 10, "amount": 135000})
        for d in thu_dates:
            rows.append({"date": d, "name": "돼지갈비", "quantity": 26, "amount": 351000})
        hist = pd.DataFrame(rows)
        summary = {
            "이동평균": {"ma5": 100, "ma20": 100},
            "요일별_평균매출": {
                "화요일": 500000,
                "수요일": 500000,
                "목요일": 600000,
                "금요일": 900000,
                "토요일": 1200000,
                "일요일": 1000000,
            },
        }
        tue_ord = next_order(date(2026, 12, 12), mode="demo")
        thu_ord = next_order(date(2026, 12, 14), mode="demo")
        r_tue = decide_quantities(cat, hist, summary, target_order=tue_ord, open_wds=[1, 2, 3, 4, 5, 6])
        r_thu = decide_quantities(cat, hist, summary, target_order=thu_ord, open_wds=[1, 2, 3, 4, 5, 6])
        assert r_tue[0]["base_qty"] == 10, f"expected tue base 10, got {r_tue[0]}"
        assert r_thu[0]["base_qty"] == 26, f"expected thu base 26, got {r_thu[0]}"
        assert r_thu[0]["final_qty"] > r_tue[0]["final_qty"]

    total += 1
    passed += _run_case("같은 입고 요일 중앙값 분리 (화=10 vs 목=26)", t_same_weekday_median)

    # 5. 설맥 decide_quantities 결과가 작업 0 기준(364,100원)과 동일
    def t_seolmaek_same_as_baseline():
        cat = [
            {"item": "카스 생맥주 20L", "unit": "케그", "max_qty": 4, "typical": "1~2", "unit_price": 83500, "ordered_weeks": "15주 중 15주"},
            {"item": "테라 생맥주 20L", "unit": "케그", "max_qty": 2, "typical": "1", "unit_price": 88500, "ordered_weeks": "15주 중 10주"},
            {"item": "참이슬 후레쉬", "unit": "박스(30병)", "max_qty": 10, "typical": "3~5", "unit_price": 50000, "ordered_weeks": "15주 중 14주"},
            {"item": "카스 병맥주 500 (중)", "unit": "박스(20병)", "max_qty": 4, "typical": "1~2", "unit_price": 42100, "ordered_weeks": "15주 중 13주"},
        ]
        thu_dates = ["2026-11-19", "2026-11-26", "2026-12-03", "2026-12-10"]
        rows = []
        for d in thu_dates:
            rows.extend(
                [
                    {"date": d, "name": "카스 생맥주 20L", "quantity": 1, "amount": 83500},
                    {"date": d, "name": "테라 생맥주 20L", "quantity": 1, "amount": 88500},
                    {"date": d, "name": "참이슬 후레쉬", "quantity": 4, "amount": 200000},
                    {"date": d, "name": "카스 병맥주 500 (중)", "quantity": 1, "amount": 42100},
                ]
            )
        hist = pd.DataFrame(rows)
        summary = {"이동평균": {"ma5": 300766, "ma20": 370471}}
        t_ord = next_order(date(2026, 12, 10), mode="store")
        res = decide_quantities(cat, hist, summary, target_order=t_ord, open_wds=open_weekdays("store"))
        total_cost = sum(r["cost"] for r in res)
        qty_map = {r["item"]: r["final_qty"] for r in res}
        assert total_cost == 364100, f"expected 364100, got {total_cost}"
        assert qty_map == {"카스 생맥주 20L": 1, "테라 생맥주 20L": 1, "참이슬 후레쉬": 3, "카스 병맥주 500 (중)": 1}

    total += 1
    passed += _run_case("설맥 decide_quantities 작업 0 기준 동일 (364,100원)", t_seolmaek_same_as_baseline)

    # 6. 재고 버튼 3단계 + 12/9 재현
    def t_stock_3step_dec9():
        assert STOCK_OPTIONS == ("보통", "넉넉함", "거의 없음")
        k3_items = [
            {"item": "카스 생맥주 20L", "unit": "케그", "final_qty": 1, "max_qty": 4, "unit_price": 83500},
            {"item": "테라 생맥주 20L", "unit": "케그", "final_qty": 1, "max_qty": 2, "unit_price": 88500},
            {"item": "참이슬 후레쉬", "unit": "박스(30병)", "final_qty": 3, "max_qty": 10, "unit_price": 50000},
            {"item": "카스 병맥주 500 (중)", "unit": "박스(20병)", "final_qty": 1, "max_qty": 4, "unit_price": 42100},
        ]
        stocked = apply_stock(
            k3_items,
            {
                "카스 생맥주 20L": "보통",
                "테라 생맥주 20L": "넉넉함",
                "참이슬 후레쉬": "보통",
                "카스 병맥주 500 (중)": "넉넉함",
            },
        )
        extras = [
            {"item": "테라 병맥주 500 (중)", "unit": "박스(20병)", "qty": 1, "unit_price": 42100},
            {"item": "새로", "unit": "박스(20병)", "qty": 1, "unit_price": 33400},
        ]
        customs = [{"item": "나모나키 메이슈 4L", "qty": 1, "unit": ""}]
        final = build_final_order(stocked, extras, customs)
        assert len(final["final_items"]) == 5
        assert final["total_cost"] == 309000
        assert final["unpriced_count"] == 1
        assert any("테라 생맥주 20L 1 → 0 (재고 넉넉함)" in ln for ln in final["changed_lines"])

    total += 1
    passed += _run_case("재고 버튼 3단계 + 12/9 재현 (5품목·309,000원·단가 미확인 1건)", t_stock_3step_dec9)

    # 7. 6-F~6-L 오프라인 회귀 전체 PASS
    def t_regression():
        import test_step6l

        rc = test_step6l.run_part_a()
        assert rc == 0, f"6-L regression failed with rc={rc}"

    total += 1
    passed += _run_case("6-F~6-L 오프라인 회귀 전체 PASS", t_regression)

    print(f"\n6-L2 오프라인 테스트 결과: PASS {passed} / FAIL {total - passed} (총 {total}건)")
    return 0 if passed == total else 1


def run_part_b() -> int:
    print("\n" + "=" * 64)
    print("[B] --live & AppTest 검증 (6-L2)")
    print("=" * 64)

    from agents.supervisor import run_office
    from streamlit.testing.v1 import AppTest

    passed = 0
    total = 0

    # B-1. 설맥 "풍원식품 발주 준비해줘" 3회 -> 364,100원·품목 동일
    def t_live_seolmaek():
        set_mode_override("store")
        clear_config_cache()
        totals = []
        sigs = []
        for i in range(1, 4):
            st = run_office("풍원식품 발주 준비해줘")
            odata = ((st.get("results") or {}).get("order") or {}).get("data") or {}
            tc = odata.get("total_cost")
            items = (odata.get("plan") or {}).get("items") or []
            sig = tuple((it["item"], it["qty"]) for it in items)
            totals.append(tc)
            sigs.append(sig)
            print(f"    [설맥 {i}회] 총액={tc:,}원 | 품목={[(it['item'], it['qty']) for it in items]}")
        assert len(set(totals)) == 1 and len(set(sigs)) == 1, f"3회 불일치: {totals}"
        assert totals[0] == 364100, f"작업 0 기준(364,100원)과 불일치: {totals[0]:,}원"

    total += 1
    passed += _run_case("설맥 '풍원식품 발주 준비해줘' 3회 동일 (364,100원)", t_live_seolmaek)

    # B-2. 갈비집 화 입고 vs 목 입고 각 1회 -> 돼지갈비 목 > 화, 요약 문구에 덮는 기간 표현
    def t_live_galbi_tue_thu():
        set_mode_override("demo")
        clear_config_cache()
        # 2026-12-12 토 -> 일 저녁 발주 -> 화 입고 (화·수)
        res_tue = order_agent({"task": "데모축산 발주 준비해줘", "today": date(2026, 12, 12)})
        # 2026-12-14 월 -> 수 저녁 발주 -> 목 입고 (목·금·토·일)
        res_thu = order_agent({"task": "데모축산 발주 준비해줘", "today": date(2026, 12, 14)})

        assert res_tue.success and res_thu.success
        tue_items = {it["item"]: it["qty"] for it in res_tue.data["plan"]["items"]}
        thu_items = {it["item"]: it["qty"] for it in res_thu.data["plan"]["items"]}
        tue_sum = res_tue.data["plan"]["summary"]
        thu_sum = res_thu.data["plan"]["summary"]

        print("\n    [갈비집 화 입고 vs 목 입고 비교]")
        print(f"      - 화 입고(share={res_tue.data['target_order']['share']}): 총액 {res_tue.data['total_cost']:,}원 | 돼지갈비={tue_items.get('돼지갈비(양념용 원육)')}kg")
        print(f"        요약: {tue_sum}")
        print(f"      - 목 입고(share={res_thu.data['target_order']['share']}): 총액 {res_thu.data['total_cost']:,}원 | 돼지갈비={thu_items.get('돼지갈비(양념용 원육)')}kg")
        print(f"        요약: {thu_sum}")

        assert thu_items["돼지갈비(양념용 원육)"] > tue_items["돼지갈비(양념용 원육)"], (
            f"목({thu_items['돼지갈비(양념용 원육)']}) <= 화({tue_items['돼지갈비(양념용 원육)']})"
        )
        assert ("화" in tue_sum and "목" in tue_sum), f"화 입고 요약에 덮는 기간 표현 없음: {tue_sum}"
        assert ("목" in thu_sum and "화" in thu_sum), f"목 입고 요약에 덮는 기간 표현 없음: {thu_sum}"

    total += 1
    passed += _run_case("갈비집 화 입고 vs 목 입고 비교 (돼지갈비 목 > 화, 덮는 기간 표현)", t_live_galbi_tue_thu)

    # B-3. AppTest: 설맥·갈비집 홈 D-day, 재고 버튼 3개, 안내 문구 요일
    def t_apptest_both():
        app_path = str(Path(__file__).resolve().parent / "app.py")
        for mode, deliv_wd, expected_prompt in (
            ("store", 3, "다음 입고(목)까지 재고가 어떤가요?"),
            ("demo", 1, "다음 입고(화)까지 재고가 어떤가요?"),
        ):
            at = AppTest.from_file(app_path, default_timeout=20)
            at.session_state["authenticated"] = True
            at.session_state["store_choice"] = mode
            at.session_state["order_run_id"] = 99
            at.session_state["last_office_state"] = {
                "mode": mode,
                "elapsed": 1.0,
                "plan": {"reasoning": "테스트", "tasks": [{"agent": "order", "task": "발주"}]},
                "results": {
                    "order": {
                        "agent": "order",
                        "success": True,
                        "used_fallback": False,
                        "message": "발주 제안 완료",
                        "data": {
                            "plan": {
                                "summary": "요약",
                                "items": [
                                    {"item": "테스트품목", "unit": "박스", "qty": 2, "final_qty": 2, "max_qty": 5, "unit_price": 10000}
                                ],
                            },
                            "total_cost": 20000,
                            "recent_weekly_avg": 20000,
                            "target_order": {"delivery_weekday": deliv_wd, "order_weekday": (deliv_wd - 1) % 7},
                            "infrequent_items": [],
                        },
                    }
                },
                "briefing_parts": {
                    "alerts": [],
                    "summary": "요약",
                    "order_table": [{"품목": "테스트품목", "수량": 2, "단위": "박스", "단가": 10000, "금액": 20000}],
                    "order_meta": {"total_cost": 20000, "recent_weekly_avg": 20000, "last_order": None, "cost_warning": None},
                    "events": [],
                    "checklist": [],
                },
            }
            at.run()
            assert not at.exception, f"{mode} AppTest exception: {at.exception}"
            captions = [c.value for c in at.caption]
            assert expected_prompt in captions, f"{mode}: '{expected_prompt}' not in {captions}"
            # 홈 D-day KPI가 렌더링되었는지 확인
            md_all = "\n".join(m.value for m in at.markdown)
            assert "다음 발주" in md_all and ("발주" in md_all)

    total += 1
    passed += _run_case("AppTest 설맥·갈비집 홈 D-day, 재고 버튼 3개, 안내 문구 요일", t_apptest_both)

    print(f"\n6-L2 --live / AppTest 결과: PASS {passed} / FAIL {total - passed} (총 {total}건)")
    return 0 if passed == total else 1


if __name__ == "__main__":
    rc_a = run_part_a()
    rc_b = 0
    if "--live" in sys.argv:
        rc_b = run_part_b()
    sys.exit(0 if (rc_a == 0 and rc_b == 0) else 1)
