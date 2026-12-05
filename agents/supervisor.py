"""
비서실장(Supervisor) 및 LangGraph 워크플로우 모듈.
사장님 요청을 분석해 필요한 전문 에이전트 작업 계획을 세우고(LLM + 규칙 폴백 + 가드레일),
LangGraph StateGraph로 순차 실행한 뒤 '오늘의 브리핑'을 작성해 반환한다.
"""

from __future__ import annotations

import json
import time
from datetime import date, timedelta
from typing import Dict, List, TypedDict

from pydantic import BaseModel, Field

from .core import LOG, STORE_NAME, ask_llm, log
from .datasource import current_mode, get_events
from .registry import REGISTRY, run_agent

# 의존성 기반 실행 순서 (앞 단계 결과를 다음 단계가 컨텍스트로 활용)
DEPENDENCY_ORDER = {
    "sales": 0,
    "order": 1,
    "content": 2,
    "image": 3,
    "customer": 4,
}


# ------------------------------------------------------------------
# 1. 작업 계획 스키마 (Pydantic)
# ------------------------------------------------------------------
class Task(BaseModel):
    """개별 전문 에이전트 작업 지시"""

    agent: str = Field(description="sales, order, content, image, customer 중 하나")
    task: str = Field(description="에이전트에게 내릴 구체적인 작업 지시")


class TaskPlan(BaseModel):
    """Supervisor가 수립하는 전체 작업 계획"""

    reasoning: str = Field(description="이렇게 작업을 나눈 판단 근거 (한국어)")
    tasks: List[Task] = Field(description="실행 순서대로 나열된 작업 목록")


# ------------------------------------------------------------------
# 2. 계획 수립 (LLM + 규칙 기반 폴백 + 코드 가드레일)
# ------------------------------------------------------------------
def supervisor_plan_llm(query: str) -> TaskPlan:
    """LLM을 사용해 사장님 요청에 필요한 에이전트 작업 계획을 세운다."""
    from langchain_core.output_parsers import PydanticOutputParser

    parser = PydanticOutputParser(pydantic_object=TaskPlan)
    agents_desc = "\n".join(f"- {k}: {v['desc']}" for k, v in REGISTRY.items())
    prompt = f"""당신은 '{STORE_NAME}' 사장님의 AI 비서실장(Supervisor)입니다.
사장님 요청을 분석해 꼭 필요한 에이전트에게만 작업을 맡기세요.

[사용 가능한 에이전트]
{agents_desc}

[규칙]
- 필요한 에이전트만 고르세요 (불필요한 호출은 비용 낭비)
- 의존 순서: sales → order → content → image (content 결과의 image_prompt로 image를 만듦)
- 발주 준비 요청이면 매출 추이를 먼저 파악할 수 있게 sales와 order를 함께 배치하세요
- 장사 준비 요청처럼 전반적인 준비를 원하면 sales, order, content, image를 순서대로 배치하세요
- 손님 문의에 답하는 요청이면 customer만 쓰세요
- reasoning과 task는 반드시 한국어로 작성하세요

[사장님 요청] {query}
{parser.get_format_instructions()}"""
    return parser.parse(ask_llm(prompt))


def supervisor_plan_rule(query: str) -> TaskPlan:
    """LLM 계획 수립 실패 시 키워드 규칙으로 작업 계획을 세우는 폴백 함수."""
    rules = [
        ("sales", ["매출", "분석", "추이", "장사", "준비", "브리핑"]),
        ("order", ["발주", "주문", "풍원", "재고", "준비"]),
        ("content", ["홍보", "인스타", "블로그", "쇼츠", "이벤트", "준비"]),
        ("image", ["포스터", "이미지", "사진", "홍보물"]),
        ("customer", ["손님", "문의", "물어", "답변", "예약"]),
    ]
    tasks = [Task(agent=a, task=query) for a, kws in rules if any(k in query for k in kws)]
    if not tasks:
        tasks = [Task(agent="sales", task=query)]
    return TaskPlan(reasoning="(규칙 기반 폴백) 요청 키워드로 에이전트를 선택", tasks=tasks)


def apply_plan_guardrails(plan: TaskPlan) -> TaskPlan:
    """코드 가드레일: 미등록 에이전트 제거, 중복 제거, 최대 5개 제한, 의존 순서 재정렬."""
    seen = set()
    cleaned: List[Task] = []
    for t in plan.tasks:
        if t.agent not in REGISTRY:
            log(f"⚠️ Supervisor 가드레일: 미등록 에이전트 제거 ({t.agent})")
            continue
        if t.agent in seen:
            continue
        seen.add(t.agent)
        cleaned.append(t)
        if len(cleaned) >= 5:
            break

    # sales → order → content → image 의존 순서대로 재정렬
    cleaned.sort(key=lambda t: DEPENDENCY_ORDER.get(t.agent, 99))
    return TaskPlan(reasoning=plan.reasoning, tasks=cleaned)


