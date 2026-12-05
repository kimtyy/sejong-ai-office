"""
사장님 AI 비서실 - Streamlit 웹 애플리케이션.
Supervisor + LangGraph 멀티에이전트 브리핑, 손님 응대(RAG), 매출 이동평균선 차트(Altair),
그리고 실시간 실패 시연 스위치를 모바일 친화적 화면으로 제공한다.
"""

from __future__ import annotations

import hmac
import os
from datetime import date, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from agents.core import LOG
from agents.datasource import clear_cache, current_mode, get_daily, get_events, get_purchases
from agents.faults import FAULTS, any_fault_active
from agents.registry import REGISTRY, run_agent
from agents.store_profile import get_store_name
from agents.supervisor import AGENT_LABELS, run_office_stream

# ------------------------------------------------------------------
# 0. 페이지 기본 설정 (모바일에서도 보기 좋은 centered 레이아웃)
# ------------------------------------------------------------------
st.set_page_config(page_title="사장님 AI 비서실", page_icon="🍺", layout="centered")


# ------------------------------------------------------------------
# 1. 비밀번호 게이트 (환경변수 APP_PASSWORD가 설정된 경우에만 활성화)
# ------------------------------------------------------------------
def _check_password() -> None:
    """APP_PASSWORD 환경변수가 있으면 로그인 화면을 띄우고 인증 통과 전에는 중단한다."""
    expected = os.environ.get("APP_PASSWORD", "").strip()
    if not expected:
        return
    if st.session_state.get("authenticated"):
        return

    st.title("🍺 사장님 AI 비서실")
    st.caption(get_store_name())
    with st.form("login_form"):
        pw = st.text_input("비밀번호를 입력하세요", type="password")
        submitted = st.form_submit_button("입장하기", type="primary", use_container_width=True)
    if submitted:
        if hmac.compare_digest(pw, expected):
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            st.error("비밀번호가 올바르지 않습니다.")
    st.stop()


_check_password()


# ------------------------------------------------------------------
# 2. 데이터 캐시 로더 (st.cache_data, 10분 TTL)
# ------------------------------------------------------------------
@st.cache_data(ttl=600)
def load_sales_bundle(db_fault: bool) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str]:
    """일별 매출, 매입, 이벤트 데이터와 실제 적용된 데이터 모드를 함께 캐시해 반환한다."""
    _ = db_fault  # 실패 시연 스위치 상태를 캐시 키에 반영
    daily = get_daily()
    purchases = get_purchases()
    events = get_events()
    mode = current_mode()
    return daily, purchases, events, mode


# ------------------------------------------------------------------
# 3. 사이드바: 설정 및 실패 시연 스위치
# ------------------------------------------------------------------
with st.sidebar:
    st.subheader("⚙️ 설정")
    st.markdown("**🧪 실패 시연**")
    f_image = st.checkbox("이미지 모델 고장 (400 에러)", value=FAULTS["image"], key="fault_image")
    f_sup = st.checkbox("비서실장 계획 고장 (규칙 폴백)", value=FAULTS["supervisor"], key="fault_supervisor")
    f_weather = st.checkbox("날씨 API 고장 (평년 기온 대체)", value=FAULTS["weather"], key="fault_weather")
    f_db = st.checkbox("매장 DB 고장 (데모 데이터 대체)", value=FAULTS["db"], key="fault_db")

    # DB 스위치가 변경되면 메모리 캐시와 Streamlit 캐시를 즉시 비움
    prev_db = st.session_state.get("prev_fault_db", FAULTS["db"])
    FAULTS["image"] = f_image
    FAULTS["supervisor"] = f_sup
    FAULTS["weather"] = f_weather
    FAULTS["db"] = f_db
    if f_db != prev_db:
        st.session_state["prev_fault_db"] = f_db
        clear_cache()
        st.cache_data.clear()

# 현재 모드 및 기본 데이터 로드
daily_df, purchases_df, events_df, active_mode = load_sales_bundle(FAULTS["db"])

with st.sidebar:
    st.divider()
    st.write(f"**현재 데이터 모드:** `{active_mode}`")
    st.markdown("**전문 에이전트 목록**")
    for agent_key, spec in REGISTRY.items():
        st.caption(f"- `{agent_key}`: {spec['desc']}")


# ------------------------------------------------------------------
# 4. 상단 헤더 & 모드 배지
# ------------------------------------------------------------------
st.title("🍺 사장님 AI 비서실")
st.caption(get_store_name())

