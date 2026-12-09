"""
6-L 검증 스크립트:
  [A] 오프라인 단위 테스트:
      1. apply_stock: 그대로 / 재고 충분 / 재고 조금 / 재고 없음, 0 미만 불가, max_qty 상한
      2. 12/9 재현: 6-K3 제안 + 재고 체크 + 가끔 품목(테라 병 1, 새로 1) + 직접 추가(나모나키 메이슈 4L 1)
         -> 사장님 실제 주문 5개 품목과 동일, 단가 미확인 1건, 발주 문자·비교 CSV 검증
      3. _format_trend_note: 실제 바뀐 품목만 언급 / 바뀐 품목 없으면 '그대로예요'
      4. 6-F ~ 6-K3 오프라인 회귀 전체 PASS
  [B] 로컬 앱 검증 (Streamlit AppTest):
      - 설맥 발주 -> 재고 버튼 -> 최종 주문표·복사 문자·CSV 확인
      - 갈비집(데모) 모드에서도 같은 화면이 업종 품목(마장동축산·한우 등심 등)으로 동작
"""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path
import sys

import pandas as pd

from agents.order import (
    _format_trend_note,
    apply_stock,
    build_final_order,
    format_order_sms,
)
from agents.store_config import get_config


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
    print("[A] 오프라인 단위 테스트 (6-L)")
    print("=" * 64)

    passed = 0
    total = 0

    # 1. apply_stock 4가지 선택지 + 0 미만 불가 + max_qty 상한
    def t_apply_stock():
        items = [
            {"item": "품목A", "unit": "박스", "final_qty": 3, "max_qty": 5, "unit_price": 10000},
            {"item": "품목B", "unit": "박스", "final_qty": 2, "max_qty": 5, "unit_price": 20000},
            {"item": "품목C", "unit": "케그", "final_qty": 1, "max_qty": 3, "unit_price": 50000},
            {"item": "품목D", "unit": "케그", "final_qty": 3, "max_qty": 3, "unit_price": 50000},
            {"item": "품목E", "unit": "봉", "final_qty": 0, "max_qty": 4, "unit_price": 5000},
        ]
        res = apply_stock(
            items,
            {
                "품목A": "그대로",
                "품목B": "재고 충분",
                "품목C": "재고 조금",
                "품목D": "재고 없음",
                "품목E": "재고 조금",
            },
        )
        by_name = {r["item"]: r for r in res}
        assert by_name["품목A"]["user_qty"] == 3 and by_name["품목A"]["stock_choice"] == "그대로"
        assert by_name["품목B"]["user_qty"] == 0 and by_name["품목B"]["stock_choice"] == "재고 충분"
        assert by_name["품목C"]["user_qty"] == 0 and by_name["품목C"]["stock_choice"] == "재고 조금"
        # max_qty 상한(3) 준수
        assert by_name["품목D"]["user_qty"] == 3 and by_name["품목D"]["stock_choice"] == "재고 없음"
        # 0 미만 불가
        assert by_name["품목E"]["user_qty"] == 0

        # 재고 없음이 max_qty 미만일 때는 +1 정상 증가
        res2 = apply_stock([{"item": "품목F", "unit": "박스", "final_qty": 2, "max_qty": 5, "unit_price": 10000}], {"품목F": "재고 없음"})
        assert res2[0]["user_qty"] == 3, f"expected 3, got {res2[0]['user_qty']}"

    total += 1
    passed += _run_case("apply_stock (그대로/충분/조금/없음, 0 하한, max_qty 상한)", t_apply_stock)

    # 2. 12/9 실제 발주 재현
    def t_dec9_repro():
        k3_items = [
            {"item": "카스 생맥주 20L", "unit": "케그", "final_qty": 1, "max_qty": 3, "unit_price": 83500},
            {"item": "테라 생맥주 20L", "unit": "케그", "final_qty": 1, "max_qty": 2, "unit_price": 88500},
            {"item": "참이슬 후레쉬", "unit": "박스(30병)", "final_qty": 3, "max_qty": 8, "unit_price": 50000},
            {"item": "카스 병맥주 500 (중)", "unit": "박스(20병)", "final_qty": 1, "max_qty": 4, "unit_price": 42100},
        ]
        stocked = apply_stock(
            k3_items,
            {
                "테라 생맥주 20L": "재고 충분",
                "카스 병맥주 500 (중)": "재고 충분",
            },
        )
        extras = [
            {"item": "테라 병맥주 500 (중)", "unit": "박스(20병)", "qty": 1, "unit_price": 42100},
            {"item": "새로", "unit": "박스(20병)", "qty": 1, "unit_price": 33400},
        ]
        customs = [{"item": "나모나키 메이슈 4L", "qty": 1, "unit": ""}]

        final = build_final_order(stocked, extras, customs)
        final_map = {r["item"]: r["qty"] for r in final["final_items"]}
        expected_map = {
            "카스 생맥주 20L": 1,
            "참이슬 후레쉬": 3,
            "테라 병맥주 500 (중)": 1,
            "새로": 1,
            "나모나키 메이슈 4L": 1,
        }
        assert final_map == expected_map, f"expected {expected_map}, got {final_map}"
        assert final["unpriced_count"] == 1, f"expected 1 unpriced, got {final['unpriced_count']}"
        assert final["total_cost"] == (83500 + 150000 + 42100 + 33400), f"unexpected total {final['total_cost']}"

        # 비교 CSV 컬럼 확인
        df_csv = pd.DataFrame(final["comparison_rows"])
        assert list(df_csv.columns) == ["품목", "앱 제안", "재고 선택", "최종", "단가", "금액"]

        # 발주 문자 포맷 확인
        sms = format_order_sms(final["final_items"], cfg=get_config("store"), today=date(2026, 12, 10))
        assert "풍원식품 발주 (12/16 수)" in sms, f"unexpected sms header: {sms}"
        assert "카스 생맥주 20L 케그 1" in sms
        assert "참이슬 후레쉬 박스 3" in sms
        assert "나모나키 메이슈 4L 1" in sms

        print("\n    [12/9 재현 비교표]")
        for row in final["comparison_rows"]:
            print(
                f"      - {row['품목']}: 앱 제안 {row['앱 제안']} → 최종 {row['최종']} "
                f"({row['재고 선택']}) | 금액: {row['금액'] if row['금액'] != '' else '미확인'}"
            )
        print(f"    최종 합계: {final['total_cost']:,}원 (단가 미확인 {final['unpriced_count']}건 제외)")

    total += 1
    passed += _run_case("12/9 실제 발주 재현 (최종 5품목 일치·단가 미확인 1건·문자·CSV)", t_dec9_repro)

    # 3. 추세 문구: 실제 바뀐 품목만 언급 / 바뀐 품목 없으면 '그대로예요'
    def t_trend_note():
        decided_partial = [
            {"item": "카스 생맥주 20L", "unit": "케그", "base_qty": 1, "final_qty": 1},
            {"item": "참이슬 후레쉬", "unit": "박스(30병)", "base_qty": 4, "final_qty": 3},
        ]
        note1 = _format_trend_note(-18.8, -1, decided_partial)
        assert "참이슬 후레쉬 1박스 줄였어요" in note1, f"unexpected note1: {note1}"
        assert "나머지는 평소 최소 수량이라 그대로예요" in note1, f"unexpected note1: {note1}"
        assert "카스 생맥주" not in note1, f"unchanged item should not appear: {note1}"

        decided_none = [
            {"item": "카스 생맥주 20L", "unit": "케그", "base_qty": 1, "final_qty": 1},
            {"item": "테라 생맥주 20L", "unit": "케그", "base_qty": 1, "final_qty": 1},
        ]
        note2 = _format_trend_note(-15.0, -1, decided_none)
        assert "그대로예요" in note2 and "카스" not in note2, f"unexpected note2: {note2}"

    total += 1
    passed += _run_case("추세 문구 (실제 바뀐 품목만 언급 / 없으면 그대로예요)", t_trend_note)

    # 4. 6-F ~ 6-K3 오프라인 회귀
    def t_regression():
        import test_step6k3

        ok = test_step6k3.run_unit_tests()
        assert ok, "6-K3 regression failed"

    total += 1
    passed += _run_case("6-F~6-K3 오프라인 회귀 전체 PASS", t_regression)

    print(f"\n6-L 오프라인 테스트 결과: PASS {passed} / FAIL {total - passed} (총 {total}건)")
    return 0 if passed == total else 1


