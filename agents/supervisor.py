"""
비서실장(Supervisor) 및 LangGraph 워크플로우 모듈.
사장님 요청을 분석해 필요한 전문 에이전트 작업 계획을 세우고(LLM + 규칙 폴백 + 가드레일),
LangGraph StateGraph로 순차 실행한 뒤 '오늘의 브리핑'을 작성해 반환한다.
"""

from __future__ import annotations

import json
import time
from datetime import date, timedelta
from typing import Dict, List, Optional, TypedDict

import pandas as pd
from pydantic import BaseModel, Field

from .core import LOG, STORE_NAME, ask_llm, log
from .datasource import current_mode, get_daily, get_events, get_purchases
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
    facts: dict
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


def _build_facts(results: Dict[str, dict], upcoming_events: List[dict]) -> dict:
    """LLM이 원본 JSON을 임의로 잘라 읽거나 과장하지 않도록 코드로 구조화된 사실 목록을 만든다."""
    facts: dict = {"events": upcoming_events}

    # 1) sales 사실 정리 (자연스러운 한국어 키 사용)
    if "sales" in results:
        res = results["sales"]
        stats = (res.get("data") or {}).get("stats") or {}
        by_wd = stats.get("요일별_평균매출") or {}
        max_wd = max(by_wd.items(), key=lambda x: x[1]) if by_wd else None
        min_wd = min(by_wd.items(), key=lambda x: x[1]) if by_wd else None
        gap_pct = (
            round((max_wd[1] - min_wd[1]) / max(min_wd[1], 1) * 100, 1)
            if max_wd and min_wd
            else None
        )
        wd_summary = (
            f"요일별 평균 최고 {max_wd[0]}요일 {max_wd[1]/10000:.1f}만원, "
            f"최저 {min_wd[0]}요일 {min_wd[1]/10000:.1f}만원 (차이 {gap_pct}%)"
            if max_wd and min_wd
            else None
        )
        recent_sales = stats.get("최근1주_매출")
        chg = stats.get("전주대비_증감률(%)")
        cost_r = stats.get("최근30일_원가율(%)")
        facts["sales"] = {
            "성공": res.get("success"),
            "폴백": res.get("used_fallback"),
            "최근 1주 매출": f"{recent_sales/10000:.1f}만원" if recent_sales is not None else None,
            "전주 대비 증감률": f"{chg:+.1f}%" if chg is not None else None,
            "이동평균선 신호": stats.get("이평선_신호"),
            "최근 30일 원가율": f"{cost_r}%" if cost_r is not None else None,
            "요일별 매출 현황": wd_summary,
            "요일 격차 20% 이상 여부": bool(gap_pct is not None and gap_pct >= 20),
        }

    # 2) order 사실 정리
    if "order" in results:
        res = results["order"]
        data = res.get("data") or {}
        items = (data.get("plan") or {}).get("items") or []
        item_lines = [f"{it['item']} {it['qty']} {it['unit']}" for it in items]
        weather_list = data.get("weather") or []
        weather_summary = [
            f"{w.get('날짜')}: 최고 {w.get('최고')}°C / 최저 {w.get('최저')}°C / 강수확률 {w.get('강수확률')}%"
            for w in weather_list
        ]
        facts["order"] = {
            "성공": res.get("success"),
            "폴백": res.get("used_fallback"),
            "품목목록": item_lines,
            "total_cost": data.get("total_cost"),
            "recent_weekly_avg": data.get("recent_weekly_avg"),
            "avg_basis": data.get("avg_basis"),
            "last_order": data.get("last_order"),
            "cost_warning": data.get("cost_warning"),
            "price_excluded_items": data.get("price_excluded_items", []),
            "missing_frequent_items": data.get("missing_frequent_items", []),
            "날씨요약": weather_summary,
        }

    # 3) content 사실 정리
    if "content" in results:
        res = results["content"]
        data = res.get("data") or {}
        insta_lines = [ln.strip() for ln in (data.get("instagram") or "").splitlines() if ln.strip()]
        facts["content"] = {
            "성공": res.get("success"),
            "폴백": res.get("used_fallback"),
            "인스타_첫문장": insta_lines[0] if insta_lines else "",
            "warnings": data.get("warnings", []),
        }

    # 4) image 사실 정리
    if "image" in results:
        res = results["image"]
        data = res.get("data") or {}
        facts["image"] = {
            "성공": res.get("success"),
            "폴백": res.get("used_fallback"),
            "파일경로": data.get("url"),
        }

    # 5) customer 사실 정리
    if "customer" in results:
        res = results["customer"]
        data = res.get("data") or {}
        facts["customer"] = {
            "성공": res.get("success"),
            "폴백": res.get("used_fallback"),
            "답변": data.get("answer", ""),
        }

    return facts


