"""
6-H 메뉴 설명 사실화·물결표(~) 안전 표시·미확인 품목 경고·블로그 반복 정리 검증 스크립트.
기본 실행 시 API 호출 없이 오프라인 단위 테스트(A)를 수행하며,
--live 인자를 주면 블로그 본문 2회 + 손님 응대 2회 실제 실행 검증(B)을 수행한다.
"""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

from agents.content import (
    _RESV_MUST,
    _check_unlisted_items,
    _fix_temp_text,
    blog_full_agent,
)
from agents.customer import _extract_menu_section
from agents.store_profile import get_store_info


def _md_safe_local(text: str) -> str:
    """app.py의 _md_safe와 동일한 로직 (app.py 실행 부하 없이 단위 검증)."""
    return str(text).replace("~", "\\~")


def run_unit_tests() -> bool:
    """Part A: API 호출 없는 오프라인 단위 테스트를 실행한다."""
    cases = []

    # 1. _check_unlisted_items 경고 발생
    def _case_unlisted_hit():
        w = _check_unlisted_items(["오레오빙수는 따뜻한 차 한 잔과 함께"], "- 오레오빙수 8,000원")
        assert len(w) == 1, f"expected 1 warning, got {w}"
        assert "차 한 잔" in w[0], f"expected '차 한 잔' in {w[0]!r}"

    cases.append(("_check_unlisted_items(미등록 '차 한 잔' 감지)", _case_unlisted_hit))

    # 2. _check_unlisted_items 정상 통과
    def _case_unlisted_clean():
        w = _check_unlisted_items(["눈꽃맥주 한 잔"], "- 눈꽃맥주")
        assert w == [], f"expected empty list, got {w}"

    cases.append(("_check_unlisted_items(정상 메뉴 통과)", _case_unlisted_clean))

    # 3. _md_safe 물결표 이스케이프 (app.py 소스 정의 존재 확인 + 동일 함수 비교)
    def _case_md_safe():
        app_src = Path("app.py").read_text(encoding="utf-8")
        assert 'def _md_safe(text: str) -> str:' in app_src, "app.py에 _md_safe 함수가 없음"
        assert 'return str(text).replace("~", "\\\\~")' in app_src, "app.py _md_safe 구현 불일치"
        assert _md_safe_local("일~목 17:00~24:00") == "일\\~목 17:00\\~24:00"

    cases.append(("_md_safe('일~목 17:00~24:00' 이스케이프)", _case_md_safe))

    # 4. 실제 매장 정보(store 모드)에 4개 메뉴 설명 핵심어 포함 확인
    def _case_store_info_menu_desc():
        orig = os.environ.get("DATA_MODE")
        os.environ["DATA_MODE"] = "store"
        try:
            # 로컬 파일 기준 확인 + get_store_info() 기준 확인
            info = get_store_info()
            menu_sec = _extract_menu_section(info)
            for kw in ("눈꽃빙수 기계", "오레오 오즈", "후라이드 반", "황태포"):
                assert kw in info, f"get_store_info()에 {kw!r} 없음"
                assert kw in menu_sec, f"_extract_menu_section()에 {kw!r} 없음"
        finally:
            if orig is None:
                os.environ.pop("DATA_MODE", None)
            else:
                os.environ["DATA_MODE"] = orig

    cases.append(("store_info & _extract_menu_section 4개 설명 포함", _case_store_info_menu_desc))

    passed = 0
    failed = 0
    print("=" * 64)
    print("[A] 오프라인 단위 테스트 (6-H)")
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
    """Part B: 주말 준비 1회 -> blog_full_agent 2회 + 손님 응대 2회 검증."""
    from agents.registry import run_agent
    from agents.supervisor import run_office

    print("\n" + "=" * 64)
    print("[B] 실제 실행 검증 (--live)")
    print("=" * 64)

    store_info = get_store_info()
    state = run_office("이번 주말 장사 준비해줘")
    cdata = ((state.get("results") or {}).get("content") or {}).get("data") or {}
    blog_title = cdata.get("blog_title") or ""
    blog_intro = cdata.get("blog_intro") or ""
    featured_menus = cdata.get("featured_menus") or []
    instagram = cdata.get("instagram") or ""

    print(f"- 기본 흐름 모드: {state.get('mode')} | 소요: {state.get('elapsed')}초")
    print(f"- 블로그 제목: {blog_title} | 강조 메뉴: {featured_menus}")

    all_ok = True

    # 1. blog_full_agent 2회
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
        unlisted_hits = _check_unlisted_items(paras, store_info)

        earlier = "\n".join(paras[:-1]) if len(paras) > 1 else ""
        last_p = paras[-1] if paras else ""
        phone_only_last = ("031-5175-8989" not in earlier) and ("031-5175-8989" in last_p)
        addr_only_last = ("조종희망로" not in earlier) and ("조종희망로" in last_p)
        resv_word_cnt = joined.count("예약")
        has_tilde = "~" in joined

        ok = (
            res.success
            and len(paras) >= 4
            and len(rem_temp) == 0
            and len(resv_hits) == 0
            and not broken_neg
            and len(season_warns) == 0
            and len(unlisted_hits) == 0
            and phone_only_last
            and addr_only_last
            and resv_word_cnt <= 2
        )
        if not ok:
            all_ok = False

        print(f"\n--- [블로그 본문 {idx}회] {'PASS' if ok else 'FAIL'} ({elapsed}초) ---")
        print(
            f"  문단: {len(paras)}개 | 온도모순: {len(rem_temp)} | 예약필수: {len(resv_hits)} | "
            f"미확인품목: {len(unlisted_hits)} | '예약'횟수: {resv_word_cnt} | "
            f"전화·주소 마지막만: {phone_only_last}/{addr_only_last} | 원문 '~' 포함: {has_tilde}"
        )
        print(f"  마지막 문단 repr: {repr(last_p)}")
        print(f"  warnings({len(warnings)}건): {warnings}")
        print(f"  tags: {tags}")
        print("  [본문 전문]")
        for p_i, p in enumerate(paras, 1):
            print(f"    ({p_i}) {p}")

    # 2. 손님 응대 2회
    print("\n--- [손님 응대 검증 2회] ---")
    for q in ("눈꽃맥주가 뭐예요?", "먹태는 어떻게 나와요?"):
        r = run_agent("customer", {"task": q, "question": q})
        ans = (r.data or {}).get("answer", "")
        print(f"  Q: {q}")
        print(f"  A (success={r.success}, fallback={r.used_fallback}): {ans}")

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