# ------------------------------------------------------------------
# 3. 다가오는 매장 이벤트 필터 (오늘 ~ 14일 이내, 매년 반복 반영)
# ------------------------------------------------------------------
def _replace_year_safe(d: date, year: int) -> date:
    """윤년(2월 29일)을 안전하게 처리하며 연도를 교체한다."""
    try:
        return d.replace(year=year)
    except ValueError:
        return d.replace(year=year, day=28)


def _get_upcoming_events(days: int = 14) -> List[dict]:
    """오늘부터 days일 이내에 시작하는 매장 이벤트를 반환한다 (recurring_yearly 반영)."""
    df = get_events()
    if df.empty:
        return []

    today = date.today()
    horizon = today + timedelta(days=days)
    upcoming: List[dict] = []

    for _, row in df.iterrows():
        sd = row["start_date"].date() if hasattr(row["start_date"], "date") else date.fromisoformat(str(row["start_date"])[:10])
        ed = row["end_date"].date() if hasattr(row["end_date"], "date") else date.fromisoformat(str(row["end_date"])[:10])
        duration = max((ed - sd).days, 0)
        recurring = bool(row.get("recurring_yearly", False))

        candidates = [sd]
        if recurring:
            # 올해 날짜로 변환 (연말에 내년 초 이벤트가 걸리는 경우도 함께 확인)
            candidates = [
                _replace_year_safe(sd, today.year),
                _replace_year_safe(sd, today.year + 1),
            ]

        for cand_start in candidates:
            if today <= cand_start <= horizon:
                cand_end = cand_start + timedelta(days=duration)
                upcoming.append(
                    {
                        "start_date": str(cand_start),
                        "end_date": str(cand_end),
                        "title": str(row["title"]),
                        "type": str(row["type"]),
                        "impact": str(row["impact"]),
                        "recurring_yearly": recurring,
                    }
                )
                break

    upcoming.sort(key=lambda x: x["start_date"])
    return upcoming


# ------------------------------------------------------------------
# 4. LangGraph 워크플로우 (supervisor -> worker loop -> reporter -> END)
# ------------------------------------------------------------------
class OfficeState(TypedDict, total=False):
    """LangGraph 상태 스키마"""

    query: str
    plan: dict
    results: Dict[str, dict]
    step: int
    briefing: str
    mode: str
    started_at: float
    elapsed: float


def node_supervisor(state: OfficeState) -> OfficeState:
    """사장님 요청을 분석해 에이전트 실행 계획을 수립한다."""
    q = state["query"]
    log(f"🧑‍💼 Supervisor: 요청 분석 → '{q}'")
    try:
        plan = supervisor_plan_llm(q)
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ Supervisor: AI 계획 실패 → 규칙 기반 계획으로 대체 ({type(e).__name__})")
        plan = supervisor_plan_rule(q)

    plan = apply_plan_guardrails(plan)
    log(f"📋 계획: {[t.agent for t in plan.tasks]} | 근거: {plan.reasoning[:60]}")
    return {"plan": plan.model_dump(), "results": {}, "step": 0}


def _build_worker_context(results: Dict[str, dict]) -> dict:
    """앞선 에이전트 결과를 다음 에이전트에게 넘길 요약 딕셔너리로 정리한다."""
    ctx = {}
    for agent_name, res in results.items():
        data = res.get("data")
        if not isinstance(data, dict):
            continue
        if agent_name == "sales" and data.get("insight"):
            ctx["sales"] = data["insight"]
        elif agent_name == "order":
            summary = (data.get("plan") or {}).get("summary", "")
            total_cost = data.get("total_cost")
            ctx["order"] = {
                "summary": summary,
                "total_cost": total_cost,
            }
        elif agent_name == "content":
            ctx["content"] = data.get("blog_title") or data.get("instagram", "")[:120]
    return ctx


def node_worker(state: OfficeState) -> OfficeState:
    """계획의 현재 step에 해당하는 전문 에이전트 1개를 실행한다."""
    tasks = state["plan"]["tasks"]
    i = state["step"]
    t = tasks[i]
    results = dict(state["results"])

    req: dict = {
        "task": t["task"],
        "context": _build_worker_context(results),
    }
    if t["agent"] == "customer":
        req["question"] = state["query"]
    if t["agent"] == "image" and "content" in results:
        req["image_prompt"] = (results["content"].get("data") or {}).get("image_prompt")

    res = run_agent(t["agent"], req)
    results[t["agent"]] = res.model_dump()
    return {"results": results, "step": i + 1}


