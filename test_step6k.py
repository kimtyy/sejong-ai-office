"""
6-K 매장 설정 분리 + 데모 갈비집 + 설정 매장 전환 검증 스크립트.
기본 실행 시 API 호출 없이 오프라인 단위·회귀 테스트(A)를 수행하며,
--live 인자를 주면 설맥(store) 3회 기준값 비교 + 갈비집(demo) 주말 준비·손님 응대 검증(B)을 수행한다.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

from agents.content import _fix_temp_text
from agents.datasource import get_daily, get_liquor_orders, set_mode_override
from agents.store_config import (
    REQUIRED_KEYS,
    get_config,
    next_order_info,
    open_weekdays,
)
from agents.store_profile import get_order_catalog, get_store_info, get_store_name


def run_unit_tests() -> bool:
    """Part A: API 호출 없는 오프라인 단위 테스트(1~6)를 실행한다."""
    cases = []

    # 1. 두 모드 get_config 필수 키 및 open_weekdays()
    def _case_configs():
        for mode, exp_days in (("store", 7), ("demo", 6)):
            set_mode_override(mode)
            cfg = get_config(mode)
            for k in REQUIRED_KEYS:
                assert k in cfg, f"{mode} config missing {k}"
            ow = open_weekdays(mode)
            assert len(ow) == exp_days, f"{mode} open_weekdays={ow}"
            if mode == "demo":
                assert 0 not in ow, "갈비집은 월요일(0) 휴무여야 함"

    cases.append(("두 모드 get_config 필수 키 & open_weekdays(7일/6일)", _case_configs))

    # 2. next_order_info 4개 케이스
    def _case_next_order():
        # 2026-12-08 = 화요일(1), 12-09 = 수요일(2), 12-10 = 목요일(3), 12-12 = 토요일(5)
        assert next_order_info(date(2026, 12, 8), mode="store")["label"] == "발주 수(밤) D-1"
        assert next_order_info(date(2026, 12, 9), mode="store")["label"] == "오늘 밤 발주"
        assert next_order_info(date(2026, 12, 10), mode="store")["label"] == "발주 수(밤) D-6"
        assert next_order_info(date(2026, 12, 12), mode="demo")["label"] == "발주 일(저녁) D-1"

    cases.append(("next_order_info 4개 요일 케이스", _case_next_order))

    # 3. 데모 모드 갈비집 정보·카탈로그·상호
    def _case_demo_profile():
        set_mode_override("demo")
        info = get_store_info()
        cat = get_order_catalog()
        name = get_store_name()
        assert "숯불갈비" in info, "demo info에 숯불갈비 없음"
        assert len(cat) == 10, f"expected 10 catalog items, got {len(cat)}"
        assert name == "한마당 숯불갈비 (데모 매장)", f"actual name={name!r}"

    cases.append(("데모 모드 갈비집 info/catalog(10개)/store_name", _case_demo_profile))

    # 4. 데모 모드 get_daily 월요일 휴무 & get_liquor_orders 화요일(1)
    def _case_demo_data():
        set_mode_override("demo")
        daily = get_daily()
        assert not daily.empty
        assert (daily["date"].dt.weekday == 0).sum() == 0, "데모 일별 매출에 월요일이 포함됨"
        orders = get_liquor_orders()
        assert not orders.empty
        assert set(orders["date"].dt.weekday.unique()) == {1, 3}, (
            f"발주 날짜 요일이 화·목(1, 3)이 아님: {orders['date'].dt.weekday.unique()}"
        )

    cases.append(("데모 get_daily 월요일 휴무 & get_liquor_orders 화·목(1,3)", _case_demo_data))

    # 5. 코드 전체에 '풍원'이 store_config.json·test 파일 외에 없는지 검사
    def _case_no_pungwon():
        root = Path(".")
        hits = []
        for p in root.rglob("*.py"):
            s = str(p).replace("\\", "/")
            if any(part in s for part in (".venv/", "reference/")) or p.name.startswith("test_step"):
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if "풍원" in txt:
                hits.append(s)
        assert not hits, f"'풍원'이 남아 있는 코드 파일: {hits}"

    cases.append(("코드 전체 '풍원' 하드코딩 0건 검사", _case_no_pungwon))

    # 6. 6-F / 6-G / 6-H / 6-I 오프라인 회귀 (store 모드 지정)
    def _case_regressions():
        set_mode_override("store")
        import test_step6f
        import test_step6g
        import test_step6h
        import test_step6i

        assert test_step6f.run_unit_tests(), "6-F regression failed"
        assert test_step6g.run_unit_tests(), "6-G regression failed"
        assert test_step6h.run_unit_tests(), "6-H regression failed"
        assert test_step6i.run_unit_tests(), "6-I regression failed"

    cases.append(("6-F/6-G/6-H/6-I 오프라인 회귀 전체 PASS", _case_regressions))

    passed = 0
    failed = 0
    print("=" * 64)
    print("[A] 오프라인 단위 테스트 (6-K)")
    print("=" * 64)
    try:
        for name, fn in cases:
            try:
                fn()
                passed += 1
                print(f"  PASS: {name}")
            except AssertionError as e:
                failed += 1
                print(f"  FAIL: {name} -> {e}")
    finally:
        set_mode_override(None)

    print(f"\n6-K 오프라인 테스트 결과: PASS {passed} / FAIL {failed} (총 {len(cases)}건)")
    return failed == 0


def run_live_tests() -> bool:
    """Part B: 설맥(store) 3회 기준값 비교 + 갈비집(demo) 주말 준비·손님 응대 검증."""
    from agents.registry import run_agent
    from agents.supervisor import run_office

    print("\n" + "=" * 64)
    print("[B] 실제 실행 검증 (--live)")
    print("=" * 64)

    all_ok = True

    # 작업 0 기준값 로드
    before_path = Path("outputs/before_6k.txt")
    before = json.loads(before_path.read_text(encoding="utf-8")) if before_path.exists() else {}

    # 1. store 모드 (설맥) 3회 실행 및 기준값 비교
    print("\n--- [1. store 모드(설맥) 발주 준비 3회] ---")
    set_mode_override("store")
    for idx in range(1, 4):
        st = run_office("내일 풍원식품 발주 준비해줘")
        res = st.get("results") or {}
        sdata = (res.get("sales") or {}).get("data") or {}
        stats = sdata.get("stats") or {}
        odata = (res.get("order") or {}).get("data") or {}
        items = (odata.get("plan") or {}).get("items") or []
        tc = odata.get("total_cost")
        by_wd = stats.get("요일별_평균매출") or {}
        has_mon = "월" in by_wd
        item_str = ", ".join(f"{it['item']}×{it['qty']}" for it in items)
        match_before = (tc == before.get("order_total_cost")) if before else True
        print(
            f"  [{idx}회] 총액: {tc:,}원 (기준값 일치={match_before}) | "
            f"'월' 포함={has_mon} | 품목: {item_str}"
        )
        if not has_mon:
            all_ok = False
        if idx == 1:
            print(f"       요일별 평균: {by_wd}")
            print(f"       이동평균: {stats.get('이동평균')}")

    # 2. demo 모드 (한마당 숯불갈비) 주말 준비 1회
    print("\n--- [2. demo 모드(갈비집) 주말 준비 1회] ---")
    set_mode_override("demo")
    st_demo = run_office("이번 주말 장사 준비해줘")
    dres = st_demo.get("results") or {}
    d_order = (dres.get("order") or {}).get("data") or {}
    d_items = (d_order.get("plan") or {}).get("items") or []
    d_content = (dres.get("content") or {}).get("data") or {}
    d_image = (dres.get("image") or {}).get("data") or {}

    cat_names = {c["item"] for c in get_order_catalog()}
    item_names = [it["item"] for it in d_items]
    all_in_cat = all(n in cat_names for n in item_names)
    no_hanwoo = "한우 등심" not in item_names

    promo_joined = "\n".join(
        [
            str(d_content.get("instagram") or ""),
            str(d_content.get("blog_title") or ""),
            str(d_content.get("blog_intro") or ""),
            "\n".join(str(x) for x in (d_content.get("shorts_script") or [])),
        ]
    )
    has_galbi_menu = any(w in promo_joined for w in ("돼지갈비", "소갈비살", "생삼겹살", "물냉면", "비빔냉면"))
    no_seolmaek = not any(w in promo_joined for w in ("설맥", "수제맥주", "호프집", "현리"))
    _, rem_temp = _fix_temp_text(promo_joined)

    img_prompt = str(d_image.get("prompt") or "").lower()
    has_galbi_prompt = ("galbi" in img_prompt) or ("charcoal" in img_prompt)

    demo_ok = all_in_cat and no_hanwoo and has_galbi_menu and no_seolmaek and (len(rem_temp) == 0) and has_galbi_prompt
    if not demo_ok:
        all_ok = False

    print(f"  판정: {'PASS' if demo_ok else 'FAIL'} (mode={st_demo.get('mode')}, elapsed={st_demo.get('elapsed')}초)")
    print(
        f"  카탈로그내={all_in_cat} | 한우등심제외={no_hanwoo} | 갈비메뉴포함={has_galbi_menu} | "
        f"설맥·맥주집0건={no_seolmaek} | 온도모순0건={len(rem_temp)==0} | 포스터galbi/charcoal={has_galbi_prompt}"
    )
    print(f"  [요약] {(st_demo.get('briefing_parts') or {}).get('summary', '')}")
    d_items_str = [f"{it['item']}×{it['qty']}" for it in d_items]
    print(f"  [발주] 총액 {d_order.get('total_cost', 0):,}원 | {d_items_str}")
    print(f"  [인스타] {d_content.get('instagram', '')}")
    print(f"  [포스터 경로] {d_image.get('url')}")

    # 3. demo 모드 손님 응대 2회
    print("\n--- [3. demo 모드(갈비집) 손님 응대 2회] ---")
    for q in ("물냉면 있어요?", "월요일에도 해요?"):
        r = run_agent("customer", {"task": q, "question": q})
        ans = (r.data or {}).get("answer", "")
        print(f"  Q: {q}")
        print(f"  A: {ans}")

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
