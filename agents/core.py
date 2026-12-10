"""
사장님 AI 비서실의 공통 핵심 모듈.
환경변수(.env) 로드, 실행 로그, 표준 결과 형식(AgentResult),
안전 실행(safe_execute), LLM 호출 도우미(ask_llm, has_api_key)를 제공한다.
"""

from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv
from pydantic import BaseModel

# .env 파일에서 환경변수(OPENAI_API_KEY 등) 불러오기
load_dotenv()

# 한국 표준시(Asia/Seoul) 고정 타임존 (클라우드 UTC 서버 대응)
try:
    KST = ZoneInfo("Asia/Seoul")
except ZoneInfoNotFoundError:
    KST = timezone(timedelta(hours=9))


def now_kst() -> datetime:
    """한국 표준시(Asia/Seoul) 기준 현재 시각을 반환한다."""
    return datetime.now(KST)


def today_kst() -> date:
    """한국 표준시(Asia/Seoul) 기준 오늘 날짜를 반환한다."""
    return now_kst().date()

# ------------------------------------------------------------------
# 0. 기본 설정 (매장별 실제 값은 agents/store_config.py에서 로드, 아래는 하위 호환용 기본값)
# ------------------------------------------------------------------
MODEL = "gpt-4o-mini"
IMAGE_MODEL = "dall-e-3"
STORE_NAME = "우리 매장"
LAT, LON = 37.5665, 126.9780

# 실행 로그 저장소 (에이전트 실행 흐름 추적용)
LOG: List[str] = []


def log(msg: str) -> None:
    """한국 표준시(KST) 현재 시각과 함께 실행 로그를 기록하고 콘솔에 출력한다."""
    line = f"[{now_kst().strftime('%H:%M:%S')}] {msg}"
    LOG.append(line)
    print(line)


def get_secret(key: str, default: str = "") -> str:
    """환경변수 -> Streamlit st.secrets -> default 순서로 설정값을 안전하게 읽는다."""
    val = os.environ.get(key)
    if val is not None and str(val).strip() != "":
        return str(val).strip()

    try:
        import streamlit as st

        if key in st.secrets:
            s_val = st.secrets[key]
            if s_val is not None and str(s_val).strip() != "":
                return str(s_val).strip()
    except Exception:  # noqa: BLE001
        pass

    return default


def has_api_key() -> bool:
    """OPENAI_API_KEY가 환경변수 또는 st.secrets에 설정되어 있는지 확인한다."""
    key = get_secret("OPENAI_API_KEY")
    if key and not os.environ.get("OPENAI_API_KEY"):
        # LangChain·OpenAI SDK가 환경변수에서 바로 읽을 수 있도록 동기화
        os.environ["OPENAI_API_KEY"] = key
    return bool(key)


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
        try:
            res = fallback(request, last_error)
            res.used_fallback = True
            return res
        except Exception as fe:  # noqa: BLE001
            fb_error = f"{type(fe).__name__}: {fe}"
            log(f"⚠️ {agent_name}: 폴백도 실패 ({fb_error[:80]})")
            return AgentResult(
                agent=agent_name,
                success=False,
                message="작업 실패 (폴백 포함)",
                error=f"{last_error} / 폴백: {fb_error}",
                used_fallback=True,
            )

    return AgentResult(
        agent=agent_name,
        success=False,
        message="작업 실패",
        error=last_error,
    )


# ------------------------------------------------------------------
# 2. LLM 호출 도우미
# ------------------------------------------------------------------
_llms: Dict[float, Any] = {}


def get_llm(temperature: float = 0.4):
    """temperature별 LangChain ChatOpenAI 인스턴스를 지연 초기화하여 반환한다."""
    temp_key = round(float(temperature), 2)
    if temp_key not in _llms:
        from langchain_openai import ChatOpenAI

        _llms[temp_key] = ChatOpenAI(model=MODEL, temperature=temp_key, timeout=40)
    return _llms[temp_key]


def ask_llm(prompt: str, temperature: float = 0.4) -> str:
    """API 키를 확인한 뒤 LLM에 프롬프트를 보내고 응답 텍스트를 반환한다."""
    if not has_api_key():
        raise RuntimeError("OPENAI_API_KEY 없음")
    return get_llm(temperature=temperature).invoke(prompt).content
