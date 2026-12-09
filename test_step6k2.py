"""
6-K2 발주 수량 코드 결정(decide_quantities)·지역 해시태그 보장·예약 문구 정리 검증 스크립트.
기본 실행 시 오프라인 단위·회귀 테스트(A)를 수행하며,
--live 인자를 주면 설맥 3회 완전 동일 발주 + 갈비집 2회 동일 발주·해시태그·예약 검증(B)을 수행한다.
"""

from __future__ import annotations

import re
import sys

import pandas as pd

from agents.content import _apply_fact_guards, _clean_awkward_resv_neg, _ensure_region_hashtags
from agents.datasource import set_mode_override
from agents.order import decide_quantities
from agents.store_config import get_config


def run_unit_tests() -> bool:
    """Part A: API 호출 없는 오프라인 단위·회귀 테스트(1~4)를 실행한다."""
    cases = []

    sample_catalog = [
        {"item": "품목A", "unit": "박스", "max_qty": 10, "typical": "2~6", "unit_price": 10000, "ordered_weeks": "15/15"},
        {"item": "품목B", "unit": "케그", "max_qty": 3, "typical": "1~3", "unit_price": 50000, "ordered_weeks": "12/15"},
        {"item": "저빈도C", "unit": "kg", "max_qty": 5, "typical": "1~2", "unit_price": 30000, "ordered_weeks": "3/15"},
    ]
    # 4회 발주 이력: 품목A = [2, 4, 4, 6] -> 중앙값 4 / 품목B = 2회만 있음(<4) -> typical 하한 1
    hist_rows = [
        {"date": "2026-11-12", "name": "품목A", "quantity": 2, "amount": 20000},
        {"date": "2026-11-19", "name": "품목A", "quantity": 4, "amount": 40000},
        {"date": "2026-11-26", "name": "품목A", "quantity": 4, "amount": 40000},
        {"date": "2026-12-03", "name": "품목A", "quantity": 6, "amount": 60000},
        {"date": "2026-11-26", "name": "품목B", "quantity": 3, "amount": 150000},
        {"date": "2026-12-03", "name": "품목B", "quantity": 3, "amount": 150000},
    ]
    hist_df = pd.DataFrame(hist_rows)

    # 1-1. 같은 입력 3회 완전 동일 + 중앙값 + 4회 미만 하한 + 저빈도 제외
    def _case_decide_deterministic():
        summary = {"요일별_평균매출": {"화": 100, "수": 100, "목": 100}, "최근4주_주간평균매출": 300}
        r1 = decide_quantities(sample_catalog, hist_df, summary)
        r2 = decide_quantities(sample_catalog, hist_df, summary)
        r3 = decide_quantities(sample_catalog, hist_df, summary)
        assert r1 == r2 == r3, "같은 입력에 결과가 다름"
        names = [x["item"] for x in r1]
        assert names == ["품목A", "품목B"], f"저빈도C가 제외되어야 함: {names}"
        a, b = r1[0], r1[1]
        assert a["base_qty"] == 4 and a["adjust"] == 0 and a["final_qty"] == 4
        assert b["base_qty"] == 1 and b["adjust"] == 0 and b["final_qty"] == 1

    cases.append(("decide_quantities 동일 입력 3회 일치·중앙값·4회 미만 하한·저빈도 제외", _case_decide_deterministic))

    # 1-2. +10% 이상 (+1) / -10% 이하 (-1) / typical 자르기 / max_qty 자르기
    def _case_decide_adjust_and_clamp():
        up_summary = {"요일별_평균매출": {"화": 200, "수": 200}, "최근4주_주간평균매출": 300}  # +33%
        res_up = decide_quantities(sample_catalog, hist_df, up_summary)
        assert res_up[0]["adjust"] == 1 and res_up[0]["final_qty"] == 5  # 4+1
        assert res_up[1]["adjust"] == 1 and res_up[1]["final_qty"] == 2  # 1+1

        dn_summary = {"요일별_평균매출": {"화": 100, "수": 100}, "최근4주_주간평균매출": 300}  # -33%
        res_dn = decide_quantities(sample_catalog, hist_df, dn_summary)
        assert res_dn[0]["adjust"] == -1 and res_dn[0]["final_qty"] == 3  # 4-1
        assert res_dn[1]["adjust"] == -1 and res_dn[1]["final_qty"] == 1  # 1-1 -> typical 하한 1로 클램프

        # typical 상한 및 max_qty 클램프 + 사용자 요청 직접 지정
        tight_cat = [
            {"item": "상한품목", "unit": "개", "max_qty": 3, "typical": "1~5", "unit_price": 1000, "ordered_weeks": "15/15"}
        ]
        tight_hist = pd.DataFrame(
            [{"date": f"2026-11-{d:02d}", "name": "상한품목", "quantity": 5, "amount": 5000} for d in (5, 12, 19, 26)]
        )
        res_clamp = decide_quantities(tight_cat, tight_hist, up_summary)
        assert res_clamp[0]["final_qty"] == 3, f"max_qty=3 초과: {res_clamp}"

        res_explicit = decide_quantities(sample_catalog, hist_df, dn_summary, request_text="저빈도C 8kg 꼭 넣어줘")
        c_row = [x for x in res_explicit if x["item"] == "저빈도C"]
        assert len(c_row) == 1 and c_row[0]["final_qty"] == 5, f"명시 수량 max_qty=5 제한 실패: {c_row}"

    cases.append(("decide_quantities +10%/-10% 보정·typical/max_qty 자르기·직접 지정", _case_decide_adjust_and_clamp))

    # 2. 해시태그 4개 케이스
    def _case_hashtags():
        regions = ["가평맛집", "가평갈비"]
        # 5개 + 지역 없음 -> 마지막 교체
        t5 = _ensure_region_hashtags("본문\n#하나 #둘 #셋 #넷 #다섯", regions)
        tags5 = re.findall(r"#([0-9A-Za-z가-힣_]+)", t5)
        assert tags5 == ["하나", "둘", "셋", "넷", "가평맛집"], f"actual={tags5}"
        # 3개 + 지역 없음 -> 추가
        t3 = _ensure_region_hashtags("본문\n#하나 #둘 #셋", regions)
        tags3 = re.findall(r"#([0-9A-Za-z가-힣_]+)", t3)
        assert tags3 == ["하나", "둘", "셋", "가평맛집"], f"actual={tags3}"
        # 이미 있음 -> 그대로
        t_ok = _ensure_region_hashtags("본문\n#가평갈비 #하나 #둘", regions)
        tags_ok = re.findall(r"#([0-9A-Za-z가-힣_]+)", t_ok)
        assert tags_ok == ["가평갈비", "하나", "둘"], f"actual={tags_ok}"
        # 7개 -> 5개
        t7 = _ensure_region_hashtags("본문\n#가평맛집 #a #b #c #d #e #f", regions)
        tags7 = re.findall(r"#([0-9A-Za-z가-힣_]+)", t7)
        assert len(tags7) == 5 and tags7[0] == "가평맛집", f"actual={tags7}"

    cases.append(("인스타 해시태그(5개 교체 / 3개 추가 / 유지 / 7개→5개)", _case_hashtags))

    # 3. 예약 문구 정리
    def _case_resv():
        d = {"instagram": "예약은 필수입니다. 예약은 필수 아니지만 가능하니 전화주세요."}
        _apply_fact_guards(d, "- 예약: 가능", [])
        cleaned = _clean_awkward_resv_neg(d["instagram"], "- 예약: 가능")
        assert "필수 아니지만" not in cleaned and "필수는 아니지만" not in cleaned, f"actual={cleaned!r}"
        assert "예약" in cleaned and "가능" in cleaned, f"예약 안내 누락: {cleaned!r}"

    cases.append(("예약 문구('예약은 필수입니다'·'필수 아니지만' 정리)", _case_resv))

    # 4. 6-F ~ 6-K 오프라인 회귀
    def _case_regressions():
        import test_step6k

        assert test_step6k.run_unit_tests(), "6-K(6-F~6-I 포함) 오프라인 회귀 실패"

    cases.append(("6-F~6-K 오프라인 회귀 전체 PASS", _case_regressions))

    passed = 0
    failed = 0
    print("=" * 64)
    print("[A] 오프라인 단위 테스트 (6-K2)")
    print("=" * 64)
    for name, fn in cases:
        try:
            fn()
            passed += 1
            print(f"  PASS: {name}")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL: {name} -> {e}")

    print(f"\n6-K2 오프라인 테스트 결과: PASS {passed} / FAIL {failed} (총 {len(cases)}건)")
    return failed == 0


