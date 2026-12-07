"""
6-F 메뉴 온도 표현·'예약 필수' 코드 안전장치 검증 스크립트.
기본 실행 시 API 호출 없이 오프라인 단위 테스트(A)를 수행하며,
--live 인자를 주면 run_office("이번 주말 장사 준비해줘") 3회 실제 실행 검증(B)을 함께 수행한다.
"""

from __future__ import annotations

import re
import sys

from agents.content import (
    _RESV_MUST,
    _apply_fact_guards,
    _fix_resv_text,
    _fix_temp_text,
)


def run_unit_tests() -> bool:
    """Part A: API 호출 없는 오프라인 단위 테스트를 실행하고 PASS/FAIL 개수를 출력한다."""
    cases = []

    # 온도 표현 테스트
    temp_cases = [
        ("따뜻한 '오레오빙수'", "'오레오빙수'", 1),
        ("따뜻한 오레오 빙수 어때요", "오레오 빙수 어때요", 1),
        ("따끈한 카스생맥주", "카스생맥주", 1),
        ("차가운 김치찌개", "김치찌개", 1),
        ("따뜻한 실내에서 생맥주 한잔", "따뜻한 실내에서 생맥주 한잔", 0),
        ("따뜻한 분위기의 생맥주", "따뜻한 분위기의 생맥주", 0),
        ("따뜻한 반반 치킨과 시원한 생맥주", "따뜻한 반반 치킨과 시원한 생맥주", 0),
        ("시원한 국물 어묵탕", "시원한 국물 어묵탕", 0),
        ("뜨끈한 어묵탕", "뜨끈한 어묵탕", 0),
    ]
    for src, expected, exp_cnt in temp_cases:
        def _make_temp_fn(s=src, e=expected, c=exp_cnt):
            def _fn():
                out, fixed = _fix_temp_text(s)
                assert out == e, f"expected={e!r}, actual={out!r}"
                assert len(fixed) == c, f"expected_fixes={c}, actual={len(fixed)} ({fixed})"
            return _fn
        cases.append((f"_fix_temp_text({src!r})", _make_temp_fn()))

    # 예약 표현 테스트
    resv_cases = [
        ("예약은 필수!", "예약 가능!", 1),
        ("단체 손님은 예약 필수입니다.", "단체 손님은 예약 가능합니다.", 1),
        ("사전 예약 필수", "예약 가능", 1),
        ("필수 예약", "예약 가능", 1),
        ("예약은 필수 아니지만, 미리 전화 주세요", "예약은 필수 아니지만, 미리 전화 주세요", 0),
        ("예약은 필수가 아니에요", "예약은 필수가 아니에요", 0),
        ("예약이 필수는 아니지만", "예약이 필수는 아니지만", 0),
        ("예약 필수는 아닙니다", "예약 필수는 아닙니다", 0),
        ("필수 예약은 아니에요", "필수 예약은 아니에요", 0),
    ]
    for src, expected, exp_cnt in resv_cases:
        def _make_resv_fn(s=src, e=expected, c=exp_cnt):
            def _fn():
                out, fixed = _fix_resv_text(s)
                assert out == e, f"expected={e!r}, actual={out!r}"
                assert len(fixed) == c, f"expected_fixes={c}, actual={len(fixed)} ({fixed})"
            return _fn
        cases.append((f"_fix_resv_text({src!r})", _make_resv_fn()))

    # _apply_fact_guards 통합 테스트 1 (매장 정보에 예약 필수 명시 → 수정 안 함)
    def _guard_case_1():
        d = {"instagram": "예약은 필수!"}
        w = _apply_fact_guards(d, "- 예약: 필수", [])
        assert d["instagram"] == "예약은 필수!", f"unexpected change: {d}"
        assert w == [], f"expected empty warnings, got: {w}"

    cases.append(("_apply_fact_guards(매장 예약 필수 허용)", _guard_case_1))

    # _apply_fact_guards 통합 테스트 2 (온도 + 예약 동시 수정, warnings 2줄)
    def _guard_case_2():
        d = {
            "instagram": "따뜻한 '오레오빙수' 예약은 필수!",
            "shorts_script": ["따뜻한 오레오 빙수"],
        }
        w = _apply_fact_guards(d, "- 예약: 가능", [])
        assert d["instagram"] == "'오레오빙수' 예약 가능!", f"actual instagram: {d['instagram']!r}"
        assert d["shorts_script"] == ["오레오 빙수"], f"actual shorts: {d['shorts_script']!r}"
        assert len(w) == 2, f"expected 2 warnings, got {len(w)}: {w}"

    cases.append(("_apply_fact_guards(온도+예약 동시 수정)", _guard_case_2))

    passed = 0
    failed = 0
    print("=" * 64)
    print("[A] 오프라인 단위 테스트")
    print("=" * 64)
    for name, fn in cases:
        try:
            fn()
            passed += 1
            print(f"  PASS: {name}")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL: {name} -> {e}")

    print(f"\n단위 테스트 결과: PASS {passed} / FAIL {failed} (총 {len(cases)}건)")
    return failed == 0


def run_live_tests(runs: int = 3) -> bool:
    """Part B: run_office('이번 주말 장사 준비해줘')를 3회 실행해 홍보 문구 안전성을 검증한다."""
    from agents.supervisor import run_office

    print("\n" + "=" * 64)
    print(f"[B] 실제 실행 검증 (--live, {runs}회)")
    print("=" * 64)

    all_ok = True
    for idx in range(1, runs + 1):
        state = run_office("이번 주말 장사 준비해줘")
        content_res = (state.get("results") or {}).get("content") or {}
        cdata = content_res.get("data") or {}
        warnings = cdata.get("warnings") or []

        texts = [
            str(cdata.get("instagram") or ""),
            str(cdata.get("blog_title") or ""),
            str(cdata.get("blog_intro") or ""),
            "\n".join(str(x) for x in (cdata.get("shorts_script") or [])),
        ]
        joined = "\n".join(texts)

        # 1) 따뜻한/따끈한/뜨거운 바로 뒤 빙수·생맥주·냉면 조합 검사 (_fix_temp_text로 추가 수정 0건 확인)
        _, remaining_temp = _fix_temp_text(joined)
        # 2) 예약 + 필수 조합 검사
        resv_hits = _RESV_MUST.findall(joined)
        # 3) 계절 불일치 warnings 검사
        season_warns = [w for w in warnings if "계절" in str(w)]
        # 4) 부정문이 깨진 표현("예약 가능 아니") 검사
        broken_neg = "예약 가능 아니" in joined

        ok = (
            (len(remaining_temp) == 0)
            and (len(resv_hits) == 0)
            and (len(season_warns) == 0)
            and (not broken_neg)
        )
        if not ok:
            all_ok = False

        print(f"\n--- [{idx}회] {'PASS' if ok else 'FAIL'} (mode={state.get('mode')}, elapsed={state.get('elapsed')}초) ---")
        print(
            f"  온도 모순 잔여: {len(remaining_temp)}건 | 예약 필수 잔여: {len(resv_hits)}건 | "
            f"계절 불일치 경고: {len(season_warns)}건 | 부정문 깨짐: {broken_neg}"
        )
        print(f"  warnings({len(warnings)}건): {warnings}")
        print(f"  instagram: {cdata.get('instagram', '')}")

    print(f"\n실제 실행 검증 결과: {'ALL PASS' if all_ok else 'FAILED'}")
    return all_ok


def main() -> None:
    unit_ok = run_unit_tests()
    if not unit_ok:
        sys.exit(1)

    if "--live" in sys.argv:
        live_ok = run_live_tests(runs=3)
        if not live_ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