def run_part_b() -> int:
    print("\n" + "=" * 64)
    print("[B] 로컬 앱 검증 (Streamlit AppTest: 설맥 + 갈비집)")
    print("=" * 64)

    from streamlit.testing.v1 import AppTest

    app_path = str(Path(__file__).resolve().parent / "app.py")
    passed = 0
    total = 0

    def _make_mock_state(mode: str, items: list, infrequent: list, total_cost: int, trend_note: str) -> dict:
        return {
            "mode": mode,
            "elapsed": 1.2,
            "plan": {"reasoning": "테스트 발주 계획", "tasks": [{"agent": "order", "task": "발주 준비"}]},
            "results": {
                "order": {
                    "agent": "order",
                    "success": True,
                    "used_fallback": False,
                    "message": "발주 제안 완료",
                    "data": {
                        "plan": {"summary": "테스트 요약", "items": items},
                        "total_cost": total_cost,
                        "recent_weekly_avg": total_cost,
                        "trend": -18.8,
                        "trend_note": trend_note,
                        "infrequent_items": infrequent,
                    },
                }
            },
            "briefing_parts": {
                "alerts": [],
                "summary": "테스트 발주 제안을 준비했어요.",
                "order_table": [
                    {
                        "품목": it["item"],
                        "수량": it["final_qty"],
                        "단위": it["unit"],
                        "단가": it["unit_price"],
                        "금액": it["final_qty"] * it["unit_price"],
                    }
                    for it in items
                ],
                "order_meta": {
                    "total_cost": total_cost,
                    "recent_weekly_avg": total_cost,
                    "last_order": None,
                    "cost_warning": None,
                },
                "events": [],
                "checklist": ["☐ 발주 제안 검토 후 주문"],
            },
        }

    # B-1. 설맥 모드 앱 검증
    def t_app_seolmaek():
        at = AppTest.from_file(app_path, default_timeout=20)
        at.session_state["authenticated"] = True
        at.session_state["store_choice"] = "store"
        at.session_state["order_run_id"] = 1
        at.session_state["custom_order_items"] = [{"item": "나모나키 메이슈 4L", "qty": 1, "unit": ""}]
        at.session_state["last_office_state"] = _make_mock_state(
            mode="store",
            items=[
                {"item": "카스 생맥주 20L", "unit": "케그", "qty": 1, "final_qty": 1, "max_qty": 3, "unit_price": 83500},
                {"item": "테라 생맥주 20L", "unit": "케그", "qty": 1, "final_qty": 1, "max_qty": 2, "unit_price": 88500},
                {"item": "참이슬 후레쉬", "unit": "박스(30병)", "qty": 3, "final_qty": 3, "max_qty": 8, "unit_price": 50000},
                {"item": "카스 병맥주 500 (중)", "unit": "박스(20병)", "qty": 1, "final_qty": 1, "max_qty": 4, "unit_price": 42100},
            ],
            infrequent=[
                {"item": "테라 병맥주 500 (중)", "unit": "박스(20병)", "typical_low": 1, "max_qty": 4, "unit_price": 42100, "ordered_weeks": "15주 중 4주"},
                {"item": "새로", "unit": "박스(20병)", "typical_low": 1, "max_qty": 4, "unit_price": 33400, "ordered_weeks": "15주 중 5주"},
            ],
            total_cost=364100,
            trend_note="최근 5일 평균이 20일 평균보다 18.8% 낮아 참이슬 후레쉬 1박스 줄였어요. 나머지는 평소 최소 수량이라 그대로예요.",
        )
        # 테라 생·카스 병 '재고 충분' 선택 + 가끔 품목 2개 체크 상태로 실행
        at.session_state["stock_1_1"] = "재고 충분"
        at.session_state["stock_1_3"] = "재고 충분"
        at.session_state["extra_chk_1_0"] = True
        at.session_state["extra_chk_1_1"] = True
        at.run()
        assert not at.exception, f"AppTest exception: {at.exception}"

        code_blocks = [c.value for c in at.code]
        sms_blocks = [c for c in code_blocks if "발주 (" in c]
        assert sms_blocks, f"SMS code block missing: {code_blocks}"
        sms = sms_blocks[0]
        assert "카스 생맥주 20L 케그 1" in sms and "참이슬 후레쉬 박스 3" in sms, f"unexpected sms: {sms}"
        assert "테라 생맥주" not in sms and "카스 병맥주" not in sms, f"zero-qty item leaked into sms: {sms}"
        assert "테라 병맥주 500 (중) 박스 1" in sms and "새로 박스 1" in sms and "나모나키 메이슈 4L 1" in sms

        md_all = "\n".join(m.value for m in at.markdown)
        assert "309,000원" in md_all, "recalculated final total 309,000원 not shown"
        assert "단가 미확인 1건" in md_all, "unpriced count not shown"
        assert "테라 생맥주 20L 1 → 0 (재고 충분)" in md_all, "changed line not shown"

    total += 1
    passed += _run_case("AppTest 설맥 모드: 재고 체크 + 가끔 품목 + 직접 추가 -> 최종 주문표·문자·CSV", t_app_seolmaek)

    # B-2. 갈비집(데모) 모드 앱 검증
    def t_app_galbi():
        at = AppTest.from_file(app_path, default_timeout=20)
        at.session_state["authenticated"] = True
        at.session_state["store_choice"] = "demo"
        at.session_state["order_run_id"] = 2
        at.session_state["custom_order_items"] = []
        at.session_state["last_office_state"] = _make_mock_state(
            mode="demo",
            items=[
                {"item": "돼지갈비(양념용 원육)", "unit": "kg", "qty": 35, "final_qty": 35, "max_qty": 60, "unit_price": 13500},
                {"item": "소갈비살", "unit": "kg", "qty": 10, "final_qty": 10, "max_qty": 20, "unit_price": 52000},
            ],
            infrequent=[
                {"item": "한우 등심", "unit": "kg", "typical_low": 1, "max_qty": 5, "unit_price": 98000, "ordered_weeks": "4/15"},
            ],
            total_cost=992500,
            trend_note="최근 5일 평균이 20일 평균 대비 +2.1%로 변동 폭이 작아 기본 수량을 유지했어요.",
        )
        at.session_state["stock_2_1"] = "재고 조금"
        at.session_state["extra_chk_2_0"] = True
        at.run()
        assert not at.exception, f"AppTest exception: {at.exception}"

        demo_supplier = get_config("demo")["supplier"]
        code_blocks = [c.value for c in at.code]
        sms_blocks = [c for c in code_blocks if f"{demo_supplier} 발주" in c]
        assert sms_blocks, f"Galbi SMS header missing: {code_blocks}"
        sms = sms_blocks[0]
        assert "돼지갈비(양념용 원육) kg 35" in sms
        assert "소갈비살 kg 9" in sms
        assert "한우 등심 kg 1" in sms

    total += 1
    passed += _run_case("AppTest 갈비집(데모) 모드: 재고 조금 + 한우 등심 추가 -> 거래처 발주 문자", t_app_galbi)

    print(f"\n6-L 로컬 앱 테스트 결과: PASS {passed} / FAIL {total - passed} (총 {total}건)")
    return 0 if passed == total else 1


if __name__ == "__main__":
    rc_a = run_part_a()
    rc_b = run_part_b()
    sys.exit(0 if (rc_a == 0 and rc_b == 0) else 1)
