"""
사장님 AI 비서실 (Owner's AI Office) - 멀티에이전트 모듈
---------------------------------------------------------------
Supervisor 패턴(13주차) 기반: 상위 Supervisor가 요청을 분석해
5개의 전문 에이전트에게 작업을 나누고, 결과를 모아 브리핑을 만든다.

  - sales     : 매출 분석 에이전트      (4주차 리서치/보고서)
  - order     : 발주 제안 에이전트      (10주차 스마트 업무 비서)
  - content   : 홍보 콘텐츠 에이전트    (3·5주차 블로그/쇼츠)
  - image     : 홍보 이미지 에이전트    (6주차 마케팅 이미지)
  - customer  : 손님 응대 에이전트(RAG) (12주차 도메인 특화 상담)

모든 에이전트는 같은 입력(dict)과 같은 출력(AgentResult)을 쓰는
표준 인터페이스를 따른다 (낮은 결합도 / 높은 응집도).
API 키가 없거나 외부 API가 실패하면 폴백(Fallback)으로 동작을 이어간다.
"""

from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, TypedDict

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

# ------------------------------------------------------------------
# 0. 설정
# ------------------------------------------------------------------
MODEL = "gpt-4o-mini"
IMAGE_MODEL = "dall-e-3"
STORE_NAME = "설맥 (가평 현리점)"
LAT, LON = 37.83, 127.51  # 가평군 조종면 현리 부근

LOG: List[str] = []  # 실행 로그 (시연 영상에서 '에이전트가 무엇을 했는지' 보여주기 용)


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    LOG.append(line)
    print(line)


def has_api_key() -> bool:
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


def safe_execute(agent_name: str, func: Callable[[dict], AgentResult], request: dict,
                 retries: int = 2, fallback: Optional[Callable[[dict, str], AgentResult]] = None) -> AgentResult:
    """재시도 -> 폴백 -> 실패 보고 순서로 에러를 처리한다 (13주차 3교시)."""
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
    if fallback:
        log(f"🔁 {agent_name}: 폴백 실행")
        res = fallback(request, last_error)
        res.used_fallback = True
        return res
    return AgentResult(agent=agent_name, success=False, message="작업 실패", error=last_error)


# ------------------------------------------------------------------
# 2. LLM 호출 도우미
# ------------------------------------------------------------------
_llm = None


def get_llm():
    global _llm
    if _llm is None:
        from langchain_openai import ChatOpenAI
        _llm = ChatOpenAI(model=MODEL, temperature=0.4, timeout=40)
    return _llm


def ask_llm(prompt: str) -> str:
    if not has_api_key():
        raise RuntimeError("OPENAI_API_KEY 없음")
    return get_llm().invoke(prompt).content


# ------------------------------------------------------------------
# 3. 예시 데이터 (실제 매장 패턴을 반영한 시뮬레이션)
# ------------------------------------------------------------------
def make_sample_data(days: int = 180, end: Optional[date] = None, seed: int = 7) -> pd.DataFrame:
    """
    설맥 운영 패턴을 반영한 일별 매출/매입 시뮬레이션 데이터
      - 월요일 휴무
      - 금·토 매출 집중 (군부대 외출·외박 손님)
      - 여름 성수기, 겨울 비수기
      - 월말(급여일 전후) 소폭 상승
    """
    rng = np.random.default_rng(seed)
    end = end or date.today() - timedelta(days=1)
    dates = [end - timedelta(days=i) for i in range(days)][::-1]
    weekday_factor = {0: 0.0, 1: 0.55, 2: 0.6, 3: 0.75, 4: 1.45, 5: 1.7, 6: 0.85}
    rows = []
    for d in dates:
        wf = weekday_factor[d.weekday()]
        if wf == 0:
            continue
        season = 1 + 0.25 * np.cos((d.timetuple().tm_yday - 200) / 365 * 2 * np.pi)
        payday = 1.12 if d.day >= 24 or d.day <= 2 else 1.0
        base = 620_000
        sales = base * wf * season * payday * rng.normal(1, 0.12)
        guests = max(3, int(sales / rng.normal(23_000, 2_000)))
        beer_ratio = rng.normal(0.62, 0.04)
        cost = sales * rng.normal(0.36, 0.035)
        rows.append({
            "date": pd.Timestamp(d),
            "weekday": "월화수목금토일"[d.weekday()],
            "sales": int(round(sales, -2)),
            "guests": guests,
            "beer_sales": int(round(sales * beer_ratio, -2)),
            "food_sales": int(round(sales * (1 - beer_ratio), -2)),
            "purchase": int(round(cost, -2)),
        })
    return pd.DataFrame(rows)