def _get_cost_ratio_60d() -> Optional[float]:
    """최근 60일(달력 기준) 재료비 원가율(%)을 계산한다."""
    daily = get_daily()
    purchases = get_purchases()
    if daily.empty or purchases.empty:
        return None
    end_date = daily["date"].max()
    start_date = end_date - pd.Timedelta(days=59)
    sales_sum = daily[(daily["date"] >= start_date) & (daily["date"] <= end_date)]["sales"].sum()
    if sales_sum <= 0:
        return None
    mat_sum = purchases[
        (purchases["date"] >= start_date)
        & (purchases["date"] <= end_date)
        & (purchases["category"].isin({"alcohol", "food_ingredients"}))
    ]["amount"].sum()
    return round(float(mat_sum) / float(sales_sum) * 100, 1)


def _build_order_section(facts: dict) -> str:
    """order 결과가 있을 때 코드로 발주표, 총액, 총액 경고를 작성한다."""
    order_f = facts.get("order")
    if not order_f:
        return ""
    lines = ["[발주 제안 내역]"]
    items = order_f.get("품목목록") or []
    if items:
        for item_line in items:
            lines.append(f"- {item_line}")
    else:
        lines.append("- 제안된 품목 없음")

    tc = order_f.get("total_cost")
    avg = order_f.get("recent_weekly_avg")
    avg_basis = order_f.get("avg_basis") or ""
    if tc is not None:
        if avg is not None:
            basis_str = f", {avg_basis}" if avg_basis else ""
            avg_note = f" (최근 8회 평균 {avg:,}원{basis_str})"
        else:
            avg_note = ""
        lines.append(f"- 예상 총액: {tc:,}원{avg_note}")

    # 지난 발주(최근 1회) 한 줄 요약
    last_order = order_f.get("last_order")
    if isinstance(last_order, dict) and last_order.get("items"):
        lo_items = last_order["items"]
        summary_parts = [f"{it['name']} {it['quantity']}" for it in lo_items[:6]]
        extra = f" 외 {len(lo_items) - 6}건" if len(lo_items) > 6 else ""
        lines.append(
            f"- 지난 발주({last_order.get('date')}): {', '.join(summary_parts)}{extra}, "
            f"합계 {int(last_order.get('total', 0)):,}원"
        )

    excluded = order_f.get("price_excluded_items") or []
    if excluded:
        lines.append(f"- 단가 미등록 제외 품목: {', '.join(excluded)}")

    cost_warning = order_f.get("cost_warning")
    if cost_warning:
        lines.append(f"- ⚠️ 총액 주의: {cost_warning}")
    return "\n".join(lines)


def _build_checklist_section(results: Dict[str, dict], facts: dict) -> str:
    """실행된 에이전트 결과만을 기준으로 코드가 체크리스트(0~3개)를 생성한다."""
    items: List[str] = []

    # 1) 정상 성공한 에이전트별 구체적 행동 항목
    if "order" in results and results["order"].get("success") and not results["order"].get("used_fallback"):
        tc = (facts.get("order") or {}).get("total_cost")
        tc_text = f" (총 {tc:,}원)" if tc is not None else ""
        items.append(f"☐ 풍원식품 발주 제안 검토 후 주문{tc_text}")

    if "content" in results and results["content"].get("success") and not results["content"].get("used_fallback"):
        items.append("☐ 인스타 홍보글 게시")

    if "image" in results:
        img_res = results["image"]
        if img_res.get("success") and not img_res.get("used_fallback"):
            path = (facts.get("image") or {}).get("파일경로") or "경로 확인"
            items.append(f"☐ 포스터 확인 후 게시 ({path})")
        else:
            items.append("☐ 포스터 직접 제작 필요 (이미지 생성 실패)")

    # 2) sales 단독 실행 시 최근 30일 원가율이 60일 평균보다 2%p 이상 높으면 점검 추가
    if set(results.keys()) == {"sales"} and not results["sales"].get("used_fallback"):
        sales_stats_data = (results["sales"].get("data") or {}).get("stats") or {}
        cost_30 = sales_stats_data.get("최근30일_원가율(%)")
        cost_60 = _get_cost_ratio_60d()
        if cost_30 is not None and cost_60 is not None and (cost_30 - cost_60) >= 2.0:
            items.append(f"☐ 원가율 점검 ({cost_30}%)")

    # 3) 폴백 또는 실패한 에이전트 확인 필요 항목 (image는 위에서 이미 처리)
    for agent_name, res in results.items():
        if agent_name == "image":
            continue
        if res.get("used_fallback") or not res.get("success"):
            items.append(f"☐ 확인 필요: {agent_name} ({res.get('message', '')})")

    items = items[:3]
    if not items:
        return ""
    return "[체크리스트]\n" + "\n".join(items)


