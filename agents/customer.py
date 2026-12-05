"""
손님 응대 에이전트(RAG) 모듈.
매장 안내 텍스트(MENU_FAQ)를 FAISS 벡터스토어로 색인해 유사도 검색 기반 답변을 생성하며,
API 실패 시 단순 키워드 매칭 폴백으로 응대한다.
"""

from __future__ import annotations

from .core import STORE_NAME, AgentResult, ask_llm, has_api_key
from .data import MENU_FAQ

# FAISS 벡터스토어 캐시 (최초 요청 시 1회만 생성)
_vectorstore = None


def get_vectorstore():
    """MENU_FAQ 항목을 임베딩하여 FAISS 벡터스토어를 지연 초기화한다."""
    global _vectorstore
    if _vectorstore is None:
        from langchain_community.vectorstores import FAISS
        from langchain_openai import OpenAIEmbeddings

        chunks = [c.strip() for c in MENU_FAQ.strip().split("\n") if c.strip().startswith("-")]
        _vectorstore = FAISS.from_texts(chunks, OpenAIEmbeddings(model="text-embedding-3-small"))
    return _vectorstore


def customer_agent(req: dict) -> AgentResult:
    """손님 질문과 유사한 매장 정보를 검색(RAG)해 사실 기반으로 답변한다."""
    if not has_api_key():
        raise RuntimeError("OPENAI_API_KEY 없음")

    q = req.get("question") or req.get("task", "")
    docs = get_vectorstore().similarity_search(q, k=4)
    ctx = "\n".join(d.page_content for d in docs)
    prompt = f"""당신은 {STORE_NAME}의 친절한 응대 직원입니다.
아래 [매장 정보]에 있는 내용만으로 답하세요. 정보에 없으면 "사장님께 확인 후 안내드리겠습니다"라고 하세요.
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
    """RAG/LLM 실패 시 질문 키워드가 포함된 매장 정보 줄을 직접 찾아 답변한다."""
    q = req.get("question") or req.get("task", "")
    lines = [l.strip("- ").strip() for l in MENU_FAQ.split("\n") if l.strip().startswith("-")]
    hits = [l for l in lines if any(w in l for w in q.replace("?", " ").split() if len(w) >= 2)]
    answer = "\n".join(hits[:3]) if hits else "사장님께 확인 후 안내드리겠습니다."
    return AgentResult(
        agent="customer",
        success=True,
        data={"question": q, "answer": answer, "sources": ""},
        message="키워드 검색으로 답변 (폴백)",
        error=err,
    )