if active_mode == "store":
    st.success("🟢 매장 데이터")
elif active_mode == "demo":
    st.info("🟡 데모 데이터")
else:
    st.error("🔴 매장 DB 연결 실패 – 데모 데이터로 표시 중")

if any_fault_active():
    st.warning("🧪 실패 시연 모드")


# ------------------------------------------------------------------
# 5. 탭 구성
# ------------------------------------------------------------------
tab1, tab2, tab3 = st.tabs(["🧑‍💼 비서실장", "💬 손님 응대", "📈 매출 차트"])


def _render_agent_detail(name: str, res: dict) -> None:
    """각 전문 에이전트의 상세 결과를 접이식 영역에 렌더링한다."""
    data = res.get("data") or {}
    if name == "sales":
        st.write(data.get("insight") or "")
        stats = data.get("stats") or {}
        c1, c2, c3 = st.columns(3)
        recent_sales = stats.get("최근1주_매출")
        chg = stats.get("전주대비_증감률(%)")
        cost_r = stats.get("최근30일_원가율(%)")
        c1.metric("최근 1주 매출", f"{recent_sales / 10000:.0f}만원" if recent_sales is not None else "-")
        c2.metric("전주 대비", f"{chg:+.1f}%" if chg is not None else "-")
        c3.metric("30일 원가율", f"{cost_r}%" if cost_r is not None else "-")

    elif name == "order":
        plan = data.get("plan") or {}
        if plan.get("summary"):
            st.write(plan["summary"])
        items = plan.get("items") or []
        if items:
            df_items = pd.DataFrame(items).rename(
                columns={
                    "item": "품목",
                    "qty": "수량",
                    "unit": "단위",
                    "unit_price": "단가",
                    "cost": "금액",
                    "reason": "이유",
                }
            )
            display_cols = [c for c in ["품목", "수량", "단위", "단가", "금액", "이유"] if c in df_items.columns]
            st.dataframe(df_items[display_cols], hide_index=True, use_container_width=True)

        tc = data.get("total_cost")
        avg = data.get("recent_weekly_avg")
        avg_basis = data.get("avg_basis") or ""
        if tc is not None:
            st.write(f"**예상 총액:** {tc:,}원")
        if avg is not None:
            basis_txt = f" ({avg_basis})" if avg_basis else ""
            st.write(f"**최근 8회 평균:** {avg:,}원{basis_txt}")

        last_order = data.get("last_order")
        if isinstance(last_order, dict) and last_order.get("items"):
            lo_parts = [f"{it['name']} {it['quantity']}" for it in last_order["items"][:6]]
            extra = f" 외 {len(last_order['items']) - 6}건" if len(last_order["items"]) > 6 else ""
            st.caption(
                f"지난 발주({last_order.get('date')}): {', '.join(lo_parts)}{extra} / "
                f"합계 {int(last_order.get('total', 0)):,}원"
            )

        if data.get("cost_warning"):
            st.warning(f"⚠️ 총액 주의: {data['cost_warning']}")
        if data.get("missing_frequent_items"):
            st.warning(f"⚠️ 자주 주문 품목 누락 확인 필요: {', '.join(data['missing_frequent_items'])}")

    elif name == "content":
        st.markdown("**인스타그램 게시글** (우측 상단 버튼으로 복사)")
        st.code(data.get("instagram", ""), language=None)
        if data.get("blog_title"):
            st.markdown(f"**블로그 제목:** {data['blog_title']}")
        if data.get("blog_intro"):
            st.write(data["blog_intro"])
        if data.get("shorts_script"):
            st.markdown("**15초 쇼츠 대본**")
            for idx, line in enumerate(data["shorts_script"], start=1):
                st.write(f"{idx}. {line}")
        for w in data.get("warnings") or []:
            st.warning(f"⚠️ {w}")

    elif name == "image":
        url = data.get("url")
        if url and (str(url).startswith("http") or Path(str(url)).is_file()):
            st.image(str(url), use_container_width=True)
            with st.expander("사용한 이미지 프롬프트"):
                st.code(data.get("prompt", ""), language=None)
        else:
            st.info("캔바·미리캔버스 등에서 이 설명으로 직접 만들 수 있어요")
            st.code(data.get("prompt", ""), language=None)

    elif name == "customer":
        st.write(data.get("answer", ""))