def route_next(state: OfficeState) -> str:
    """남은 작업이 있으면 worker로, 모두 끝났으면 reporter로 분기한다."""
    return "worker" if state["step"] < len(state["plan"]["tasks"]) else "reporter"


def node_reporter(state: OfficeState) -> OfficeState:
    """각 에이전트 결과와 다가오는 매장 사정을 모아 '오늘의 브리핑'을 작성한다."""
    results = state["results"]
    mode = current_mode()
    upcoming_events = _get_upcoming_events(days=14)

    summary = {
        k: {
            "성공": v["success"],
            "폴백": v["used_fallback"],
            "메시지": v["message"],
            "핵심": (json.dumps(v["data"], ensure_ascii=False)[:700] if v.get("data") else None),
        }
        for k, v in results.items()
    }

    demo_notice = "⚠️ 데모 데이터 기준" if mode != "store" else ""
    try:
        prompt = f"""당신은 '{STORE_NAME}' 사장님의 AI 비서실장입니다.
각 에이전트 결과와 다가오는 매장 일정을 모아 사장님께 드릴 '오늘의 브리핑'을 한국어로 작성하세요.

[브리핑 형식 규칙]
- 본문 요약은 6줄 이내로 간결하게 정리하세요.
- 마지막에 꼭 해야 할 일 3가지를 체크리스트(☐)로 넣으세요.
- 폴백으로 처리되었거나 실패한 항목이 있으면 반드시 '확인 필요'라고 표시하세요.
- 다가오는 매장 일정(오늘~14일 이내)이 있으면 브리핑에 자연스럽게 반영하세요.
{"- 현재 매장 DB가 아닌 데모 데이터 기준이므로 브리핑 맨 첫 줄에 정확히 '⚠️ 데모 데이터 기준'을 적으세요." if demo_notice else ""}

[데이터 모드] {mode}
[사장님 요청] {state['query']}
[다가오는 매장 사정 (오늘~14일)] {json.dumps(upcoming_events, ensure_ascii=False)}
[에이전트 결과] {json.dumps(summary, ensure_ascii=False)}"""
        briefing = ask_llm(prompt).strip()
        if demo_notice and not briefing.startswith(demo_notice):
            briefing = f"{demo_notice}\n{briefing}"
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ Reporter: AI 요약 실패 → 단순 목록으로 대체 ({type(e).__name__})")
        lines = []
        if demo_notice:
            lines.append(demo_notice)
        for k, v in summary.items():
            mark = "✅" if v["성공"] else "❌"
            fb_note = " (확인 필요)" if v["폴백"] or not v["성공"] else ""
            lines.append(f"- {k}: {mark} {v['메시지']}{fb_note}")
        if upcoming_events:
            ev_text = ", ".join(f"{ev['start_date']} {ev['title']}" for ev in upcoming_events[:3])
            lines.append(f"- 다가오는 일정: {ev_text}")
        briefing = "\n".join(lines)

    log("📝 브리핑 작성 완료")
    elapsed = round(time.time() - state.get("started_at", time.time()), 2)
    return {"briefing": briefing, "mode": mode, "elapsed": elapsed}


_graph = None


def build_graph():
    """Supervisor -> Worker(반복) -> Reporter -> END LangGraph 워크플로우를 컴파일한다."""
    global _graph
    if _graph is None:
        from langgraph.graph import END, StateGraph

        g = StateGraph(OfficeState)
        g.add_node("supervisor", node_supervisor)
        g.add_node("worker", node_worker)
        g.add_node("reporter", node_reporter)
        g.set_entry_point("supervisor")
        g.add_conditional_edges("supervisor", route_next, {"worker": "worker", "reporter": "reporter"})
        g.add_conditional_edges("worker", route_next, {"worker": "worker", "reporter": "reporter"})
        g.add_edge("reporter", END)
        _graph = g.compile()
    return _graph


def run_office(query: str) -> OfficeState:
    """사장님 요청을 받아 전체 멀티에이전트 워크플로우를 실행하고 최종 상태를 반환한다."""
    LOG.clear()
    started_at = time.time()
    result = build_graph().invoke(
        {"query": query, "started_at": started_at},
        {"recursion_limit": 30},
    )
    result["elapsed"] = round(time.time() - started_at, 2)
    result["mode"] = result.get("mode") or current_mode()
    return result
