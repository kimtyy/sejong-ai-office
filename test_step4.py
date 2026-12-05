"""
4단계 Supervisor + LangGraph 워크플로우 통합 검증 스크립트.
5개 시나리오(발주 준비, 주말 장사 준비, 손님 응대, 이미지 실패-극복 폴백, Supervisor 계획 폴백)를
순서대로 실행하고 계획·에이전트 핵심 결과·브리핑·소요 시간을 출력한다.
"""

from __future__ import annotations

import os
import time

import pandas as pd

from agents import image as image_mod
from agents import supervisor as supervisor_mod
from agents.core import LOG, now_kst, today_kst
from agents.customer import _extract_menu_section
from agents.datasource import current_mode
from agents.store_profile import get_store_info
from agents.supervisor import run_office


def print_ipa_diagnosis() -> None:
    """시나리오 3 실행 전 메뉴 섹션 추출 결과를 진단 출력한다."""
    print("\n" + "-" * 68)
    print(f"[진단] _extract_menu_section(get_store_info()) | 모드: {current_mode()}")
    print("-" * 68)
    try:
        menu_text = _extract_menu_section(get_store_info())
        lines = menu_text.splitlines()
        print(f"- 추출 줄 수: {len(lines)}")
        print(f"- '상상페일' 포함 여부: {'상상페일' in menu_text}")
        print("- 앞 10줄:")
        for ln in lines[:10]:
            print(f"    {ln}")
    except FileNotFoundError as e:
        print(f"- 파일 없음: {e}")


def print_result(title: str, state: dict, show_log: bool = False, show_customer_ctx: bool = False) -> None:
    """워크플로우 실행 결과의 핵심 항목과 에이전트별 상세 결과를 출력한다."""
    plan = state.get("plan") or {}
    tasks = plan.get("tasks") or []
    agents = [t["agent"] for t in tasks]
    results = state.get("results") or {}

    print("\n" + "=" * 68)
    print(f"[{title}]")
    print("=" * 68)
    print(f"- 요청: {state.get('query')}")
    print(f"- 데이터 모드: {state.get('mode')}")
    print(f"- 계획 에이전트 목록: {agents}")
    print(f"- 판단 근거(reasoning): {plan.get('reasoning')}")

    print("\n[에이전트별 실행 결과]")
    for agent_name, res in results.items():
        print(
            f"  - {agent_name}: success={res.get('success')} | "
            f"used_fallback={res.get('used_fallback')} | message={res.get('message')}"
        )

    # 에이전트별 핵심 상세 출력
    if "order" in results and results["order"].get("data"):
        odata = results["order"]["data"]
        items = (odata.get("plan") or {}).get("items") or []
        print("\n[order 핵심 결과]")
        if items:
            print(pd.DataFrame(items).to_string(index=False))
        tc = odata.get("total_cost")
        avg = odata.get("recent_weekly_avg")
        print(f"  - total_cost: {tc:,}원" if tc is not None else "  - total_cost: None")
        print(f"  - recent_weekly_avg: {avg:,}원" if avg is not None else "  - recent_weekly_avg: None")
        print(f"  - cost_warning: {odata.get('cost_warning')}")
        print(f"  - missing_frequent_items: {odata.get('missing_frequent_items', [])}")
        print(f"  - adjusted_items: {odata.get('adjusted_items', [])}")

    if "content" in results and results["content"].get("data"):
        cdata = results["content"]["data"]
        print("\n[content 핵심 결과]")
        print(f"  - 인스타 글:\n{cdata.get('instagram', '')}")
        print(f"  - warnings: {cdata.get('warnings', [])}")

    if "image" in results and results["image"].get("data"):
        idata = results["image"]["data"]
        print("\n[image 핵심 결과]")
        print(f"  - 파일 경로 / URL: {idata.get('url')}")

    if "customer" in results and results["customer"].get("data"):
        cust_data = results["customer"]["data"]
        print("\n[customer 핵심 결과]")
        print(f"  - 답변:\n{cust_data.get('answer', '')}")
        if show_customer_ctx:
            print("\n[customer 최종 컨텍스트 전문]")
            print(cust_data.get("sources", ""))

    print("\n[오늘의 브리핑]")
    print(state.get("briefing", ""))

    print(f"\n- 걸린 시간: {state.get('elapsed')}초")

    if show_log:
        print("\n[실행 LOG 전체]")
        for line in LOG:
            print(f"  {line}")


