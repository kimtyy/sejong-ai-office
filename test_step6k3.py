"""
6-K3 발주 보정 기준(5일선 대 20일선 추세)·입고 후 일주일 요약 문구 검증 스크립트.
기본 실행 시 오프라인 단위·회귀 테스트(A)를 수행하며,
--live 인자를 주면 설맥 3회 완전 동일 발주·추세 보정·'내일' 미포함 검증(B)을 수행한다.
"""

from __future__ import annotations

import sys

import pandas as pd

from agents.datasource import set_mode_override
from agents.order import decide_quantities


def run_unit_tests() -> bool:
    """Part A: ma5/ma20 추세 보정(+15%/-15%/+5%/ma없음/3회 동일) + 6-F~6-K2 회귀."""
    cases = []

    cat = [
        {"item": "품목A", "unit": "박스", "max_qty": 10, "typical": "2~6", "unit_price": 10000, "ordered_weeks": "15/15"}
    ]
    hist = pd.DataFrame(
        [{"date": f"2026-11-{d:02d}", "name": "품목A", "quantity": 4, "amount": 40000} for d in (5, 12, 19, 26)]
    )

    def _case_up():
        r = decide_quantities(cat, hist, {"이동평균": {"ma5": 115, "ma20": 100}})
        assert r[0]["trend"] == 15.0 and r[0]["adjust"] == 1 and r[0]["final_qty"] == 5

    def _case_down():
        r = decide_quantities(cat, hist, {"이동평균": {"ma5": 85, "ma20": 100}})
        assert r[0]["trend"] == -15.0 and r[0]["adjust"] == -1 and r[0]["final_qty"] == 3

    def _case_flat():
        r = decide_quantities(cat, hist, {"이동평균": {"ma5": 105, "ma20": 100}})
        assert r[0]["trend"] == 5.0 and r[0]["adjust"] == 0 and r[0]["final_qty"] == 4

    def _case_no_ma():
        r = decide_quantities(cat, hist, {"이동평균": {}})
        assert r[0]["trend"] is None and r[0]["adjust"] == 0 and r[0]["final_qty"] == 4

    def _case_same_3():
        s = {"이동평균": {"ma5": 81, "ma20": 100}}
        r1 = decide_quantities(cat, hist, s)
        r2 = decide_quantities(cat, hist, s)
        r3 = decide_quantities(cat, hist, s)
        assert r1 == r2 == r3

    def _case_regressions():
        import test_step6k2

        assert test_step6k2.run_unit_tests(), "6-F~6-K2 회귀 실패"

    cases.extend(
        [
            ("trend +15% -> adjust +1", _case_up),
            ("trend -15% -> adjust -1", _case_down),
            ("trend +5% -> adjust 0", _case_flat),
            ("ma 없음 -> adjust 0", _case_no_ma),
            ("같은 입력 3회 동일", _case_same_3),
            ("6-F~6-K2 오프라인 회귀 전체 PASS", _case_regressions),
        ]
    )

    passed = 0
    failed = 0
    print("=" * 64)
    print("[A] 오프라인 단위 테스트 (6-K3)")
    print("=" * 64)
    for name, fn in cases:
        try:
            fn()
            passed += 1
            print(f"  PASS: {name}")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL: {name} -> {e}")

    print(f"\n6-K3 오프라인 테스트 결과: PASS {passed} / FAIL {failed} (총 {len(cases)}건)")
    return failed == 0


def run_live_tests() -> bool:
    """Part B: 설맥(store) 3회 실행 -> 완전 동일, adjust -1, 총액 < 589,700, 요약에 '내일' 없음."""
    from agents.supervisor import run_office

    print("\n" + "=" * 64)
    print("[B] 실제 실행 검증 (--live, 설맥 3회)")
    print("=" * 64)

    set_mode_override("store")
    all_ok = True
    runs = []

    for idx in range(1, 4):
        st = run_office("풍원식품 발주 준비해줘")
        odata = ((st.get("results") or {}).get("order") or {}).get("data") or {}
        plan = odata.get("plan") or {}
        summary = str(plan.get("summary") or "")
        items = plan.get("items") or []
        tc = odata.get("total_cost")
        no_tomorrow = "내일" not in summary
        sig = (tc, tuple((it["item"], it["qty"]) for it in items))
        runs.append((tc, items, sig))

        if not no_tomorrow:
            all_ok = False

        print(f"  [{idx}회] 총액: {tc:,}원 | trend={odata.get('trend')}% | '내일' 없음={no_tomorrow}")
        print(f"       요약: {summary}")
        if idx == 1:
            print(f"       추세 보정 문구: {odata.get('trend_note')}")
            print("       품목별 (base_qty / trend / adjust / final_qty / cost):")
            for it in items:
                print(
                    f"         - {it['item']} ({it['unit']}): "
                    f"base={it.get('base_qty')}, trend={it.get('trend')}%, "
                    f"adjust={it.get('adjust'):+d}, final={it.get('final_qty')}, 금액={it.get('cost'):,}원"
                )

    same_3 = len({r[2] for r in runs}) == 1
    lower_than_589700 = runs[0][0] < 589700 if runs else False
    print(f"\n  -> 3회 완전 동일={same_3} | 총액 < 589,700원={lower_than_589700}")
    if not (same_3 and lower_than_589700):
        all_ok = False

    set_mode_override(None)
    print(f"\n실제 실행 검증 결과: {'ALL PASS' if all_ok else 'FAILED'}")
    return all_ok


def main() -> None:
    unit_ok = run_unit_tests()
    if not unit_ok:
        sys.exit(1)

    if "--live" in sys.argv:
        live_ok = run_live_tests()
        if not live_ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
