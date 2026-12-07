"""
6-G 블로그 본문 전체 및 세로 포스터(1024x1536) 검증 스크립트.
기본 실행 시 API 호출 없이 오프라인 단위 테스트(A)를 수행하며,
--live 인자를 주면 실제 블로그 본문 2회 + 세로 포스터 1회 생성 검증(B)을 수행한다.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

from agents.content import (
    _RESV_MUST,
    _fix_temp_text,
    _guard_text_list,
    blog_full_agent,
    blog_full_fallback,
)
from agents.image import _normalize_size, image_agent


def run_unit_tests() -> bool:
    """Part A: API 호출 없는 오프라인 단위 테스트를 실행한다."""
    cases = []

    # 1. _guard_text_list
    def _case_guard_list():
        src = [
            "따뜻한 '오레오빙수' 한 그릇",
            "예약은 필수!",
            "예약은 필수 아니지만 전화 주세요",
        ]
        out, warnings = _guard_text_list(src, "- 예약: 가능")
        expected = [
            "'오레오빙수' 한 그릇",
            "예약 가능!",
            "예약은 필수 아니지만 전화 주세요",
        ]
        assert out == expected, f"expected={expected!r}, actual={out!r}"
        assert len(warnings) == 2, f"expected 2 warnings, got {len(warnings)}: {warnings}"

    cases.append(("_guard_text_list(온도+예약+부정문)", _case_guard_list))

    # 2. blog_full_fallback
    def _case_blog_fallback():
        res = blog_full_fallback({"blog_intro": "도입부"}, "err")
        assert res.success is False, f"expected success=False, got {res.success}"
        assert res.data["paragraphs"] == ["도입부"], f"actual paragraphs={res.data['paragraphs']}"
        assert len(res.data["warnings"]) == 1, f"actual warnings={res.data['warnings']}"

    cases.append(("blog_full_fallback(도입부 폴백)", _case_blog_fallback))

    # 3. _normalize_size
    def _case_size_invalid():
        assert _normalize_size("512x512") == "1024x1024"

    def _case_size_vertical():
        assert _normalize_size("1024x1536") == "1024x1536"

    def _case_size_none():
        assert _normalize_size(None) == "1024x1024"

    cases.append(("_normalize_size('512x512' -> '1024x1024')", _case_size_invalid))
    cases.append(("_normalize_size('1024x1536' -> '1024x1536')", _case_size_vertical))
    cases.append(("_normalize_size(None -> '1024x1024')", _case_size_none))

    passed = 0
    failed = 0
    print("=" * 64)
    print("[A] 오프라인 단위 테스트 (6-G)")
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


def _extract_store_phone() -> str:
    """현재 모드 매장 정보에서 전화번호(예: 031-5175-8989)를 추출한다."""
    from agents.store_profile import get_store_info

    info = get_store_info()
    m = re.search(r"\d{2,3}-\d{3,4}-\d{4}", info)
    return m.group(0) if m else ""


def run_live_tests() -> bool:
    """Part B: 주말 준비 1회 -> blog_full_agent 2회 + 세로 image_agent 1회 검증."""
    from PIL import Image

    from agents.supervisor import run_office

    print("\n" + "=" * 64)
    print("[B] 실제 실행 검증 (--live)")
    print("=" * 64)

    state = run_office("이번 주말 장사 준비해줘")
    cdata = ((state.get("results") or {}).get("content") or {}).get("data") or {}
    blog_title = cdata.get("blog_title") or ""
    blog_intro = cdata.get("blog_intro") or ""
    featured_menus = cdata.get("featured_menus") or []
    instagram = cdata.get("instagram") or ""
    image_prompt = cdata.get("image_prompt") or ""
    expected_phone = _extract_store_phone()

    print(f"- 기본 흐름 모드: {state.get('mode')} | 소요: {state.get('elapsed')}초")
    print(f"- 블로그 제목: {blog_title}")
    print(f"- 강조 메뉴: {featured_menus}")
    print(f"- 매장 전화번호 확인 기준: {expected_phone}")

    all_ok = True

    # 1. blog_full_agent 2회 호출
    for idx in range(1, 3):
        t0 = time.time()
        res = blog_full_agent(
            {
                "blog_title": blog_title,
                "blog_intro": blog_intro,
                "featured_menus": featured_menus,
                "instagram": instagram,
            }
        )
        elapsed = round(time.time() - t0, 2)
        bdata = res.data or {}
        paras = bdata.get("paragraphs") or []
        tags = bdata.get("tags") or []
        warnings = bdata.get("warnings") or []
        joined = "\n".join(paras)

        _, rem_temp = _fix_temp_text(joined)
        resv_hits = _RESV_MUST.findall(joined)
        broken_neg = "예약 가능 아니" in joined
        season_warns = [w for w in warnings if "계절" in str(w)]
        has_phone = (expected_phone in paras[-1]) if (expected_phone and paras) else True
        para_ok = len(paras) >= 4
        para_note = "권장(5~6)" if 5 <= len(paras) <= 6 else f"경고({len(paras)}문단)"

        ok = (
            res.success
            and para_ok
            and len(rem_temp) == 0
            and len(resv_hits) == 0
            and not broken_neg
            and len(season_warns) == 0
            and has_phone
        )
        if not ok:
            all_ok = False

        print(f"\n--- [블로그 본문 {idx}회] {'PASS' if ok else 'FAIL'} ({elapsed}초) ---")
        print(
            f"  문단 수: {len(paras)}개 ({para_note}) | 온도 모순: {len(rem_temp)}건 | "
            f"예약 필수: {len(resv_hits)}건 | 부정문 깨짐: {broken_neg} | "
            f"계절 경고: {len(season_warns)}건 | 마지막 문단 전화번호 포함: {has_phone}"
        )
        print(f"  warnings({len(warnings)}건): {warnings}")
        print(f"  tags: {tags}")
        print("  [본문 전문]")
        for p_i, p in enumerate(paras, 1):
            print(f"    ({p_i}) {p}")

    # 2. 세로 포스터 (1024x1536) 1회 호출
    t0 = time.time()
    img_res = image_agent({"image_prompt": image_prompt, "size": "1024x1536"})
    img_elapsed = round(time.time() - t0, 2)
    img_url = (img_res.data or {}).get("url") or ""
    img_path = Path(img_url)
    exists = img_path.is_file()
    actual_size = None
    if exists:
        with Image.open(img_path) as im:
            actual_size = im.size
    img_ok = img_res.success and exists and actual_size == (1024, 1536)
    if not img_ok:
        all_ok = False

    print(f"\n--- [세로 포스터] {'PASS' if img_ok else 'FAIL'} ({img_elapsed}초) ---")
    print(f"  파일 경로: {img_url} | 존재: {exists} | 실제 크기: {actual_size}")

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