# ------------------------------------------------------------------
# 탭 1: 비서실장
# ------------------------------------------------------------------
with tab1:
    st.markdown("**빠른 요청**")
    quick_queries = [
        "내일 풍원식품 발주 준비",
        "이번 주말 장사 준비",
        "이번 주 홍보 포스터",
        "매출 어때?",
    ]
    selected_query = None
    row1 = st.columns(2)
    row2 = st.columns(2)
    for col, q_text in zip([row1[0], row1[1], row2[0], row2[1]], quick_queries):
        if col.button(q_text, use_container_width=True):
            selected_query = q_text

    user_input = st.text_input("직접 입력", placeholder="예: 이번 주말 매출 분석하고 발주 제안해줘")
    if st.button("실행", type="primary", use_container_width=True) and user_input.strip():
        selected_query = user_input.strip()

    if selected_query:
        final_state = None
        had_fallback = False
        with st.status(f"비서실장이 '{selected_query}' 작업을 진행 중입니다...", expanded=True) as status:
            for event in run_office_stream(selected_query):
                kind = event[0]
                if kind == "supervisor":
                    plan, new_logs = event[1], event[2]
                    agents_chain = " → ".join(t["agent"] for t in plan.get("tasks", []))
                    st.write(f"📋 계획: {agents_chain}")
                    for line in new_logs:
                        if "⚠️" in line or "🔁" in line:
                            had_fallback = True
                            st.caption(line)
                elif kind == "worker":
                    agent_name, res_dict, new_logs = event[1], event[2], event[3]
                    label = AGENT_LABELS.get(agent_name, agent_name)
                    if res_dict.get("used_fallback") or not res_dict.get("success"):
                        had_fallback = True
                        st.write(f"▶️ **{label}** 재시도 ⚠️ → 폴백 🔁 ({res_dict.get('message', '')})")
                    else:
                        st.write(f"▶️ **{label}** 완료 ✅")
                    for line in new_logs:
                        st.caption(line)
                elif kind == "reporter":
                    final_state, new_logs = event[1], event[2]
                    for line in new_logs:
                        if "⚠️" in line:
                            had_fallback = True
                            st.caption(line)
                    elapsed = final_state.get("elapsed", 0)
                    done_label = f"⚠️ 일부 대체 처리 ({elapsed}초)" if had_fallback else f"✅ 완료 ({elapsed}초)"
                    status.update(label=done_label, state="complete", expanded=True)

        if final_state:
            st.session_state["last_office_state"] = final_state
            st.session_state["last_office_log"] = list(LOG)

    # 최근 실행 결과 렌더링 (briefing_parts 기반)
    state = st.session_state.get("last_office_state")
    if state:
        plan = state.get("plan") or {}
        if plan.get("reasoning"):
            st.info(f"**계획 근거:** {plan['reasoning']}")

        st.subheader("📝 오늘의 브리핑")
        parts = state.get("briefing_parts") or {}

        # 1) 경고 / 확인 필요 최상단 고정
        for alert in parts.get("alerts") or []:
            st.warning(alert)

        # 2) AI 요약 본문
        if parts.get("summary"):
            st.markdown(parts["summary"])

        # 3) 발주 제안 섹션
        order_table = parts.get("order_table")
        order_meta = parts.get("order_meta")
        if order_table is not None and order_meta is not None:
            st.markdown("#### 📦 발주 제안")
            if order_table:
                df_ord = pd.DataFrame(order_table)
                if "금액" in df_ord.columns:
                    df_ord["금액"] = df_ord["금액"].map(lambda v: f"{int(v):,}원" if pd.notna(v) else "-")
                st.dataframe(df_ord[["품목", "수량", "단위", "금액"]], hide_index=True, use_container_width=True)

            tc = order_meta.get("total_cost")
            avg = order_meta.get("recent_weekly_avg")
            avg_basis = order_meta.get("avg_basis") or ""
            if tc is not None:
                delta_str = None
                if avg is not None:
                    diff = tc - avg
                    delta_str = f"{diff:+,}원 (최근 8회 평균 {avg:,}원 대비)"
                st.metric("예상 총액", f"{tc:,}원", delta=delta_str)
                if avg_basis:
                    st.caption(f"비교 기준: {avg_basis}")

            last_order = order_meta.get("last_order")
            if isinstance(last_order, dict) and last_order.get("items"):
                lo_parts = [f"{it['name']} {it['quantity']}" for it in last_order["items"][:6]]
                extra = f" 외 {len(last_order['items']) - 6}건" if len(last_order["items"]) > 6 else ""
                st.caption(
                    f"지난 발주({last_order.get('date')}): {', '.join(lo_parts)}{extra} · "
                    f"합계 {int(last_order.get('total', 0)):,}원"
                )

            if order_meta.get("cost_warning"):
                st.warning(f"⚠️ 총액 주의: {order_meta['cost_warning']}")

        # 4) 다가오는 매장 사정
        events_list = parts.get("events") or []
        if events_list:
            st.markdown("#### 📅 다가오는 매장 사정")
            for ev in events_list[:5]:
                st.write(f"- {ev['start_date']} ~ {ev['end_date']}: **{ev['title']}** (영향: {ev['impact']})")

        # 5) 할 일 체크리스트 (한 줄에 하나씩 체크박스)
        checklist = parts.get("checklist") or []
        if checklist:
            st.markdown("#### ✅ 할 일")
            for idx, item_text in enumerate(checklist):
                st.checkbox(item_text, key=f"briefing_chk_{idx}_{hash(item_text)}")

        st.subheader("📂 에이전트별 상세 결과")
        for agent_name, res in (state.get("results") or {}).items():
            if res.get("used_fallback"):
                badge = "🔁 폴백"
            elif res.get("success"):
                badge = "✅"
            else:
                badge = "❌"
            label = AGENT_LABELS.get(agent_name, agent_name)
            with st.expander(f"{badge} {label} ({agent_name}) — {res.get('message', '')}"):
                _render_agent_detail(agent_name, res)

        logs = st.session_state.get("last_office_log") or []
        with st.expander(f"🔍 실행 로그 (소요 시간: {state.get('elapsed', 0)}초)"):
            st.code("\n".join(logs) if logs else "로그 없음", language=None)