MENU_FAQ = """
[매장 정보]
- 상호: 설맥 (가평 현리점), 수제맥주 펍
- 위치: 경기도 가평군 조종면 현리 (현리 터미널 도보 3분)
- 영업시간: 화~일 18:00 ~ 02:00 (라스트오더 01:00), 월요일 정기 휴무
- 좌석: 4인 테이블 8개, 바 좌석 6석. 최대 단체 30명까지 (단체는 하루 전 예약)
- 주차: 매장 앞 공영주차장 이용 (무료)

[대표 메뉴]
- 설맥 라거 500cc 5,500원 / 1,000cc 9,900원
- 현리 IPA 500cc 7,000원 (쌉쌀한 홉 향, 도수 6.2%)
- 바이젠 500cc 6,500원
- 흑맥주 스타우트 500cc 7,000원
- 치킨 반반 21,000원 / 감자튀김 9,000원 / 소시지 모둠 18,000원 / 노가리 8,000원

[이벤트/정책]
- 군 장병 할인: 신분증 제시 시 맥주 10% 할인 (금·토 포함)
- 생일 손님: 생일 당일 신분증 제시 시 라거 1잔 무료
- 예약: 전화(031-000-0000) 또는 네이버 예약. 4인 이상 예약 권장
- 미성년자 출입 불가, 신분증 확인 필수
- 반려동물: 테라스석(여름철)만 가능
- 결제: 카드, 현금, 제로페이 가능
"""


# ------------------------------------------------------------------
# 4. 전문 에이전트들
# ------------------------------------------------------------------
DATA: pd.DataFrame = make_sample_data()


def set_data(df: pd.DataFrame) -> None:
    global DATA
    DATA = df


# 4-1. 매출 분석 에이전트 ------------------------------------------
def sales_stats(df: pd.DataFrame) -> dict:
    s = df.set_index("date")["sales"]
    ma = {f"ma{n}": int(s.rolling(n).mean().iloc[-1]) for n in (5, 20, 60) if len(s) >= n}
    last7 = df.tail(6)  # 월요일 휴무라 영업일 6일 = 1주
    prev7 = df.iloc[-12:-6]
    by_wd = df.groupby("weekday")["sales"].mean().reindex(list("화수목금토일")).round(-3)
    cross = None
    if len(s) >= 21:
        m5, m20 = s.rolling(5).mean(), s.rolling(20).mean()
        if m5.iloc[-2] <= m20.iloc[-2] and m5.iloc[-1] > m20.iloc[-1]:
            cross = "골든크로스 (단기 상승 전환)"
        elif m5.iloc[-2] >= m20.iloc[-2] and m5.iloc[-1] < m20.iloc[-1]:
            cross = "데드크로스 (단기 하락 전환)"
        else:
            cross = "5일선이 20일선 위" if m5.iloc[-1] > m20.iloc[-1] else "5일선이 20일선 아래"
    return {
        "기간": f"{df['date'].min().date()} ~ {df['date'].max().date()}",
        "최근1주_매출": int(last7["sales"].sum()),
        "전주_매출": int(prev7["sales"].sum()),
        "전주대비_증감률(%)": round((last7["sales"].sum() / max(prev7["sales"].sum(), 1) - 1) * 100, 1),
        "이동평균": ma,
        "이평선_신호": cross,
        "요일별_평균매출": {k: int(v) for k, v in by_wd.items() if not pd.isna(v)},
        "최근30일_원가율(%)": round(df.tail(26)["purchase"].sum() / df.tail(26)["sales"].sum() * 100, 1),
        "최근1주_손님수": int(last7["guests"].sum()),
    }


def sales_agent(req: dict) -> AgentResult:
    stats = sales_stats(DATA)
    prompt = f"""당신은 소상공인 매장의 매출 분석가입니다.
아래 통계를 보고 사장님이 바로 이해할 수 있게 3~4줄로 해석하세요.
숫자는 '만원' 단위로 반올림하고, 이동평균선 신호와 원가율에 대한 판단을 꼭 포함하세요.
[매장] {STORE_NAME}
[사장님 요청] {req.get('task', '')}
[통계] {json.dumps(stats, ensure_ascii=False)}"""
    insight = ask_llm(prompt)
    return AgentResult(agent="sales", success=True, data={"stats": stats, "insight": insight},
                       message="매출 분석 완료")


