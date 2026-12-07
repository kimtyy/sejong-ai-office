"""
6-I 과일맥주·과일빙수 메뉴 설명·가격 안내 규칙·블로그 태그 정리 검증 스크립트.
기본 실행 시 API 호출 없이 오프라인 단위 테스트(A)를 수행하며,
--live 인자를 주면 손님 응대 4회 + 블로그 본문 1회 실제 실행 검증(B)을 수행한다.
"""

from __future__ import annotations

import os
import sys
import time

from agents.content import _clean_tags, blog_full_agent
from agents.customer import _extract_menu_section
from agents.store_profile import get_store_info


def run_unit_tests() -> bool:
    """Part A: API 호출 없는 오프라인 단위 테스트를 실행한다."""
    cases = []

    # 1. store 모드 매장 정보 및 메뉴 섹션에 4개 핵심어 포함 확인
    def _case_store_menu_keywords():
        orig = os.environ.get("DATA_MODE")
        os.environ["DATA_MODE"] = "store"
        try:
            info = get_store_info()
            menu_sec = _extract_menu_section(info)
            for kw in ("눈꽃과일맥주 6,000원", "과일 시럽", "과일생맥주 위에 눈꽃", "연유"):
                assert kw in info, f"get_store_info()에 {kw!r} 없음"
                assert kw in menu_sec, f"_extract_menu_section()에 {kw!r} 없음"
        finally:
            if orig is None:
                os.environ.pop("DATA_MODE", None)
            else:
                os.environ["DATA_MODE"] = orig

    cases.append(("store_info & _extract_menu_section 과일맥주·과일빙수 설명 포함", _case_store_menu_keywords))

    # 2. _clean_tags 동작 확인
    def _case_clean_tags():
        orig = os.environ.get("DATA_MODE")
        os.environ["DATA_MODE"] = "store"
        try:
            info = get_store_info()
            cleaned = _clean_tags(
                ["가평맛집", "디저트카페", "친구들과", "눈꽃맥주", "가평 술집"],
                info,
            )
            assert cleaned == ["가평맛집", "눈꽃맥주"], f"actual={cleaned!r}"
        finally:
            if orig is None:
                os.environ.pop("DATA_MODE", None)
            else:
                os.environ["DATA_MODE"] = orig

    cases.append(("_clean_tags(금지 업종·조사·띄어쓰기 제거)", _case_clean_tags))

    passed = 0
    failed = 0
    print("=" * 64)
    print("[A] 오프라인 단위 테스트 (6-I)")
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


def run_live_tests() -> bool:
    """Part B: 손님 응대 4회 + blog_full_agent 1회 검증."""
    from agents.registry import run_agent

    print("\n" + "=" * 64)
    print("[B] 실제 실행 검증 (--live)")
    print("=" * 64)

    all_ok = True
    store_info = get_store_info()

    # 1. 손님 응대 4회
    questions = [
        "눈꽃맥주 종류랑 가격 알려주세요",
        "눈꽃과일맥주 얼마예요?",
        "과일생맥주랑 눈꽃과일맥주 차이가 뭐예요?",
        "과일빙수는 어떻게 나와요?",
    ]
    print("\n--- [손님 응대 4회] ---")
    for idx, q in enumerate(questions, 1):
        res = run_agent("customer", {"task": q, "question": q})
        ans = (res.data or {}).get("answer", "")
        print(f"\n[{idx}] Q: {q}")
        print(f"    A (success={res.success}, fallback={res.used_fallback}): {ans}")

        if idx == 1:
            has_prices = all(p in ans for p in ("5,000", "7,000", "6,000"))
            lumped = "각각 5,000" in ans or "각각 6,000" in ans or "각각 7,000" in ans
            if not (has_prices and not lumped):
                all_ok = False
                print(f"    [체크 실패] 3종 가격 포함={has_prices}, 뭉뚱그림={lumped}")
        elif idx == 2:
            if "6,000" not in ans:
                all_ok = False
                print("    [체크 실패] 6,000원 미포함")
        elif idx == 3:
            if not ("시럽" in ans and "눈꽃" in ans):
                all_ok = False
                print("    [체크 실패] 과일생맥주/눈꽃과일맥주 차이 설명 누락")
        elif idx == 4:
            if not ("연유" in ans and "과일" in ans):
                all_ok = False
                print("    [체크 실패] 과일빙수 설명(과일·연유) 누락")

    # 2. blog_full_agent 1회
    print("\n--- [블로그 본문 1회] ---")
    t0 = time.time()
    bres = blog_full_agent(
        {
            "blog_title": "겨울 주말, 설맥 가평현리점에서 즐기는 눈꽃맥주와 과일빙수",
            "blog_intro": "추운 겨울밤, 따뜻한 실내에서 특별한 한잔이 생각날 때 설맥 가평현리점을 찾아주세요.",
            "featured_menus": ["눈꽃맥주", "과일빙수"],
            "instagram": "",
        }
    )
    elapsed = round(time.time() - t0, 2)
    bdata = bres.data or {}
    paras = bdata.get("paragraphs") or []
    tags = bdata.get("tags") or []
    warnings = bdata.get("warnings") or []

    # 금지 태그 0건 확인
    cleaned_check = _clean_tags(tags, store_info)
    bad_tags = [t for t in tags if t not in cleaned_check]
    if not bres.success or len(paras) < 4 or bad_tags:
        all_ok = False

    print(f"  결과: {'PASS' if (bres.success and len(paras) >= 4 and not bad_tags) else 'FAIL'} ({elapsed}초)")
    print(f"  문단 수: {len(paras)}개 | 금지 태그: {bad_tags} | warnings: {warnings}")
    print(f"  tags: {tags}")
    print("  [본문 전문]")
    for p_i, p in enumerate(paras, 1):
        print(f"    ({p_i}) {p}")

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