# ------------------------------------------------------------------
# 탭 2: 손님 응대
# ------------------------------------------------------------------
with tab2:
    st.markdown("**자주 묻는 예시 질문**")
    example_qs = [
        "월요일에도 영업해요?",
        "IPA 있어요?",
        "단체 20명 예약 돼요?",
    ]
    picked_q = None
    q_cols = st.columns(3)
    for col, eq in zip(q_cols, example_qs):
        if col.button(eq, use_container_width=True):
            picked_q = eq

    custom_q = st.text_input("손님 질문 입력", placeholder="예: 주차 가능해요? / Do you have draft beer?")
    if st.button("답변 생성", type="primary", use_container_width=True) and custom_q.strip():
        picked_q = custom_q.strip()

    if picked_q:
        with st.spinner("매장 정보를 확인하고 답변을 작성 중입니다..."):
            res = run_agent("customer", {"task": picked_q, "question": picked_q})
        st.session_state["last_customer_q"] = picked_q
        st.session_state["last_customer_res"] = res.model_dump()

    last_res = st.session_state.get("last_customer_res")
    if last_res:
        st.caption(f"질문: {st.session_state.get('last_customer_q', '')}")
        answer_text = (last_res.get("data") or {}).get("answer", "")
        st.markdown(f"### 💬 추천 답변\n\n{answer_text}")
        if last_res.get("used_fallback"):
            st.warning(f"🔁 폴백으로 답변했습니다: {last_res.get('message', '')}")


