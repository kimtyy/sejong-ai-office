# 🍺 사장님 AI 비서실 (Owner's AI Office)

버전 1.0.5 (2026-12-11) — 세종사이버대 'AI에이전트 서비스개발' 기말 과제 제출본

소상공인 매장 사장님의 한마디를 **비서실장(Supervisor)**이 분석해 5개 전문 에이전트에게 작업을 나누고, 실행 결과를 모아 **오늘의 브리핑**으로 보고하는 **LangGraph 멀티에이전트 서비스**입니다.  
(세종사이버대학교 'AI에이전트 서비스개발' 기말 과제)

---

## 주요 기능 (Supervisor + 전문 에이전트 5개)

| 구성 요소 | 역할 | 핵심 기술 |
| :--- | :--- | :--- |
| **Supervisor (비서실장)** | 요청 분석 → 실행 계획 수립(Pydantic) → 의존 순서 정렬·가드레일 → 오늘의 브리핑 작성 | LangGraph `StateGraph`, `PydanticOutputParser` |
| **sales (매출 분석)** | 최근 1주 매출, 전주 대비 증감률, 5/20/60일 이동평균선 신호, 달력 기준 30일 원가율 분석 | Pandas, NumPy |
| **order (발주 제안)** | Open-Meteo 실시간 날씨 + 매출 통계 + 인기 메뉴 + 최근 주류 발주 이력 기반 발주 제안 및 코드 총액 검증 | Open-Meteo API, Pydantic, 코드 검증 |
| **content (홍보 콘텐츠)** | 실제 매장 정보·인기 메뉴 기반 한국어 인스타·블로그·15초 쇼츠 대본 및 영어 이미지 프롬프트 생성 | Pydantic, 없는 할인 요청 경고 |
| **image (홍보 이미지)** | 한국 동네 호프집 스타일 가이드 기반 홍보 포스터 이미지 생성 (`outputs/` 저장) | OpenAI Image API (`gpt-image-2`) |
| **customer (손님 응대)** | 매장 정책·운영 정보(FAISS RAG) + 전체 메뉴 기반 한국어·외국어 손님 문의 응대 | FAISS, OpenAI Embeddings |

---

## 아키텍처 구조도

```text
사장님 요청 (모바일 / PC Streamlit 화면)
          │
          ▼
   ┌──────────────────────────┐
   │  Supervisor (비서실장)    │  ← LLM 계획 수립 (실패 시 키워드 규칙 폴백)
   │  + 코드 가드레일          │     의존 순서 정렬: sales → order → content → image / customer
   └───────────┬──────────────┘
               │  LangGraph StateGraph (진행 상황 실시간 스트리밍)
               ▼
   ┌────────────────────────────────────────────────────────┐
   │  Worker (통합 레지스트리 + safe_execute 재시도/폴백)     │
   │  [sales] → [order] → [content] → [image] / [customer]  │
   └───────────┬────────────────────────────────────────────┘
               │
               ▼
   ┌──────────────────────────┐
   │  Reporter (브리핑 작성)   │  ← [AI 2문장 요약] + [코드 생성 발주표·체크리스트·경고]
   └──────────────────────────┘
```

---

## 기술 스택

- **Agent / Orchestration**: Python 3.12, LangGraph, LangChain, OpenAI API, Pydantic
- **RAG / Data**: FAISS (`faiss-cpu`), Pandas, NumPy, PostgreSQL (`psycopg` 읽기 전용)
- **UI / Visualization**: Streamlit (모바일 우선 하단 고정 네비게이션), Altair

---

## 데모 모드 / 매장 모드

이 서비스는 **두 가지 데이터 모드**를 동일한 스키마(`agents/datasource.py`, `agents/store_profile.py`)로 지원합니다.

- **🟡 데모 모드 (`DATA_MODE=demo`, 기본값)**: DB나 실제 매장 정보 없이도 가상 갈비집(**한마당 숯불갈비**)의 시뮬레이션 데이터와 `store_info/demo/` 파일 3개로 즉시 실행·체험할 수 있습니다.
- **🟢 매장 모드 (`DATA_MODE=store`)**: 읽기 전용 DB 계정과 view(`ai_office.*`)에서 실제 매장 매출·매입·이벤트·인기 메뉴·거래처 발주 내역을 조회합니다. 앱 내 `⚙️ 설정` 화면에서 실제 매장 ↔ 데모 매장(갈비집)을 바로 전환해 볼 수 있으며, DB 연결 실패 시 자동으로 `demo(대체)` 모드로 전환하고 상단에 경고를 표시합니다.

> **보안 안내**: 거래처 발주 단가(`store_info/store_catalog.json`), API 키(`.env`, `.streamlit/secrets.toml`), DB 접속 주소는 이 저장소에 포함되어 있지 않습니다.

---

## 새 매장에 적용하는 방법 (파일 3개만 교체)

이 프로그램은 매장 고유 설정을 코드에서 완전히 분리했습니다. 다른 업종·다른 매장에 적용할 때는 아래 순서대로 3개 파일만 채우면 됩니다.

