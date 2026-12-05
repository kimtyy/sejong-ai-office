"""
홍보 콘텐츠 에이전트 모듈.
현재 모드의 매장 정보와 앞선 에이전트 결과를 참고해 한국어 인스타그램·블로그·15초 쇼츠 대본과
영어 포스터 프롬프트를 생성하며, 매장 정보에 없는 할인 요청 시 경고를 함께 반환한다.
"""

from __future__ import annotations

import json
from typing import List

from pydantic import BaseModel, Field

from .core import AgentResult, ask_llm
from .datasource import get_top_menus
from .store_profile import get_store_info, get_store_name


class PromoContent(BaseModel):
    """홍보 콘텐츠 구조화 응답 형식"""

    instagram: str = Field(description="한국어 인스타그램 게시글 (이모지, 한국어 위주 해시태그 5개 포함, 5줄 이내)")
    blog_title: str = Field(description="한국어 네이버 블로그 제목")
    blog_intro: str = Field(description="한국어 블로그 도입부 3~4문장")
    shorts_script: List[str] = Field(description="한국어 15초 쇼츠 대본, 장면별 3~4줄")
    image_prompt: str = Field(
        description=(
            "홍보 포스터 이미지 생성을 위한 영어 프롬프트. "
            "음식·음료·매장 분위기만 영어로 묘사하고, 사람·인물·특정 직업·할인·간판·글자 관련 내용은 넣지 않는다."
        )
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="요청문에 매장 정보에 없는 할인·이벤트·혜택이 포함된 경우 '매장 정보에 없는 할인 요청: ...' 형식의 경고 목록",
    )


def _check_missing_discount_warning(task: str, store_info: str, existing_warnings: List[str]) -> List[str]:
    """요청문에 할인 관련 내용이 있으나 매장 정보에 실제 할인 정책이 없으면 경고를 보강한다."""
    warnings = list(existing_warnings)
    discount_keywords = ("할인", "무료", "쿠폰", "증정", "특가")
    if not any(kw in task for kw in discount_keywords):
        return warnings

    # 매장 정보에서 '(사장님 확인 필요)'가 아닌 실제 할인/혜택 줄이 있는지 확인
    has_real_discount = any(
        any(kw in line for kw in discount_keywords) and "확인 필요" not in line
        for line in store_info.splitlines()
    )
    if not has_real_discount and not any("할인" in w for w in warnings):
        warnings.append(f"매장 정보에 없는 할인 요청: {task}")
    return warnings


def content_agent(req: dict) -> AgentResult:
    """매장 정보와 컨텍스트를 바탕으로 한국어 홍보 콘텐츠와 영어 image_prompt를 생성한다."""
    from langchain_core.output_parsers import PydanticOutputParser

    parser = PydanticOutputParser(pydantic_object=PromoContent)
    context = req.get("context", {})
    store_info = get_store_info()
    top_menus = get_top_menus(days=28, n=8).to_dict(orient="records")
    task = req.get("task", "")

    prompt = f"""당신은 소상공인 매장의 SNS 마케터입니다.
아래 [매장 정보], [최근 4주 인기 메뉴 상위 8개], 앞선 분석 결과를 참고해 홍보 콘텐츠를 만드세요.

[작성 규칙]
1. instagram, blog_title, blog_intro, shorts_script는 모두 반드시 한국어로 작성하세요. 해시태그도 한국어 위주로 쓰세요. image_prompt만 영어로 작성합니다.
2. 메뉴 이름과 가격은 [매장 정보]와 [최근 4주 인기 메뉴 상위 8개]에 적힌 그대로만 사용하세요. 없는 메뉴나 가격을 지어내지 마세요.
3. 인스타그램 게시글과 15초 쇼츠 대본에는 [최근 4주 인기 메뉴 상위 8개] 또는 [매장 정보]의 실제 메뉴 이름을 반드시 2개 이상 구체적으로 쓰세요.
4. 실제 매장 메뉴와 무관한 이모지(예: 메뉴에 피자가 없는데 🍕 등)는 절대 쓰지 마세요.
5. 할인·이벤트·혜택은 [매장 정보]에 명확히 적힌 것만 언급하세요. 요청문에 할인 내용이 있더라도 [매장 정보]에 없거나 '(사장님 확인 필요)'로 비어 있으면 홍보글에 절대 쓰지 말고, warnings에 "매장 정보에 없는 할인 요청: <요청 내용>"을 추가하세요.
6. 과장 광고를 피하고 [매장 정보]에 없는 매장 특성이나 손님층을 지어내지 마세요.
7. [매장 정보]의 표현을 임의로 바꾸지 마세요. 예를 들어 '예약 가능'을 '예약 필수'처럼 강하게 바꾸거나 매장 정보에 없는 조건을 붙이지 마세요.
8. image_prompt는 음식·음료·매장 분위기만 영어로 묘사합니다. 사람, 인물, 특정 직업, 할인, 간판, 글자에 관한 내용은 넣지 않습니다.

[요청] {task}
[최근 4주 인기 메뉴 상위 8개] {json.dumps(top_menus, ensure_ascii=False)}
[매장 정보] {store_info}
[앞선 에이전트 결과 요약] {json.dumps(context, ensure_ascii=False)[:1500]}
{parser.get_format_instructions()}"""
    content = parser.parse(ask_llm(prompt))
    data = content.model_dump()
    data["warnings"] = _check_missing_discount_warning(task, store_info, data.get("warnings", []))
    return AgentResult(
        agent="content",
        success=True,
        data=data,
        message="홍보 콘텐츠 완료",
    )


def content_fallback(req: dict, err: str) -> AgentResult:
    """LLM 호출 실패 시 매장 특성을 과장하지 않는 중립적인 기본 한국어 템플릿을 반환한다."""
    store_name = get_store_name()
    data = {
        "instagram": (
            f"🍻 이번 주말도 {store_name}에서 편안한 시간 보내세요!\n"
            "시원한 술과 정성껏 준비한 안주가 기다리고 있습니다.\n"
            "#가평맛집 #현리맛집 #설맥 #주말한잔 #동네호프"
        ),
        "blog_title": f"{store_name}, 이번 주말 편안하게 한잔 어떠세요?",
        "blog_intro": f"가평 현리에 위치한 {store_name}입니다. 지인들과 부담 없이 들러 시원한 한잔과 안주를 즐겨보세요.",
        "shorts_script": [
            "(매장 내부 따뜻한 조명 장면) 이번 주말, 가볍게 한잔 생각날 때?",
            "(대표 메뉴와 시원한 잔 클로즈업) 정성껏 준비한 안주와 시원한 한잔",
            f"(테이블 전경) {store_name}에서 만나요!",
        ],
        "image_prompt": "warm evening table with cold draft beer glasses and Korean pub side dishes in a cozy neighborhood pub",
        "warnings": [],
    }
    return AgentResult(
        agent="content",
        success=True,
        data=data,
        message="기본 템플릿 제공 (폴백)",
        error=err,
    )