def _build_events_section(upcoming_events: List[dict]) -> str:
    """다가오는 매장 사정이 있을 때 코드로 일정 섹션을 작성한다."""
    if not upcoming_events:
        return ""
    lines = ["[다가오는 매장 사정]"]
    for ev in upcoming_events[:5]:
        lines.append(f"- {ev['start_date']} ~ {ev['end_date']}: {ev['title']} (영향: {ev['impact']})")
    return "\n".join(lines)


def node_reporter(state: OfficeState) -> OfficeState:
    """[AI 요약(3줄 이내)]과 [코드 생성 섹션(발주표·체크리스트·일정)]을 조합해 브리핑을 만든다."""
    results = state["results"]
    mode = current_mode()
    upcoming_events = _get_upcoming_events(days=14)
    facts = _build_facts(results, upcoming_events)
    demo_notice = "⚠️ 데모 데이터 기준" if mode != "store" else ""

    # 계획이 customer 하나뿐이면 별도 브리핑 생성 없이 답변 전문만 바로 전달
    tasks = (state.get("plan") or {}).get("tasks") or []
    if len(tasks) == 1 and tasks[0]["agent"] == "customer" and "customer" in facts:
        answer = facts["customer"].get("답변", "")
        prefix = f"{demo_notice}\n" if demo_notice else ""
        briefing = f"{prefix}손님께 이렇게 답하세요:\n{answer}"
        log("📝 손님 응대 답변 전달 완료")
        elapsed = round(time.time() - state.get("started_at", time.time()), 2)
        return {"briefing": briefing, "facts": facts, "mode": mode, "elapsed": elapsed}

    # 1) AI 요약 생성 (3줄 이내, facts에 있는 실행 결과만 언급, 구체적 예시 문장 배제)
    try:
        prompt = f"""당신은 '{STORE_NAME}' 사장님의 AI 비서실장입니다.
아래 [사실 목록]에 실제로 포함된 에이전트 결과만 바탕으로 3줄 이내의 짧은 한국어 요약을 작성하세요.

[작성 규칙]
1. 반드시 3줄 이내로 핵심만 요약하세요. 발주표와 체크리스트는 별도로 붙이므로 여기에는 쓰지 마세요.
2. [사실 목록]에 없는 에이전트 작업, 매장 정책, 손님 특성, 요일 특성을 절대 지어내지 마세요.
3. 발주는 사장님이 직접 실행하므로 "완료" 대신 "제안"이라고 쓰세요 ("발주 완료" 표현 금지).
4. 요일별 매출 차이는 숫자로만 말하고, '높다/낮다' 같은 판단은 '요일 격차 20% 이상 여부'가 true일 때만 쓰세요.
5. 사실 목록의 키 이름이나 밑줄(_)이 들어간 표기는 문장에 그대로 쓰지 말고 자연스러운 한국어로 풀어 쓰세요.
6. 폴백이나 실패가 있는 항목은 "확인 필요"라고 짧게 언급하세요.

[사장님 요청] {state['query']}
[사실 목록] {json.dumps(facts, ensure_ascii=False)}"""
        ai_summary = ask_llm(prompt).strip()
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ Reporter: AI 요약 실패 → 단순 결과 목록으로 대체 ({type(e).__name__})")
        ai_summary = "\n".join(
            f"- {k}: {'✅' if v['success'] else '❌'} {v['message']}"
            + (" (확인 필요)" if v.get("used_fallback") or not v.get("success") else "")
            for k, v in results.items()
        )

    # 2) 코드가 만든 확정 섹션 조합 (발주 섹션, 매장 사정 섹션, 체크리스트 섹션)
    sections: List[str] = []
    if demo_notice:
        sections.append(demo_notice)
    if ai_summary:
        sections.append(ai_summary)

    order_sec = _build_order_section(facts)
    if order_sec:
        sections.append(order_sec)

    events_sec = _build_events_section(upcoming_events)
    if events_sec:
        sections.append(events_sec)

    checklist_sec = _build_checklist_section(results, facts)
    if checklist_sec:
        sections.append(checklist_sec)

    briefing = "\n\n".join(sections)
    log("📝 브리핑 작성 완료")
    elapsed = round(time.time() - state.get("started_at", time.time()), 2)
    return {"briefing": briefing, "facts": facts, "mode": mode, "elapsed": elapsed}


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