1. **`store_info/store_config.json`**: 상호, 업종(`business_type`), 지역 태그(`region_tags`), 위·경도(`lat`, `lon`), 휴무 요일(`closed_weekdays`), 거래처명(`supplier`), 발주 요일·입고 요일(`order_weekday`, `delivery_weekday`), 포스터 스타일(`image_style`) 입력
2. **`store_info/store_info.md`**: 매장 정보, 메뉴·가격·메뉴 설명, 이벤트/정책 작성 (공개 정보이므로 GitHub 파일로 관리 가능)
3. **`store_info/store_catalog.json`**: 발주 가능 품목, 단위(`unit`), 평소 수량(`typical`), 최대 수량(`max_qty`), 단가(`unit_price`), 주문 빈도(`ordered_weeks`) 작성 (비공개: `.gitignore` 제외, 클라우드는 Secrets `STORE_CATALOG_JSON` 사용)
4. *(선택)* DB 판매 내역이 있다면 `python make_store_draft.py`로 최근 90일 판매 메뉴 기반 `store_info.md`·`store_catalog.json` 초안 자동 생성
5. `.env` 또는 Streamlit Secrets에 `DATA_MODE=store`와 읽기 전용 `DATABASE_URL` 설정

---

## 실패-극복 설계 (Fault Tolerance)

1. **표준 인터페이스 & 재시도·폴백 (`safe_execute`)**: 모든 에이전트가 공통 `AgentResult`를 반환하며, 외부 API 실패 시 최대 2회 재시도 후 에이전트별 폴백(통계 요약, 규칙 기반 발주표, 기본 템플릿, 포스터 제작 프롬프트 제공, 키워드 응대)으로 동작을 이어갑니다.
2. **도구 단위 폴백 & 코드 검증**: 날씨 API 실패 시 월별 평년 기온으로 대체하며, 발주 품목·수량·총액은 LLM을 그대로 믿지 않고 코드로 검증·계산합니다.
3. **실패 시연 스위치 (`⚙️ 설정` → `🧪 실패 시연`)**: 이미지 모델, 비서실장 계획, 날씨 API, 매장 DB 4가지 장애 상황을 UI에서 직접 켜고 끄며 재시도·폴백 동작을 시연할 수 있습니다.

---

## 로컬 실행 방법

### 1. 가상환경 생성 및 패키지 설치
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. 환경변수 설정 (선택)
- **API 키 없이도 데모 모드 + 폴백으로 바로 실행**할 수 있습니다.
- 실제 OpenAI AI 기능을 쓰려면 `.env.example`을 복사해 `.env`를 만들고 `OPENAI_API_KEY`를 입력하세요.

### 3. 앱 실행
```powershell
streamlit run app.py
```
또는 Windows에서는 프로젝트 루트의 `run_app.bat`을 더블클릭해 바로 실행할 수 있습니다.

---

## Streamlit Community Cloud 배포

1. GitHub 저장소를 Streamlit Community Cloud에 연결하고 메인 파일로 `app.py`를 지정합니다.
2. **Settings → Secrets**에 `.streamlit/secrets.toml.example` 형식을 참고해 키와 설정(`OPENAI_API_KEY`, 선택적 `APP_PASSWORD`, `DATA_MODE` 등)을 입력합니다.
3. 설정 우선순위는 `환경변수 → st.secrets → 기본값`입니다.

---

## 새 매장에 적용하는 방법

코드를 고치지 않고 `store_info/` 아래 설정 파일 3개만 채우면 다른 업종·다른 매장에서도 바로 동작합니다.

1. **`store_config.json`** — 상호, 업종, 좌표, 휴무일(`closed_weekdays`), 거래처(`supplier`), 발주 일정(`orders`), 포스터 스타일을 적습니다.
   - `orders`는 **주 1회뿐 아니라 주 2·3회 발주도 여러 개** 넣을 수 있습니다 (요일: `0=월 ~ 6=일`).
   ```json
   "orders": [
     {"order_weekday": 6, "order_time_label": "저녁", "delivery_weekday": 1},
     {"order_weekday": 2, "order_time_label": "저녁", "delivery_weekday": 3}
   ]
   ```
2. **`info.md`** — 매장 위치·영업시간·메뉴·가격·설명·정책을 적습니다. (손님 응대·홍보 콘텐츠 근거)
3. **`catalog.json`** — 발주 가능 품목, 단위, 단가, `typical`, `max_qty`, `ordered_weeks`를 적습니다.
   - **`typical`은 주간(1주일) 기준**으로 적습니다. 주 2·3회 발주 매장은 각 입고가 덮는 영업일 매출 비중(`share`)으로 자동 환산해 1회 발주 수량을 계산합니다. (`max_qty`는 1회 발주 상한)

---

## 변경 기록

### v1.0.5 (2026-12-11)
- v1.0.5: 헤더 설정 버튼 위치·제목 줄바꿈 수정

### v1.0.4 (2026-12-10)
- v1.0.4: 헤더 설정 버튼 추가(설치형 앱에서 하단 설정 메뉴가 가려지는 문제)

### v1.0.3 (2026-12-10)
- v1.0.3: 상단 빈 공간 제거, 매장 이름 중복 표시 정리

### v1.0.2 (2026-12-10)
- v1.0.2: 모바일 화면 다듬기, 매출 금액 단위·요약 사실성·계산 건수 표기 수정, 주말 준비 요약화

### v1.0.1 (2026-12-10)
- v1.0.1: 발주 폴백이 범위형 평소 주문량('30~40')에서 멈추던 문제 수정, 폴백 실패도 안전하게 처리

### v1.0 (2026-12-10)
- 비서실장 + 전문 에이전트 5개 (LangGraph)
- 이동평균선 발주 제안, 재고 버튼, 가끔 주문 품목, 발주 문자
- 실패 시연 스위치 4종 (재시도 → 폴백)
- 매장 전환 (설맥 / 한마당 숯불갈비 데모), 매장 설정 파일 3개
- 매장닥터 DB 읽기 전용 연결, 식자재 분석 스크립트(`analysis/`)