def sales_fallback(req: dict, err: str) -> AgentResult:
    stats = sales_stats(DATA)
    insight = (f"최근 1주 매출 {stats['최근1주_매출']/10000:.0f}만원 "
               f"(전주 대비 {stats['전주대비_증감률(%)']:+.1f}%). "
               f"이평선 신호: {stats['이평선_신호']}. 최근 원가율 {stats['최근30일_원가율(%)']}%.")
    return AgentResult(agent="sales", success=True, data={"stats": stats, "insight": insight},
                       message="AI 해석 없이 통계만 제공 (폴백)", error=err)


# 4-2. 발주 제안 에이전트 ------------------------------------------
class OrderItem(BaseModel):
    item: str = Field(description="품목명")
    qty: str = Field(description="권장 수량과 단위")
    reason: str = Field(description="근거 한 줄")


class OrderPlan(BaseModel):
    summary: str = Field(description="발주 방향 한 줄 요약")
    items: List[OrderItem]


def get_weather(days: int = 4) -> List[dict]:
    """Open-Meteo 무료 API(키 불필요)로 가평 날씨 예보를 가져온다."""
    import requests
    url = ("https://api.open-meteo.com/v1/forecast"
           f"?latitude={LAT}&longitude={LON}&daily=temperature_2m_max,temperature_2m_min,"
           "precipitation_probability_max&timezone=Asia%2FSeoul&forecast_days=" + str(days))
    r = requests.get(url, timeout=8)
    r.raise_for_status()
    d = r.json()["daily"]
    return [{"날짜": d["time"][i], "최고": d["temperature_2m_max"][i], "최저": d["temperature_2m_min"][i],
             "강수확률": d["precipitation_probability_max"][i]} for i in range(len(d["time"]))]


def seasonal_weather_guess(days: int = 4) -> List[dict]:
    """날씨 API 실패 시 폴백: 월별 평년 기온으로 대체"""
    normal = {1: (-1, -12), 2: (3, -9), 3: (10, -3), 4: (18, 4), 5: (24, 10), 6: (28, 16),
              7: (29, 21), 8: (30, 21), 9: (26, 14), 10: (20, 6), 11: (11, -1), 12: (3, -8)}
    out = []
    for i in range(days):
        d = date.today() + timedelta(days=i)
        hi, lo = normal[d.month]
        out.append({"날짜": str(d), "최고": hi, "최저": lo, "강수확률": None, "비고": "평년값(추정)"})
    return out


def order_agent(req: dict) -> AgentResult:
    weather_source = "Open-Meteo 실시간 예보"
    try:
        weather = get_weather()
    except Exception as e:  # noqa: BLE001  - 도구 단위 폴백
        log(f"⚠️ order: 날씨 API 실패 → 평년 기온으로 대체 ({type(e).__name__})")
        weather, weather_source = seasonal_weather_guess(), "평년 기온(날씨 API 실패로 대체)"
    stats = sales_stats(DATA)
    from langchain_core.output_parsers import PydanticOutputParser
    parser = PydanticOutputParser(pydantic_object=OrderPlan)
    prompt = f"""당신은 수제맥주 펍의 발주 담당 비서입니다.
날씨 예보와 매출 통계를 보고 이번 영업일들을 위한 발주를 5~6개 품목으로 제안하세요.
금·토 매출이 높고 군 장병 손님이 많습니다. 추울수록 따뜻한 안주, 더울수록 라거 소비가 늘어납니다.
[요청] {req.get('task', '')}
[날씨({weather_source})] {json.dumps(weather, ensure_ascii=False)}
[요일별 평균매출] {json.dumps(stats['요일별_평균매출'], ensure_ascii=False)}
[이평선 신호] {stats['이평선_신호']}
{parser.get_format_instructions()}"""
    plan = parser.parse(ask_llm(prompt))
    return AgentResult(agent="order", success=True,
                       data={"weather": weather, "weather_source": weather_source, "plan": plan.model_dump()},
                       message="발주 제안 완료")


