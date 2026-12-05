"""
4단계 Supervisor + LangGraph 워크플로우 통합 검증 스크립트.
5개 시나리오(발주 준비, 주말 장사 준비, 손님 응대, 이미지 실패-극복 폴백, Supervisor 계획 폴백)를
순서대로 실행하고 계획·에이전트 결과·브리핑·소요 시간을 출력한다.
"""

from __future__ import annotations

from agents import image as image_mod
from agents import supervisor as supervisor_mod
from agents.core import LOG
from agents.supervisor import run_office


def print_result(title: str, state: dict, show_log: bool = False) -> None:
    """워크플로우 실행 결과의 핵심 항목을 보기 좋게 출력한다."""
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

    # 시나리오 3: 손님 응대 (기대: customer, 상상페일 에일 안내)
    state3 = run_office("손님이 IPA 있냐고 물어보는데 뭐라고 답해?")
    print_result("시나리오 3: 손님 응대 (기대: customer)", state3)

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


if __name__ == "__main__":
    main()
