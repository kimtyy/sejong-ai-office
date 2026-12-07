"""
손님 응대 에이전트(RAG) 모듈.
현재 모드(store/demo)의 매장 안내 텍스트를 FAISS 벡터스토어로 모드별 캐시 색인해
유사도 검색 기반 답변을 생성하며, 실패 시 키워드 매칭 또는 기본 안내 폴백으로 응대한다.
"""

from __future__ import annotations

from typing import Any, Dict

from .core import AgentResult, ask_llm, has_api_key
from .datasource import current_mode
from .store_profile import get_store_info, get_store_name

# 모드별 FAISS 벡터스토어 캐시 (store / demo 각각 별도 관리)
_vectorstores: Dict[str, Any] = {}


def clear_vectorstore_cache() -> None:
    """모드별 FAISS 벡터스토어 캐시를 비운다."""
    _vectorstores.clear()


def get_vectorstore():
    """현재 모드의 매장 정보 항목을 임베딩하여 FAISS 벡터스토어를 모드별로 캐시한다."""
    mode = current_mode()
    # store 모드에서 파일이 없으면 캐시 사용 전에 예외를 발생시켜 가짜 정보 노출을 방지
    info_text = get_store_info()
    if mode not in _vectorstores:
        from langchain_community.vectorstores import FAISS
        from langchain_openai import OpenAIEmbeddings

        chunks = [c.strip() for c in info_text.strip().split("\n") if c.strip().startswith("-")]
        _vectorstores[mode] = FAISS.from_texts(chunks, OpenAIEmbeddings(model="text-embedding-3-small"))
    return _vectorstores[mode]


def _extract_menu_section(info_text: str) -> str:
    """매장 정보 마크다운에서 [메뉴] 또는 [대표 메뉴] 섹션 전체를 추출한다."""
    lines = info_text.splitlines()
    in_menu = False
    collected = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if stripped in ("[메뉴]", "[대표 메뉴]"):
                in_menu = True
                collected.append(line)
                continue
            if in_menu:
                break
        if in_menu:
            collected.append(line)
    return "\n".join(collected).strip()


def build_customer_context(question: str) -> str:
    """RAG 검색 결과(정책·운영 정보)와 [메뉴] 섹션 전체를 합친 최종 컨텍스트를 만든다."""
    docs = get_vectorstore().similarity_search(question, k=6)
    rag_ctx = "\n".join(d.page_content for d in docs)

    # 영어 질문(IPA 등)도 한글 메뉴 전체를 놓치지 않도록 [메뉴] 섹션을 항상 함께 제공
    menu_ctx = _extract_menu_section(get_store_info())
    return f"[관련 매장·정책 정보(RAG)]\n{rag_ctx}\n\n[매장 전체 메뉴]\n{menu_ctx}" if menu_ctx else rag_ctx


def customer_agent(req: dict) -> AgentResult:
    """손님 질문과 유사한 매장 정보를 검색(RAG)하고 [메뉴] 섹션 전체를 함께 참고해 답변한다."""
    if not has_api_key():
        raise RuntimeError("OPENAI_API_KEY 없음")

    q = req.get("question") or req.get("task", "")
    ctx = build_customer_context(q)

    prompt = f"""당신은 {get_store_name()}의 친절한 응대 직원입니다.
아래 [관련 매장·정책 정보(RAG)]와 [매장 전체 메뉴]를 근거로 친절하고 정확하게 답하세요.

[응대 규칙]
1. 손님이 맥주·주류 종류(IPA, 에일, 라거, 흑맥주, 하이볼 등)를 물으면, 정확히 같은 메뉴가 없어도 [매장 전체 메뉴]에서 같은 계열(예: IPA/에일 문의 → 에일 맥주)을 찾아 "○○는 없고, 대신 △△(가격)가 있어요" 형태로 자연스럽게 안내하세요. ("죄송하지만 ~는 없지만"처럼 접속어가 겹치는 어색한 표현은 쓰지 마세요.)
2. 같은 계열도 없으면 [매장 전체 메뉴]의 주류 메뉴 중 판매 중인 맥주 종류와 가격을 안내하세요.
3. 다른 음식·안주 문의도 정확히 같은 메뉴가 없으면 [매장 전체 메뉴]에서 비슷한 메뉴와 가격을 안내하세요.
4. "사장님께 확인 후 안내드리겠습니다"는 [관련 매장·정책 정보(RAG)]와 [매장 전체 메뉴] 어디에도 근거가 전혀 없을 때만 쓰세요.
5. 손님이 외국어로 물으면 같은 언어로 답하세요.
6. 가격은 [매장 전체 메뉴]에 적힌 가격만 말하세요. 여러 종류를 안내할 때는 '눈꽃맥주 5,000원, 눈꽃수제맥주 7,000원'처럼 종류마다 가격을 짝지어 말하고, '각각' 같은 말로 가격을 뭉뚱그리지 마세요. 가격이 적혀 있지 않은 메뉴는 가격을 추측하지 말고 "가격은 매장에 문의해 주세요"라고 안내하세요.

{ctx}

[손님 질문] {q}"""
    answer = ask_llm(prompt)
    return AgentResult(
        agent="customer",
        success=True,
        data={"question": q, "answer": answer, "sources": ctx},
        message="손님 응대 완료",
    )


def customer_fallback(req: dict, err: str) -> AgentResult:
    """RAG/LLM 실패 시 질문 키워드가 포함된 매장 정보 줄을 찾아 답변한다.
    실제 매장 정보 파일 자체가 없는 경우에는 가짜 정보를 쓰지 않고 확인 안내만 반환한다.
    """
    q = req.get("question") or req.get("task", "")
    try:
        info_text = get_store_info()
    except FileNotFoundError:
        return AgentResult(
            agent="customer",
            success=True,
            data={"question": q, "answer": "사장님께 확인 후 안내드리겠습니다.", "sources": ""},
            message="실제 매장 정보 파일 없음 → 기본 안내 (폴백)",
            error=err,
        )

    lines = [l.strip("- ").strip() for l in info_text.split("\n") if l.strip().startswith("-")]
    hits = [l for l in lines if any(w in l for w in q.replace("?", " ").split() if len(w) >= 2)]
    answer = "\n".join(hits[:3]) if hits else "사장님께 확인 후 안내드리겠습니다."
    return AgentResult(
        agent="customer",
        success=True,
        data={"question": q, "answer": answer, "sources": ""},
        message="키워드 검색으로 답변 (폴백)",
        error=err,
    )
