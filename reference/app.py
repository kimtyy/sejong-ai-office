"""사장님 AI 비서실 - Streamlit 화면"""
import os

import pandas as pd
import streamlit as st

import seolmaek_agents as sa

st.set_page_config(page_title="사장님 AI 비서실", page_icon="🍺", layout="wide")
st.title("🍺 사장님 AI 비서실")
st.caption(f"{sa.STORE_NAME} · Supervisor 1명 + 전문 에이전트 5명 · 데이터: 운영 패턴 기반 시뮬레이션")

with st.sidebar:
    st.subheader("⚙️ 설정")
    st.write("API 키:", "✅ 연결됨" if sa.has_api_key() else "❌ 없음 (폴백 모드로 동작)")
    st.markdown("**에이전트 목록**")
    for k, v in sa.REGISTRY.items():
        st.write(f"- `{k}` {v['desc']}")
    st.divider()
    st.markdown("**🧪 실패 시연**")
    if "default_image_model" not in st.session_state:
        st.session_state.default_image_model = sa.IMAGE_MODEL
    if st.toggle("이미지 모델 고장내기 (잘못된 모델명)", value=False):
        sa.IMAGE_MODEL = "dall-e-999"
    else:
        sa.IMAGE_MODEL = st.session_state.default_image_model

tab1, tab2, tab3 = st.tabs(["🧑‍💼 비서실장에게 지시", "💬 손님 응대", "📈 매출 차트"])

with tab1:
    examples = ["이번 주말 장사 준비 좀 해줘", "최근 매출 어때? 원가율도 봐줘",
                "금요일 군인 손님 대상 이벤트 홍보글이랑 포스터 만들어줘"]
    pick = st.selectbox("예시 요청", ["(직접 입력)"] + examples)
    query = st.text_input("요청", value="" if pick == "(직접 입력)" else pick)
    if st.button("실행", type="primary") and query:
        with st.spinner("비서실장이 팀에 일을 나누는 중..."):
            state = sa.run_office(query)
        plan = state["plan"]
        st.subheader("📋 Supervisor 작업 계획")
        st.info(plan["reasoning"])
        st.write(" → ".join(f"`{t['agent']}`" for t in plan["tasks"]))

        st.subheader("📝 오늘의 브리핑")
        st.success(state["briefing"])

        for name, r in state["results"].items():
            badge = "🔁 폴백" if r["used_fallback"] else ("✅" if r["success"] else "❌")
            with st.expander(f"{badge} {name} — {r['message']}"):
                d = r.get("data") or {}
                if name == "sales":
                    st.write(d.get("insight"))
                    st.json(d.get("stats"), expanded=False)
                elif name == "order":
                    st.caption(f"날씨 출처: {d.get('weather_source')}")
                    st.dataframe(pd.DataFrame(d.get("weather", [])), hide_index=True)
                    st.write(d.get("plan", {}).get("summary"))
                    st.dataframe(pd.DataFrame(d.get("plan", {}).get("items", [])), hide_index=True)
                elif name == "content":
                    st.text_area("인스타그램", d.get("instagram", ""), height=150)
                    st.write("**블로그:**", d.get("blog_title"))
                    st.write(d.get("blog_intro"))
                    st.write("**쇼츠 대본**")
                    for line in d.get("shorts_script", []):
                        st.write("-", line)
                elif name == "image":
                    if d.get("url"):
                        st.image(d["url"], width=420)
                    st.caption(f"프롬프트: {d.get('prompt')}")
                else:
                    st.write(d.get("answer"))
                if r.get("error"):
                    st.caption(f"에러 기록: {r['error'][:200]}")

        with st.expander("🔍 실행 로그 (에이전트가 실제로 한 일)"):
            st.code("\n".join(sa.LOG))

with tab2:
    st.write("손님 문의를 넣으면 매장 정보(RAG)에서 찾아 답합니다. 외국어도 가능.")
    q = st.text_input("손님 질문", "월요일에도 영업하나요? 군인 할인 있어요?")
    if st.button("답변 생성"):
        r = sa.run_agent("customer", {"task": q, "question": q})
        st.write(r.data["answer"])
        if r.used_fallback:
            st.warning("AI 대신 키워드 검색으로 답변했습니다 (폴백).")

with tab3:
    df = sa.DATA.set_index("date")[["sales"]].copy()
    for n in (5, 20, 60):
        df[f"{n}일 이평선"] = df["sales"].rolling(n).mean()
    st.line_chart(df.rename(columns={"sales": "일 매출"}))
    st.json(sa.sales_stats(sa.DATA), expanded=False)
