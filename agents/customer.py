"""
손님 응대 에이전트(RAG) 모듈.
현재 모드(store/demo)의 매장 안내 텍스트를 FAISS 벡터스토어로 모드별 캐시 색인해
유사도 검색 기반 답변을 생성하며, 실패 시 키워드 매칭 또는 기본 안내 폴백으로 응대한다.
"""

from __future__ import annotations

from typing import Any, Dict

from .core import STORE_NAME, AgentResult, ask_llm, has_api_key
from .datasource import current_mode
from .store_profile import get_store_info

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


def customer_agent(req: dict) -> AgentResult:
    """손님 질문과 유사한 매장 정보를 검색(RAG)하고 [메뉴] 섹션 전체를 함께 참고해 답변한다."""
    if not has_api_key():
        raise RuntimeError("OPENAI_API_KEY 없음")

    q = req.get("question") or req.get("task", "")
    docs = get_vectorstore().similarity_search(q, k=6)
    rag_ctx = "\n".join(d.page_content for d in docs)

    # 영어 질문(IPA 등)도 한글 메뉴 전체를 놓치지 않도록 [메뉴] 섹션을 항상 함께 제공
    menu_ctx = _extract_menu_section(get_store_info())
    ctx = f"[관련 매장·정책 정보(RAG)]\n{rag_ctx}\n\n[매장 전체 메뉴]\n{menu_ctx}" if menu_ctx else rag_ctx

    prompt = f"""당신은 {STORE_NAME}의 친절한 응대 직원입니다.
아래 [매장 정보]에 있는 내용만으로 답하세요.
손님이 찾는 메뉴가 [매장 정보]에 정확히 없으면, [매장 전체 메뉴]에서 비슷한 종류의 메뉴(예: IPA를 찾는데 에일 맥주가 있다면 그 이름과 가격)를 찾아 안내하세요.
비슷한 메뉴도 없거나 [매장 정보]에 없는 내용이면 "사장님께 확인 후 안내드리겠습니다"라고 답하세요.
손님이 외국어로 물으면 같은 언어로 답하세요.
[매장 정보]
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
