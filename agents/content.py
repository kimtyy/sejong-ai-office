"""
홍보 콘텐츠 에이전트 모듈.
매장 정보(MENU_FAQ)와 앞선 에이전트 결과를 참고해 인스타그램, 블로그, 15초 쇼츠 대본 및
포스터 이미지 생성용 영어 프롬프트를 구조화해 생성하며, 실패 시 기본 템플릿을 반환한다.
"""

from __future__ import annotations

import json
from typing import List

from pydantic import BaseModel, Field

from .core import AgentResult, ask_llm
from .store_profile import get_store_info


class PromoContent(BaseModel):
    """홍보 콘텐츠 구조화 응답 형식"""

    instagram: str = Field(description="인스타그램 게시글 (이모지, 해시태그 5개 포함, 5줄 이내)")
    blog_title: str = Field(description="네이버 블로그 제목")
    blog_intro: str = Field(description="블로그 도입부 3~4문장")
    shorts_script: List[str] = Field(description="15초 쇼츠 대본, 장면별 3~4줄")
    image_prompt: str = Field(
        description=(
            "홍보 포스터 이미지 생성을 위한 영어 프롬프트. "
            "음식·맥주·분위기만 영어로 묘사하고, 사람·군인·군대·할인·간판·글자 관련 내용은 넣지 않는다."
        )
    )


def content_agent(req: dict) -> AgentResult:
    """매장 정보와 컨텍스트를 바탕으로 SNS·블로그·쇼츠 홍보 콘텐츠를 생성한다."""
    from langchain_core.output_parsers import PydanticOutputParser

    parser = PydanticOutputParser(pydantic_object=PromoContent)
    context = req.get("context", {})
    store_info = get_store_info()
    prompt = f"""당신은 동네 수제맥주 펍의 SNS 마케터입니다.
매장 정보와 앞선 분석 결과를 참고해 홍보 콘텐츠를 만드세요. 과장 광고는 피하고 실제 메뉴·가격만 쓰세요.
[image_prompt 작성 규칙]
- image_prompt는 음식·맥주·분위기만 영어로 묘사한다.
- 사람, 군인, 군대, 할인, 간판, 글자에 관한 내용은 넣지 않는다. (할인 문구는 이미지가 아니라 홍보글에 쓴다)
[요청] {req.get('task', '')}
[매장 정보] {store_info}
[앞선 에이전트 결과 요약] {json.dumps(context, ensure_ascii=False)[:1500]}
{parser.get_format_instructions()}"""
    content = parser.parse(ask_llm(prompt))
    return AgentResult(
        agent="content",
        success=True,
        data=content.model_dump(),
        message="홍보 콘텐츠 완료",
    )


def content_fallback(req: dict, err: str) -> AgentResult:
    """LLM 호출 실패 시 사전에 준비된 기본 홍보 문구 템플릿을 반환한다."""
    data = {
        "instagram": (
            "🍺 이번 주말도 설맥에서!\n군 장병 신분증 제시 시 맥주 10% 할인\n"
            "화~일 18시 오픈, 월요일 휴무\n#가평맛집 #현리 #수제맥주 #설맥 #주말한잔"
        ),
        "blog_title": "가평 현리 수제맥주 펍 설맥, 이번 주말 한잔 어떠세요?",
        "blog_intro": "현리 터미널에서 걸어서 3분, 설맥입니다. 직접 고른 수제맥주와 든든한 안주로 주말을 채워보세요.",
        "shorts_script": [
            "(잔에 맥주 따르는 장면) 금요일 밤, 현리에서 한잔?",
            "(치킨 클로즈업) 반반 치킨 21,000원",
            "(간판) 설맥 현리점, 18시 오픈!",
        ],
        "image_prompt": "cozy craft beer pub at night, warm lights, beer glasses and fried chicken on wooden table, poster style",
    }
    return AgentResult(
        agent="content",
        success=True,
        data=data,
        message="기본 템플릿 제공 (폴백)",
        error=err,
    )