# ------------------------------------------------------------------
# 탭 3: 매출 차트
# ------------------------------------------------------------------
with tab3:
    if daily_df.empty:
        st.info("표시할 매출 데이터가 없습니다.")
    else:
        period = st.radio(
            "조회 기간",
            ["3개월", "6개월", "1년", "전체"],
            index=1,
            horizontal=True,
        )

        # 전체 기간에서 이동평균선을 먼저 계산한 뒤 조회 기간으로 자름
        chart_df = daily_df.sort_values("date").copy()
        chart_df["일 매출"] = chart_df["sales"] / 10000.0
        for n in (5, 20, 60, 120):
            chart_df[f"{n}일 이평선"] = chart_df["일 매출"].rolling(n).mean()

        max_dt = chart_df["date"].max()
        days_map = {"3개월": 90, "6개월": 180, "1년": 365, "전체": None}
        span_days = days_map[period]
        if span_days is not None:
            min_dt = max_dt - pd.Timedelta(days=span_days)
            view_df = chart_df[chart_df["date"] >= min_dt].copy()
        else:
            min_dt = chart_df["date"].min()
            view_df = chart_df.copy()

        # 일 매출 + 4개 이동평균선 (long format)
        series_cols = ["일 매출", "5일 이평선", "20일 이평선", "60일 이평선", "120일 이평선"]
        melted = view_df.melt(
            id_vars=["date"],
            value_vars=series_cols,
            var_name="구분",
            value_name="매출(만원)",
        ).dropna(subset=["매출(만원)"])

        color_scale = alt.Scale(
            domain=series_cols,
            range=["#cfd8dc", "#ef5350", "#42a5f5", "#66bb6a", "#ab47bc"],
        )
        stroke_scale = alt.Scale(
            domain=series_cols,
            range=[1.2, 1.8, 2.0, 2.2, 2.4],
        )

        line_chart = (
            alt.Chart(melted)
            .mark_line()
            .encode(
                x=alt.X("date:T", title="날짜", axis=alt.Axis(format="%-m/%-d")),
                y=alt.Y("매출(만원):Q", title="매출(만원)"),
                color=alt.Color("구분:N", scale=color_scale, legend=alt.Legend(orient="bottom", title=None)),
                strokeWidth=alt.StrokeWidth("구분:N", scale=stroke_scale, legend=None),
                tooltip=[
                    alt.Tooltip("date:T", title="날짜", format="%Y-%m-%d"),
                    alt.Tooltip("구분:N", title="항목"),
                    alt.Tooltip("매출(만원):Q", title="매출(만원)", format=",.1f"),
                ],
            )
            .properties(height=360)
        )

        # 이벤트 기간 회색 음영 레이어
        layers = []
        if not events_df.empty:
            ev_rows = []
            for _, row in events_df.iterrows():
                sd = pd.Timestamp(row["start_date"])
                ed = pd.Timestamp(row["end_date"])
                # 종료일 포함 시각화를 위해 하루 여유 추가
                ed_vis = ed + pd.Timedelta(days=1)
                if ed_vis >= min_dt and sd <= max_dt:
                    ev_rows.append(
                        {
                            "start": max(sd, min_dt),
                            "end": min(ed_vis, max_dt + pd.Timedelta(days=1)),
                            "title": str(row["title"]),
                        }
                    )
            if ev_rows:
                ev_shade_df = pd.DataFrame(ev_rows)
                shade_layer = (
                    alt.Chart(ev_shade_df)
                    .mark_rect(color="#9e9e9e", opacity=0.22)
                    .encode(
                        x="start:T",
                        x2="end:T",
                        tooltip=[
                            alt.Tooltip("title:N", title="매장 이벤트"),
                            alt.Tooltip("start:T", title="시작", format="%Y-%m-%d"),
                            alt.Tooltip("end:T", title="종료", format="%Y-%m-%d"),
                        ],
                    )
                )
                layers.append(shade_layer)

        layers.append(line_chart)
        st.altair_chart(alt.layer(*layers).interactive(), use_container_width=True)

        # 최근 30일 원가율 (달력 기준, 재료비 ÷ 순매출)
        start_30 = max_dt - pd.Timedelta(days=29)
        sales_30 = chart_df[(chart_df["date"] >= start_30) & (chart_df["date"] <= max_dt)]["sales"].sum()
        if not purchases_df.empty and sales_30 > 0:
            mat_30 = purchases_df[
                (purchases_df["date"] >= start_30)
                & (purchases_df["date"] <= max_dt)
                & (purchases_df["category"].isin({"alcohol", "food_ingredients"}))
            ]["amount"].sum()
            cost_ratio_30 = round(float(mat_30) / float(sales_30) * 100, 1)
        else:
            cost_ratio_30 = None

        st.metric(
            "최근 30일 원가율 (재료비 ÷ 순매출)",
            f"{cost_ratio_30}%" if cost_ratio_30 is not None else "산출 불가",
        )

        # 월별 순매출 표
        st.markdown("**월별 순매출 합계**")
        monthly = (
            view_df.assign(월=view_df["date"].dt.to_period("M").astype(str))
            .groupby("월", as_index=False)["sales"]
            .sum()
            .sort_values("월", ascending=False)
        )
        monthly["순매출(원)"] = monthly["sales"].map(lambda v: f"{int(round(v)):,}")
        monthly["순매출(만원)"] = (monthly["sales"] / 10000).round(1)
        st.dataframe(
            monthly[["월", "순매출(원)", "순매출(만원)"]],
            hide_index=True,
            use_container_width=True,
        )