def main() -> None:
    """5개 시나리오를 순서대로 실행한다."""
    # 시나리오 1: 발주 준비 (기대: sales, order)
    state1 = run_office("내일 풍원식품 발주 준비해줘")
    print_result("시나리오 1: 발주 준비 (기대: sales, order)", state1)

    # 시나리오 2: 주말 장사 준비 (기대: sales, order, content, image)
    state2 = run_office("이번 주말 장사 준비 좀 해줘")
    print_result("시나리오 2: 주말 장사 준비 (기대: sales, order, content, image)", state2)

    # 시나리오 3: 손님 응대 (앞에 작업 1 진단 출력 + customer 컨텍스트 전문 출력)
    print_ipa_diagnosis()
    state3 = run_office("손님이 IPA 있냐고 물어보는데 뭐라고 답해?")
    print_result("시나리오 3: 손님 응대 (기대: customer)", state3, show_customer_ctx=True)

    # 시나리오 4: 이미지 실패-극복 시연 (LOG 전체 출력)
    orig_image_model = image_mod.IMAGE_MODEL
    try:
        image_mod.IMAGE_MODEL = "gpt-image-999"
        state4 = run_office("이번 주 홍보 포스터 만들어줘")
        print_result("시나리오 4: 이미지 실패-극복 시연 (폴백 + 확인 필요)", state4, show_log=True)
    finally:
        image_mod.IMAGE_MODEL = orig_image_model

    # 시나리오 5: Supervisor 계획 폴백 시연
    orig_plan_llm = supervisor_mod.supervisor_plan_llm

    def _broken_plan_llm(query: str):
        raise RuntimeError("시연용 Supervisor LLM 장애")

    try:
        supervisor_mod.supervisor_plan_llm = _broken_plan_llm
        state5 = run_office("매출 어때?")
        print_result("시나리오 5: Supervisor 폴백 시연 (규칙 기반 sales)", state5)
    finally:
        supervisor_mod.supervisor_plan_llm = orig_plan_llm

    # 6-D 검증 1: 시나리오 1을 3회 반복 실행해 총액·품목 일관성 확인
    print("\n" + "=" * 68)
    print("[6-D 검증 1: 시나리오 1 3회 반복 실행 (발주 총액·품목 일관성)]")
    print("=" * 68)
    for run_idx in range(1, 4):
        st_rep = run_office("내일 풍원식품 발주 준비해줘")
        odata = ((st_rep.get("results") or {}).get("order") or {}).get("data") or {}
        items = (odata.get("plan") or {}).get("items") or []
        item_str = ", ".join(f"{it['item']}×{it['qty']}" for it in items)
        tc = odata.get("total_cost")
        tc_str = f"{tc:,}원" if tc is not None else "None"
        print(f"  [{run_idx}회] 총액: {tc_str} | 품목: {item_str}")
        if odata.get("adjusted_items"):
            print(f"        제외·조정: {odata['adjusted_items']}")

    # 6-D 검증 2: TZ=UTC 환경에서도 today_kst()가 한국 날짜를 반환하는지 확인
    print("\n" + "=" * 68)
    print("[6-D 검증 2: TZ=UTC 상태에서 today_kst() 확인]")
    print("=" * 68)
    orig_tz = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "UTC"
        if hasattr(time, "tzset"):
            time.tzset()
        print(f"  TZ={os.environ.get('TZ')} | today_kst()={today_kst()} | now_kst()={now_kst().strftime('%Y-%m-%d %H:%M:%S %Z')}")
    finally:
        if orig_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = orig_tz
        if hasattr(time, "tzset"):
            time.tzset()


if __name__ == "__main__":
    main()