def order_fallback(req: dict, err: str) -> AgentResult:
    stats = sales_stats(DATA)
    up = "상승" in str(stats["이평선_신호"]) or "위" in str(stats["이평선_신호"])
    k = 1.15 if up else 1.0
    items = [
        {"item": "설맥 라거 케그(20L)", "qty": f"{round(3*k)}통", "reason": "주말 매출 비중 최다"},
        {"item": "현리 IPA 케그(20L)", "qty": f"{round(1*k)}통", "reason": "꾸준한 판매"},
        {"item": "냉동 치킨(1kg)", "qty": f"{round(8*k)}팩", "reason": "대표 안주"},
        {"item": "감자튀김(2kg)", "qty": f"{round(4*k)}봉", "reason": "회전율 높음"},
    ]
    return AgentResult(agent="order", success=True,
                       data={"weather": seasonal_weather_guess(), "weather_source": "평년값",
                             "plan": {"summary": "기본 발주표 (AI 없이 규칙 기반)", "items": items}},
                       message="규칙 기반 기본 발주표 제공 (폴백)", error=err)


# 4-3. 홍보 콘텐츠 에이전트 ----------------------------------------
class PromoContent(BaseModel):
    instagram: str = Field(description="인스타그램 게시글 (이모지, 해시태그 5개 포함, 5줄 이내)")
    blog_title: str = Field(description="네이버 블로그 제목")
    blog_intro: str = Field(description="블로그 도입부 3~4문장")
    shorts_script: List[str] = Field(description="15초 쇼츠 대본, 장면별 3~4줄")
    image_prompt: str = Field(description="홍보 포스터 이미지 생성을 위한 영어 프롬프트")


def content_agent(req: dict) -> AgentResult:
    from langchain_core.output_parsers import PydanticOutputParser
    parser = PydanticOutputParser(pydantic_object=PromoContent)
    context = req.get("context", {})
    prompt = f"""당신은 동네 수제맥주 펍의 SNS 마케터입니다.
매장 정보와 앞선 분석 결과를 참고해 홍보 콘텐츠를 만드세요. 과장 광고는 피하고 실제 메뉴·가격만 쓰세요.
[요청] {req.get('task', '')}
[매장 정보] {MENU_FAQ}
[앞선 에이전트 결과 요약] {json.dumps(context, ensure_ascii=False)[:1500]}
{parser.get_format_instructions()}"""
    content = parser.parse(ask_llm(prompt))
    return AgentResult(agent="content", success=True, data=content.model_dump(), message="홍보 콘텐츠 완료")


def content_fallback(req: dict, err: str) -> AgentResult:
    data = {
        "instagram": "🍺 이번 주말도 설맥에서!\n군 장병 신분증 제시 시 맥주 10% 할인\n"
                     "화~일 18시 오픈, 월요일 휴무\n#가평맛집 #현리 #수제맥주 #설맥 #주말한잔",
        "blog_title": "가평 현리 수제맥주 펍 설맥, 이번 주말 한잔 어떠세요?",
        "blog_intro": "현리 터미널에서 걸어서 3분, 설맥입니다. 직접 고른 수제맥주와 든든한 안주로 주말을 채워보세요.",
        "shorts_script": ["(잔에 맥주 따르는 장면) 금요일 밤, 현리에서 한잔?",
                          "(치킨 클로즈업) 반반 치킨 21,000원", "(간판) 설맥 현리점, 18시 오픈!"],
        "image_prompt": "cozy craft beer pub at night, warm lights, beer glasses and fried chicken on wooden table, poster style",
    }
    return AgentResult(agent="content", success=True, data=data, message="기본 템플릿 제공 (폴백)", error=err)


# 4-4. 홍보 이미지 에이전트 ----------------------------------------
def image_agent(req: dict) -> AgentResult:
    if not has_api_key():
        raise RuntimeError("OPENAI_API_KEY 없음")
    from openai import OpenAI
    prompt = req.get("image_prompt") or (
        "Warm, inviting poster for a small Korean craft beer pub at night, golden lager glasses, "
        "fried chicken, wooden bar, cozy lights, no text")
    client = OpenAI()
    res = client.images.generate(model=IMAGE_MODEL, prompt=prompt + ", no text, no letters",
                                 size="1024x1024", n=1)
    img = res.data[0]
    url = getattr(img, "url", None)
    if not url and getattr(img, "b64_json", None):  # gpt-image 계열은 base64로 돌려줌
        import base64
        path = f"poster_{int(time.time())}.png"
        with open(path, "wb") as f:
            f.write(base64.b64decode(img.b64_json))
        url = path
    return AgentResult(agent="image", success=True, data={"url": url, "prompt": prompt},
                       message="홍보 이미지 생성 완료")


