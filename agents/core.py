"""
사장님 AI 비서실의 공통 핵심 모듈.
환경변수(.env) 로드, 실행 로그, 표준 결과 형식(AgentResult),
안전 실행(safe_execute), LLM 호출 도우미(ask_llm, has_api_key)를 제공한다.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Any, Callable, List, Optional

from dotenv import load_dotenv
from pydantic import BaseModel

# .env 파일에서 환경변수(OPENAI_API_KEY 등) 불러오기
load_dotenv()

# ------------------------------------------------------------------
# 0. 기본 설정
# ------------------------------------------------------------------
MODEL = "gpt-4o-mini"
IMAGE_MODEL = "dall-e-3"
STORE_NAME = "설맥 (가평 현리점)"
LAT, LON = 37.8256, 127.3505  # 설맥 실제 위치 (가평군 조종면 현리)

# 실행 로그 저장소 (에이전트 실행 흐름 추적용)
LOG: List[str] = []


def log(msg: str) -> None:
    """현재 시각과 함께 실행 로그를 기록하고 콘솔에 출력한다."""
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    LOG.append(line)
    print(line)


def has_api_key() -> bool:
    """OPENAI_API_KEY 환경변수가 설정되어 있는지 확인한다."""
    return bool(os.environ.get("OPENAI_API_KEY"))


# ------------------------------------------------------------------
# 1. 표준 인터페이스
# ------------------------------------------------------------------
class AgentResult(BaseModel):
    """모든 에이전트가 돌려주는 공통 결과 형식"""

    agent: str
    success: bool
    data: Any = None
    message: str = ""
    error: Optional[str] = None
    used_fallback: bool = False


def safe_execute(
    agent_name: str,
    func: Callable[[dict], AgentResult],
    request: dict,
    retries: int = 2,
    fallback: Optional[Callable[[dict, str], AgentResult]] = None,
) -> AgentResult:
    """재시도 -> 폴백 -> 실패 보고 순서로 에러를 안전하게 처리한다."""
    last_error = ""
    for attempt in range(1, retries + 1):
        try:
            result = func(request)
            if attempt > 1:
                log(f"✅ {agent_name}: {attempt}번째 시도에서 성공")
            return result
        except Exception as e:  # noqa: BLE001
            last_error = f"{type(e).__name__}: {e}"
            log(f"⚠️ {agent_name}: {attempt}번째 시도 실패 ({last_error[:80]})")
            time.sleep(0.5 * attempt)

    # 재시도 모두 실패 시 폴백 함수 실행
    if fallback:
        log(f"🔁 {agent_name}: 폴백 실행")
        res = fallback(request, last_error)
        res.used_fallback = True
        return res

    return AgentResult(
        agent=agent_name,
        success=False,
        message="작업 실패",
        error=last_error,
    )


# ------------------------------------------------------------------
# 2. LLM 호출 도우미
# ------------------------------------------------------------------
_llm = None


def get_llm():
    """LangChain ChatOpenAI 인스턴스를 지연 초기화하여 반환한다."""
    global _llm
    if _llm is None:
        from langchain_openai import ChatOpenAI

        _llm = ChatOpenAI(model=MODEL, temperature=0.4, timeout=40)
    return _llm


def ask_llm(prompt: str) -> str:
    """API 키를 확인한 뒤 LLM에 프롬프트를 보내고 응답 텍스트를 반환한다."""
    if not has_api_key():
        raise RuntimeError("OPENAI_API_KEY 없음")
    return get_llm().invoke(prompt).content
