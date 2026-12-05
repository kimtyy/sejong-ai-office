# 🍺 사장님 AI 비서실

소상공인 매장 운영을 돕는 **Supervisor 패턴 멀티에이전트** 서비스입니다.
사장님이 "이번 주말 장사 준비 좀 해줘"라고 한마디 하면, AI 비서실장(Supervisor)이 요청을 나눠 전문 에이전트들에게 맡기고 결과를 브리핑으로 정리합니다.

## 에이전트 구성
| 에이전트 | 역할 |
|---|---|
| Supervisor | 요청 분석 → 작업 계획(Pydantic) → 결과 종합 브리핑 |
| sales | 매출 추이, 5/20/60일 이동평균선, 원가율 분석 |
| order | 날씨 예보(Open-Meteo) + 매출 기반 발주 제안 |
| content | 인스타그램·블로그·쇼츠 대본 홍보 콘텐츠 |
| image | 홍보 포스터 이미지 생성 |
| customer | 메뉴·영업시간·예약 문의 응대 (FAISS RAG, 다국어) |

## 기술 스택
LangChain · LangGraph(StateGraph) · Pydantic · OpenAI gpt-4o-mini · FAISS · Streamlit · ngrok

## 에러 처리
모든 에이전트는 `재시도(2회) → 폴백 → 실패 보고` 순서로 동작합니다.
API 키가 없거나 날씨·이미지 API가 실패해도 규칙 기반 결과로 서비스가 이어집니다.

## 실행 방법 (Google Colab)
1. `사장님_AI_비서실.ipynb`를 Colab에서 엽니다.
2. 왼쪽 🔑(보안 비밀)에 `OPENAI_API_KEY`, `NGROK_AUTH_TOKEN`을 등록합니다.
3. 위에서부터 순서대로 실행합니다. 마지막 셀에서 나온 주소로 Streamlit 화면에 접속합니다.

## 데이터
실제 매장 운영 패턴(월요일 휴무, 금·토 손님 집중, 계절성)을 반영한 **시뮬레이션 데이터**를 코드가 생성합니다.

## 파일
- `사장님_AI_비서실.ipynb` — 전체 실행 노트북
- `seolmaek_agents.py` — 에이전트·Supervisor 모듈
- `app.py` — Streamlit 화면