def image_fallback(req: dict, err: str) -> AgentResult:
    prompt = req.get("image_prompt", "")
    return AgentResult(agent="image", success=False, data={"url": None, "prompt": prompt},
                       message="이미지 생성 실패 → 프롬프트만 제공 (캔바 등에서 직접 제작)", error=err)


# 4-5. 손님 응대 에이전트 (RAG) -------------------------------------
_vectorstore = None


def get_vectorstore():
    global _vectorstore
    if _vectorstore is None:
        from langchain_community.vectorstores import FAISS
        from langchain_openai import OpenAIEmbeddings
        chunks = [c.strip() for c in MENU_FAQ.strip().split("\n") if c.strip().startswith("-")]
        _vectorstore = FAISS.from_texts(chunks, OpenAIEmbeddings(model="text-embedding-3-small"))
    return _vectorstore


def customer_agent(req: dict) -> AgentResult:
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
    return AgentResult(agent="customer", success=True, data={"question": q, "answer": answer, "sources": ctx},
                       message="손님 응대 완료")


def customer_fallback(req: dict, err: str) -> AgentResult:
    q = req.get("question") or req.get("task", "")
    lines = [l.strip("- ").strip() for l in MENU_FAQ.split("\n") if l.strip().startswith("-")]
    hits = [l for l in lines if any(w in l for w in q.replace("?", " ").split() if len(w) >= 2)]
    answer = ("\n".join(hits[:3]) if hits else "사장님께 확인 후 안내드리겠습니다.")
    return AgentResult(agent="customer", success=True, data={"question": q, "answer": answer, "sources": ""},
                       message="키워드 검색으로 답변 (폴백)", error=err)


# ------------------------------------------------------------------
# 5. 에이전트 레지스트리 (13주차 1교시: 통합 레지스트리)
# ------------------------------------------------------------------
REGISTRY: Dict[str, dict] = {
    "sales":    {"func": sales_agent,    "fallback": sales_fallback,    "desc": "매출·이동평균·원가율 분석"},
    "order":    {"func": order_agent,    "fallback": order_fallback,    "desc": "날씨+매출 기반 발주 제안"},
    "content":  {"func": content_agent,  "fallback": content_fallback,  "desc": "인스타·블로그·쇼츠 홍보글"},
    "image":    {"func": image_agent,    "fallback": image_fallback,    "desc": "홍보 포스터 이미지 생성"},
    "customer": {"func": customer_agent, "fallback": customer_fallback, "desc": "메뉴·영업·예약 문의 응대(RAG)"},
}


def run_agent(name: str, request: dict) -> AgentResult:
    if name not in REGISTRY:
        return AgentResult(agent=name, success=False, message="등록되지 않은 에이전트", error="unknown agent")
    log(f"▶️ {name} 에이전트 시작: {str(request.get('task', ''))[:50]}")
    spec = REGISTRY[name]
    res = safe_execute(name, spec["func"], request, fallback=spec["fallback"])
    log(f"{'✅' if res.success else '❌'} {name}: {res.message}")
    return res


# ------------------------------------------------------------------
# 6. Supervisor (13주차 2교시)
# ------------------------------------------------------------------
class Task(BaseModel):
    agent: str = Field(description="sales, order, content, image, customer 중 하나")
    task: str = Field(description="에이전트에게 내릴 구체적인 작업 지시")


class TaskPlan(BaseModel):
    reasoning: str = Field(description="이렇게 작업을 나눈 판단 근거")
    tasks: List[Task] = Field(description="실행 순서대로 나열된 작업 목록")


def supervisor_plan_llm(query: str) -> TaskPlan:
    from langchain_core.output_parsers import PydanticOutputParser
    parser = PydanticOutputParser(pydantic_object=TaskPlan)
    agents = "\n".join(f"- {k}: {v['desc']}" for k, v in REGISTRY.items())
    prompt = f"""당신은 '{STORE_NAME}' 사장님의 AI 비서실장(Supervisor)입니다.
사장님 요청을 분석해 필요한 에이전트에게만 작업을 맡기세요.
[사용 가능한 에이전트]
{agents}
[규칙]
- 필요한 에이전트만 고르세요 (불필요한 호출은 비용 낭비)
- 의존성 순서: sales → order → content → image (content 결과로 image를 만듦)
- 손님 문의에 답하는 요청이면 customer를 쓰세요
[사장님 요청] {query}
{parser.get_format_instructions()}"""
    return parser.parse(ask_llm(prompt))