def run_live_tests() -> bool:
    """Part B: 설맥 3회 완전 동일 발주 + 갈비집 2회 동일 발주·해시태그·예약 검증."""
    from agents.supervisor import run_office

    print("\n" + "=" * 64)
    print("[B] 실제 실행 검증 (--live)")
    print("=" * 64)

    all_ok = True

    # 1. 설맥(store) 3회
    print("\n--- [1. 설맥(store) 발주 준비 3회] ---")
    set_mode_override("store")
    seolmaek_runs = []
    for idx in range(1, 4):
        st = run_office("풍원식품 발주 준비해줘")
        odata = ((st.get("results") or {}).get("order") or {}).get("data") or {}
        items = (odata.get("plan") or {}).get("items") or []
        tc = odata.get("total_cost")
        sig = (tc, tuple((it["item"], it["qty"]) for it in items))
        seolmaek_runs.append((tc, items, sig))
        print(f"  [{idx}회] 총액: {tc:,}원 | 품목수: {len(items)} | warnings: {odata.get('warnings', [])}")
        if idx == 1:
            print("       품목별 (base_qty / adjust / final_qty / cost):")
            for it in items:
                print(
                    f"         - {it['item']} ({it['unit']}): "
                    f"base={it.get('base_qty')}, adjust={it.get('adjust'):+d}, "
                    f"final={it.get('final_qty')}, 금액={it.get('cost'):,}원"
                )

    same_3 = len({r[2] for r in seolmaek_runs}) == 1
    print(f"  -> 설맥 3회 완전 동일 여부: {same_3}")
    if not same_3:
        all_ok = False

    # 2. 갈비집(demo) 2회
    print("\n--- [2. 갈비집(demo) 주말 준비 2회] ---")
    set_mode_override("demo")
    galbi_regions = get_config("demo").get("region_tags") or []
    galbi_runs = []
    for idx in range(1, 3):
        st = run_office("이번 주말 장사 준비해줘")
        res = st.get("results") or {}
        odata = (res.get("order") or {}).get("data") or {}
        items = (odata.get("plan") or {}).get("items") or []
        tc = odata.get("total_cost")
        cdata = (res.get("content") or {}).get("data") or {}
        insta = str(cdata.get("instagram") or "")
        tags = re.findall(r"#([0-9A-Za-z가-힣_]+)", insta)
        has_region = any(any(rt in t or t in rt for rt in galbi_regions) for t in tags)
        no_awk = ("필수 아니지만" not in insta) and ("필수는 아니지만" not in insta)
        sig = (tc, tuple((it["item"], it["qty"]) for it in items))
        galbi_runs.append(sig)

        ok = (len(tags) <= 5) and has_region and no_awk
        if not ok:
            all_ok = False

        print(f"  [{idx}회] 발주 총액: {tc:,}원 | 태그({len(tags)}개): {tags} | 지역태그={has_region} | 부정문0={no_awk}")
        print(f"       인스타: {insta}")

    galbi_same = len(set(galbi_runs)) == 1
    print(f"  -> 갈비집 발주 2회 완전 동일 여부: {galbi_same}")
    if not galbi_same:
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
