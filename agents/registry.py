"""
에이전트 통합 레지스트리 모듈.
5개 전문 에이전트(sales, order, content, image, customer)를 중앙에서 등록·관리하고,
이름으로 안전하게 실행(safe_execute)하며 실행 로그를 남기는 run_agent 함수를 제공한다.
"""

from __future__ import annotations

from typing import Dict

from .content import content_agent, content_fallback
from .core import AgentResult, log, safe_execute
from .customer import customer_agent, customer_fallback
from .image import image_agent, image_fallback
from .order import order_agent, order_fallback
from .sales import sales_agent, sales_fallback

# 등록된 전문 에이전트 목록 (실행 함수, 폴백 함수, 역할 설명)
REGISTRY: Dict[str, dict] = {
    "sales": {"func": sales_agent, "fallback": sales_fallback, "desc": "매출·이동평균·원가율 분석"},
    "order": {"func": order_agent, "fallback": order_fallback, "desc": "날씨+매출 기반 발주 제안"},
    "content": {"func": content_agent, "fallback": content_fallback, "desc": "인스타·블로그·쇼츠 홍보글"},
    "image": {"func": image_agent, "fallback": image_fallback, "desc": "홍보 포스터 이미지 생성"},
    "customer": {"func": customer_agent, "fallback": customer_fallback, "desc": "메뉴·영업·예약 문의 응대(RAG)"},
}


def run_agent(name: str, request: dict) -> AgentResult:
    """레지스트리에 등록된 에이전트를 찾아 safe_execute로 실행하고 로그를 기록한다."""
    if name not in REGISTRY:
        return AgentResult(
            agent=name,
            success=False,
            message="등록되지 않은 에이전트",
            error="unknown agent",
        )

    log(f"▶️ {name} 에이전트 시작: {str(request.get('task', ''))[:50]}")
    spec = REGISTRY[name]
    res = safe_execute(name, spec["func"], request, fallback=spec["fallback"])
    log(f"{'✅' if res.success else '❌'} {name}: {res.message}")
    return res