def supervisor_plan_rule(query: str) -> TaskPlan:
    """LLM 계획 실패 시 폴백: 키워드 규칙으로 계획"""
    rules = [("sales", ["매출", "분석", "장사", "준비", "브리핑", "추이"]),
             ("order", ["발주", "주문", "재고", "준비", "날씨"]),
             ("content", ["홍보", "인스타", "블로그", "쇼츠", "이벤트", "준비"]),
             ("image", ["이미지", "포스터", "사진", "홍보물"]),
             ("customer", ["문의", "답변", "예약", "?", "물어"])]
    tasks = [Task(agent=a, task=query) for a, kws in rules if any(k in query for k in kws)]
    if not tasks:
        tasks = [Task(agent="sales", task=query)]
    return TaskPlan(reasoning="(규칙 기반 폴백) 요청 키워드로 에이전트를 선택", tasks=tasks)


# LangGraph 워크플로우 ----------------------------------------------
class OfficeState(TypedDict, total=False):
    query: str
    plan: dict
    results: Dict[str, dict]
    step: int
    briefing: str


def node_supervisor(state: OfficeState) -> OfficeState:
    q = state["query"]
    log(f"🧑‍💼 Supervisor: 요청 분석 → '{q}'")
    try:
        plan = supervisor_plan_llm(q)
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ Supervisor: AI 계획 실패 → 규칙 기반 계획으로 대체 ({type(e).__name__})")
        plan = supervisor_plan_rule(q)
    # 유효하지 않은 에이전트 제거 (가드레일)
    plan.tasks = [t for t in plan.tasks if t.agent in REGISTRY]
    log(f"📋 계획: {[t.agent for t in plan.tasks]} | 근거: {plan.reasoning[:60]}")
    return {"plan": plan.model_dump(), "results": {}, "step": 0}


def node_worker(state: OfficeState) -> OfficeState:
    tasks = state["plan"]["tasks"]
    i = state["step"]
    t = tasks[i]
    results = dict(state["results"])
    req = {"task": t["task"], "question": state["query"] if t["agent"] == "customer" else None,
           "context": {k: (v.get("data") or {}).get("insight") or (v.get("data") or {}).get("plan", {}).get("summary")
                       for k, v in results.items() if isinstance(v.get("data"), dict)}}
    if t["agent"] == "image" and "content" in results:
        req["image_prompt"] = (results["content"].get("data") or {}).get("image_prompt")
    res = run_agent(t["agent"], req)
    results[t["agent"]] = res.model_dump()
    return {"results": results, "step": i + 1}


def route_next(state: OfficeState) -> str:
    return "worker" if state["step"] < len(state["plan"]["tasks"]) else "reporter"


def node_reporter(state: OfficeState) -> OfficeState:
    results = state["results"]
    summary = {k: {"성공": v["success"], "폴백": v["used_fallback"], "메시지": v["message"],
                   "핵심": (json.dumps(v["data"], ensure_ascii=False)[:600] if v.get("data") else None)}
               for k, v in results.items()}
    try:
        briefing = ask_llm(f"""당신은 사장님의 AI 비서실장입니다. 각 에이전트 결과를 모아
사장님께 드릴 '오늘의 브리핑'을 6줄 이내로 정리하세요. 꼭 해야 할 일 3가지를 체크리스트(☐)로 끝에 넣으세요.
폴백으로 처리된 항목이 있으면 '확인 필요'라고 표시하세요.
[사장님 요청] {state['query']}
[에이전트 결과] {json.dumps(summary, ensure_ascii=False)}""")
    except Exception as e:  # noqa: BLE001
        log(f"⚠️ Reporter: AI 요약 실패 → 단순 목록으로 대체 ({type(e).__name__})")
        briefing = "\n".join(f"- {k}: {'✅' if v['성공'] else '❌'} {v['메시지']}" for k, v in summary.items())
    log("📝 브리핑 작성 완료")
    return {"briefing": briefing}


_graph = None


def build_graph():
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
    LOG.clear()
    return build_graph().invoke({"query": query}, {"recursion_limit": 30})
