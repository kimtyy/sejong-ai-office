"""
사장님 AI 비서실 - 모바일 앱 스타일 Streamlit 웹 애플리케이션.
하단 고정 네비게이션(🏠 홈 / 💬 손님 / 📈 매출 / ⚙️ 설정)과
아이보리·네이비·골드 압축 카드 레이아웃으로 스마트폰에서도 한눈에 쓰기 좋게 구성한다.
"""

from __future__ import annotations

import hmac
import html
import os
import re
from datetime import date
from pathlib import Path
from typing import Any, List, Optional

import altair as alt
import pandas as pd
import streamlit as st

from agents.content import blog_full_agent, blog_full_fallback
from agents.core import LOG, get_secret, safe_execute, today_kst
from agents.datasource import (
    clear_cache,
    current_mode,
    get_daily,
    get_events,
    get_liquor_orders,
    get_purchases,
    set_mode_override,
)
from agents.faults import FAULTS, any_fault_active
from agents.image import image_agent, image_fallback
from agents.order import STOCK_OPTIONS, apply_stock, build_final_order, format_order_sms
from agents.registry import REGISTRY, run_agent
from agents.store_config import get_config, next_order, next_order_info, open_weekdays, weekday_ko
from agents.store_profile import get_store_name
from agents.supervisor import AGENT_LABELS, run_office_stream
from ui_style import (
    apply_style,
    card,
    chips,
    render_alert_card,
    render_kpi_grid,
    render_section_card,
)

# ------------------------------------------------------------------
# 0. 페이지 설정 & 전역 스타일 적용
# ------------------------------------------------------------------
st.set_page_config(
    page_title="사장님 AI 비서실",
    page_icon="🍺",
    layout="centered",
    initial_sidebar_state="collapsed",
)
apply_style()
# 세로 포스터 카드 스타일 및 홍보 탭(segmented_control) 스타일 (ui_style.py 미수정)
st.markdown(
    """<style>
    .st-key-poster_v_card,
    .st-key-order_card,
    .st-key-final_order_card {
        background: var(--card-white);
        border-radius: 16px;
        box-shadow: var(--shadow);
        padding: 16px 20px;
        margin-bottom: 12px;
        border: 1px solid rgba(27, 42, 65, 0.06);
    }
    .st-key-promo_card [data-baseweb="button-group"] button,
    .st-key-order_card [data-baseweb="button-group"] button {
        background-color: #FAF7F2 !important;
        color: #1B2A41 !important;
        border: 1px solid rgba(27, 42, 65, 0.14) !important;
        font-weight: 600 !important;
    }
    .st-key-promo_card [data-baseweb="button-group"] button[aria-pressed="true"],
    .st-key-promo_card [data-baseweb="button-group"] button[kind="segmented_controlActive"],
    .st-key-order_card [data-baseweb="button-group"] button[aria-pressed="true"],
    .st-key-order_card [data-baseweb="button-group"] button[kind="segmented_controlActive"] {
        background-color: #1B2A41 !important;
        color: #FFFFFF !important;
        border-color: #1B2A41 !important;
    }
    .st-key-order_card [data-baseweb="button-group"] button {
        font-size: 12px !important;
        padding: 4px 8px !important;
        min-height: 32px !important;
    }
    .order-item-row {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        gap: 8px;
        padding: 8px 0 4px 0;
        border-top: 1px solid #F1ECE3;
        font-size: 14px;
    }
    .order-item-row:first-of-type {
        border-top: none;
    }
    .order-item-name {
        font-weight: 600;
        color: #1B2A41;
        word-break: keep-all;
    }
    .order-item-unit {
        font-size: 12px;
        color: #6B7280;
        font-weight: 400;
    }
    .order-item-qty {
        font-weight: 700;
        color: #B8892F;
        white-space: nowrap;
        font-size: 13px;
    }
    .order-changed-list {
        list-style: none;
        padding: 8px 12px;
        margin: 8px 0;
        background: #FAF7F2;
        border-radius: 10px;
        font-size: 13px;
        color: #1B2A41;
    }
    .order-changed-list li {
        padding: 2px 0;
    }
    @media (max-width: 640px) {
        .st-key-order_card,
        .st-key-final_order_card {
            padding: 14px 12px;
        }
        .st-key-order_card [data-baseweb="button-group"] button {
            font-size: 11px !important;
            padding: 4px 6px !important;
        }
    }
    </style>""",
    unsafe_allow_html=True,
)

# 현재 페이지 상태 (home | customer | sales | settings)
if "page" not in st.session_state:
    st.session_state["page"] = "home"


# ------------------------------------------------------------------
# 1. 비밀번호 게이트 (환경변수 APP_PASSWORD가 있을 때만 표시)
# ------------------------------------------------------------------
def _check_password() -> None:
    """APP_PASSWORD가 설정되어 있으면 통과 전까지 DB·KPI·AI 호출을 모두 차단한다."""
    expected = get_secret("APP_PASSWORD")
    if not expected or st.session_state.get("authenticated"):
        return

    st.markdown(
        '<div class="app-header"><div><div class="app-title">🍺 사장님 AI 비서실</div>'
        '<div class="app-store">사장님 전용 로그인</div></div></div>',
        unsafe_allow_html=True,
    )
    with st.form("login_form"):
        pw = st.text_input("비밀번호", type="password", placeholder="비밀번호를 입력하세요")
        submitted = st.form_submit_button("입장하기", type="primary", width="stretch")
    if submitted:
        if hmac.compare_digest(pw, expected):
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            render_alert_card("비밀번호가 맞지 않아요", is_fail=True)
    st.stop()


_check_password()


# ------------------------------------------------------------------
# 2. 데이터 캐시 로더 (AI 호출 없이 데이터만, 10분 캐시)
# ------------------------------------------------------------------
@st.cache_data(ttl=600)
def load_dashboard_data(db_fault: bool, store_choice: str) -> dict:
    """KPI 카드와 매출 차트에 필요한 데이터를 한 번에 로드해 10분간 캐시한다."""
    _ = (db_fault, store_choice)
    daily = get_daily()
    purchases = get_purchases()
    events = get_events()
    liquor = get_liquor_orders()
    mode = current_mode()
    return {
        "daily": daily,
        "purchases": purchases,
        "events": events,
        "liquor": liquor,
        "mode": mode,
    }


def _compute_kpi_summary(daily: pd.DataFrame, purchases: pd.DataFrame, liquor: pd.DataFrame) -> dict:
    """AI 호출 없이 상단 숫자 카드 3장(1주 매출, 원가율 30일, 다음 발주)을 계산한다."""
    out: dict = {
        "week_sales_man": None,
        "week_chg_pct": None,
        "cost_30": None,
        "cost_diff_pp": None,
        "next_order_label": "",
        "last_order_man": None,
    }

    if not daily.empty:
        df = daily.sort_values("date").reset_index(drop=True)
        open_days = max(len(open_weekdays()), 1)
        last7 = df.tail(open_days)
        prev7 = df.iloc[-(open_days * 2):-open_days]
        s_last = float(last7["sales"].sum())
        s_prev = float(prev7["sales"].sum()) if len(prev7) > 0 else 0.0
        out["week_sales_man"] = s_last / 10000.0
        if s_prev > 0:
            out["week_chg_pct"] = round((s_last / s_prev - 1.0) * 100.0, 1)

        max_dt = df["date"].max()
        mat_cats = {"alcohol", "food_ingredients"}

        def _cost_ratio(days_span: int) -> Optional[float]:
            start_dt = max_dt - pd.Timedelta(days=int(days_span - 1))
            sales_sum = df[(df["date"] >= start_dt) & (df["date"] <= max_dt)]["sales"].sum()
            if sales_sum <= 0 or purchases.empty:
                return None
            mat_sum = purchases[
                (purchases["date"] >= start_dt)
                & (purchases["date"] <= max_dt)
                & (purchases["category"].isin(mat_cats))
            ]["amount"].sum()
            return round(float(mat_sum) / float(sales_sum) * 100.0, 1)

        c30 = _cost_ratio(30)
        c60 = _cost_ratio(60)
        out["cost_30"] = c30
        if c30 is not None and c60 is not None:
            out["cost_diff_pp"] = round(c30 - c60, 1)

    out["next_order"] = next_order_info(today_kst())
    out["next_order_label"] = out["next_order"]["label"]

    if not liquor.empty:
        by_date = liquor.groupby("date")["amount"].sum().sort_index()
        if not by_date.empty:
            out["last_order_man"] = float(by_date.iloc[-1]) / 10000.0

    return out


def _md_safe(text: str) -> str:
    """AI가 만든 글을 st.write/st.markdown으로 보여줄 때 '~'가 취소선으로 바뀌지 않도록 이스케이프한다."""
    return str(text).replace("~", "\\~")


def _html_safe(text: str) -> str:
    """HTML 카드에 들어가는 AI 문장에서 '~'가 마크다운 취소선으로 깨지지 않도록 엔티티로 변환한다."""
    return html.escape(str(text)).replace("~", "&#126;")


def _format_shorts_lines(raw_script: Any) -> List[str]:
    """쇼츠 대본 항목이 str/dict/빈 문자열 등 어떤 형태든 깔끔한 문장 리스트로 정규화한다."""
    if not raw_script:
        return []
    items = raw_script.splitlines() if isinstance(raw_script, str) else list(raw_script)
    cleaned: List[str] = []
    for item in items:
        if isinstance(item, dict):
            vals = [str(v).strip() for v in item.values() if v is not None and str(v).strip()]
            text = " – ".join(vals)
        else:
            text = str(item).strip() if item is not None else ""
        text = re.sub(r"^\d+[\.\)]\s*", "", text).strip()
        if text:
            cleaned.append(text)
    return cleaned


def _render_header(
    store_name: str,
    active_mode: str,
    show_fault_badge: bool = True,
    compact_title: Optional[str] = None,
) -> None:
    """상단 헤더를 렌더링한다. 매장 이름이 포함된 모드 배지를 표시한다."""
    safe_store = html.escape(store_name)
    if active_mode == "store":
        badge_html = f'<span class="mode-badge">🟢 {safe_store}</span>'
    elif active_mode == "demo":
        badge_html = f'<span class="mode-badge warn">🟡 {safe_store}</span>'
    else:
        badge_html = f'<span class="mode-badge fail">🔴 DB 실패 · {safe_store}</span>'

    fault_badge = (
        '<span class="mode-badge warn">🧪 실패 시연</span>'
        if (show_fault_badge and any_fault_active())
        else ""
    )

    cur_page = st.session_state.get("page", "home")
    with st.container(key="top_header_bar"):
        c_title, c_action = st.columns([8, 1], vertical_alignment="center")
        with c_title:
            if compact_title:
                st.markdown(
                    f'<div class="app-header compact">'
                    f'<div class="app-title">{html.escape(compact_title)}</div>'
                    f'<div class="header-badges">{badge_html}{fault_badge}</div>'
                    f"</div>",
                    unsafe_allow_html=True,
                )
            else:
                # 홈 화면은 제목 아래 매장명이 이미 표시되므로 실제 매장(store) 초록 배지는 숨김
                # (데모 모드·DB 대체·실패 시연 중일 때만 상태 알림 배지 표시)
                home_badge = "" if active_mode == "store" else badge_html
                badges_inner = f"{home_badge}{fault_badge}"
                badges_block = f'<div class="header-badges">{badges_inner}</div>' if badges_inner else ""
                st.markdown(
                    f'<div class="app-header">'
                    f'<div><div class="app-title">🍺 사장님 AI 비서실</div>'
                    f'<div class="app-store">{safe_store}</div></div>'
                    f"{badges_block}"
                    f"</div>",
                    unsafe_allow_html=True,
                )
        with c_action:
            if cur_page == "settings":
                if st.button("← 홈", key="hdr_home_btn"):
                    st.session_state["page"] = "home"
                    st.rerun()
            else:
                if st.button("⚙️", key=f"hdr_settings_btn_{cur_page}", help="설정으로 이동"):
                    st.session_state["page"] = "settings"
                    st.rerun()


# 매장 선택 상태 초기화 및 매 실행마다 모드 오버라이드 동기화
has_db_url = bool(get_secret("DATABASE_URL"))
if "store_choice" not in st.session_state:
    default_mode = "store" if (has_db_url and get_secret("DATA_MODE").lower() != "demo") else "demo"
    st.session_state["store_choice"] = default_mode
if not has_db_url:
    st.session_state["store_choice"] = "demo"

set_mode_override(st.session_state["store_choice"])

# 데이터 로드
bundle = load_dashboard_data(FAULTS["db"], st.session_state["store_choice"])
daily_df: pd.DataFrame = bundle["daily"]
purchases_df: pd.DataFrame = bundle["purchases"]
events_df: pd.DataFrame = bundle["events"]
liquor_df: pd.DataFrame = bundle["liquor"]
active_mode: str = bundle["mode"]
store_cfg = get_config()
store_name = get_store_name()
supplier_name = str(store_cfg.get("supplier") or "거래처")
page = st.session_state["page"]


# ------------------------------------------------------------------
# 페이지 1: 🏠 홈 (비서실장)
# ------------------------------------------------------------------
if page == "home":
    _render_header(store_name, active_mode, show_fault_badge=True)

    # 압축 KPI 3장 (모바일·데스크톱 모두 1줄 3열)
    kpi = _compute_kpi_summary(daily_df, purchases_df, liquor_df)

    if kpi["week_sales_man"] is not None:
        v1 = f"{kpi['week_sales_man']:,.0f}만"
        if kpi["week_chg_pct"] is not None:
            arrow = "▲" if kpi["week_chg_pct"] >= 0 else "▼"
            s1 = f"{arrow}{abs(kpi['week_chg_pct']):.1f}%"
            s1_gold = kpi["week_chg_pct"] >= 0
        else:
            s1, s1_gold = "-", False
    else:
        v1, s1, s1_gold = "-", "-", False

    if kpi["cost_30"] is not None:
        v2 = f"{kpi['cost_30']:.1f}%"
        if kpi["cost_diff_pp"] is not None:
            arrow = "▲" if kpi["cost_diff_pp"] >= 0 else "▼"
            s2 = f"{arrow}{abs(kpi['cost_diff_pp']):.1f}%p"
            s2_gold = kpi["cost_diff_pp"] > 0
        else:
            s2, s2_gold = "30일 기준", False
    else:
        v2, s2, s2_gold = "-", "-", False

    no_info = kpi["next_order"]
    v3 = "오늘" if no_info["days"] == 0 else f"D-{no_info['days']}"
    when_str = f"{weekday_ko(no_info['weekday'])}({no_info['time_label']})"
    last_str = f"지난 {kpi['last_order_man']:,.1f}만" if kpi["last_order_man"] is not None else "내역 없음"
    s3 = f"{when_str} · {last_str}"

    render_kpi_grid(
        [
            card("1주 매출", v1, sub=s1, sub_gold=s1_gold),
            card("원가율 30일", v2, sub=s2, sub_gold=s2_gold),
            card("다음 발주", v3, sub=s3),
        ]
    )

    def _set_active_quick(kind_id: str) -> None:
        st.session_state["active_quick"] = kind_id

    # 빠른 요청 2×2 (마지막 누른 버튼 강조 유지)
    quick_buttons = [
        ("order", "📦 발주 준비", f"내일 {supplier_name} 발주 준비해줘"),
        ("weekend", "🎉 주말 준비", "이번 주말 장사 준비 좀 해줘"),
        ("poster", "🖼️ 포스터", "이번 주 홍보 포스터 만들어줘"),
        ("sales", "📈 매출 점검", "매출 어때?"),
    ]
    selected_query = None
    selected_kind = None
    pending_req = st.session_state.pop("pending_quick_query", None)
    if isinstance(pending_req, tuple) and len(pending_req) == 2:
        selected_kind, selected_query = pending_req
        st.session_state["active_quick"] = selected_kind

    active_quick = st.session_state.get("active_quick")
    r1 = st.columns(2)
    r2 = st.columns(2)
    for col, (btn_id, btn_label, query_text) in zip([r1[0], r1[1], r2[0], r2[1]], quick_buttons):
        btn_type = "primary" if active_quick == btn_id else "secondary"
        if col.button(
            btn_label,
            type=btn_type,
            width="stretch",
            key=f"quick_btn_{btn_id}",
            on_click=_set_active_quick,
            args=(btn_id,),
        ):
            selected_query = query_text
            selected_kind = btn_id

    with st.expander("✏️ 직접 요청하기"):
        direct_q = st.text_input(
            "요청 내용",
            placeholder="예: 이번 주말 매출 분석하고 발주 제안해줘",
            label_visibility="collapsed",
        )
        direct_type = "primary" if active_quick == "direct" else "secondary"
        if (
            st.button(
                "실행",
                type=direct_type,
                width="stretch",
                key="quick_btn_direct",
                on_click=_set_active_quick,
                args=("direct",),
            )
            and direct_q.strip()
        ):
            selected_query = direct_q.strip()
            selected_kind = "direct"

    if selected_query:
        final_state = None
        had_fallback = False
        with st.status("비서실장이 처리 중...", expanded=True) as status:
            for event in run_office_stream(selected_query):
                kind = event[0]
                if kind == "supervisor":
                    plan, new_logs = event[1], event[2]
                    agents_chain = " → ".join(
                        AGENT_LABELS.get(t["agent"], t["agent"]) for t in plan.get("tasks", [])
                    )
                    st.write(f"📋 {agents_chain}")
                    for line in new_logs:
                        if "⚠️" in line or "🔁" in line:
                            had_fallback = True
                            st.caption(line)
                elif kind == "worker":
                    agent_name, res_dict, new_logs = event[1], event[2], event[3]
                    label = AGENT_LABELS.get(agent_name, agent_name)
                    if res_dict.get("used_fallback") or not res_dict.get("success"):
                        had_fallback = True
                        st.write(f"🔁 {label} 대체 처리")
                    else:
                        st.write(f"✅ {label}")
                    for line in new_logs:
                        if "⚠️" in line or "🔁" in line:
                            st.caption(line)
                elif kind == "reporter":
                    final_state, new_logs = event[1], event[2]
                    for line in new_logs:
                        if "⚠️" in line:
                            had_fallback = True
                            st.caption(line)
                    elapsed = final_state.get("elapsed", 0)
                    keep_open = had_fallback or any_fault_active()
                    done_label = f"⚠️ 일부 대체 처리 ({elapsed}초)" if had_fallback else f"✅ 완료 ({elapsed}초)"
                    status.update(label=done_label, state="complete", expanded=keep_open)

        if final_state:
            st.session_state["last_office_state"] = final_state
            st.session_state["last_request_kind"] = selected_kind or "direct"
            st.session_state["order_run_id"] = st.session_state.get("order_run_id", 0) + 1
            st.session_state["custom_order_items"] = []
            st.session_state.pop("blog_full", None)
            st.session_state.pop("poster_v", None)
            st.session_state.pop("promo_tab", None)
            st.session_state["last_office_log"] = list(LOG)

    # 비서실장 결과 렌더링 (통일된 카드 스타일)
    state = st.session_state.get("last_office_state")
    if state:
        parts = state.get("briefing_parts") or {}
        results = state.get("results") or {}

        # ① 경고 카드
        for alert in parts.get("alerts") or []:
            is_fail = "실패" in alert or "🔴" in alert
            render_alert_card(str(alert).replace("~", "～"), is_fail=is_fail)

        # ② 요약 카드
        summary_text = (parts.get("summary") or "").strip()
        if summary_text:
            summary_html = "<br>".join(_html_safe(ln) for ln in summary_text.splitlines() if ln.strip())
            render_section_card("요약", f'<div style="line-height:1.6;">{summary_html}</div>', tone="gold")

        # ③ 📦 발주 제안 + 재고 체크 + 최종 주문표 (주말 준비는 요약 카드 1개 + 포스터 버튼만)
        is_weekend_summary = st.session_state.get("last_request_kind") == "weekend"
        order_table = parts.get("order_table")
        order_meta = parts.get("order_meta")
        if order_table is not None and order_meta is not None and is_weekend_summary:
            tc = order_meta.get("total_cost")
            tc_display = f"{tc:,}원" if tc is not None else "-"
            top3 = " · ".join(f"{r['품목']} ×{r['수량']}" for r in order_table[:3])
            extra_cnt = f" 외 {len(order_table) - 3}건" if len(order_table) > 3 else ""
            render_section_card(
                "📦 발주 요약",
                f'<div class="ao-card-value">{tc_display}</div>'
                f'<div style="margin-top:6px;font-size:14px;color:#1B2A41;">{html.escape(top3 + extra_cnt)}</div>'
                f'<div class="ao-card-sub" style="margin-top:8px;">자세히는 📦 발주 준비에서 재고 체크와 발주 문자를 확인하세요.</div>',
            )
            if "image" not in results:
                if st.button("🖼️ 포스터 만들기", key="weekend_make_poster_btn", width="stretch"):
                    st.session_state["pending_quick_query"] = ("poster", "이번 주 홍보 포스터 만들어줘")
                    st.rerun()
        elif order_table is not None and order_meta is not None:
            run_id = st.session_state.get("order_run_id", 0)
            odata_raw = (results.get("order") or {}).get("data") or {}
            raw_order_items = (odata_raw.get("plan") or {}).get("items") or []
            if not raw_order_items:
                raw_order_items = [
                    {
                        "item": r["품목"],
                        "unit": r["단위"],
                        "qty": int(r["수량"]),
                        "final_qty": int(r["수량"]),
                        "unit_price": r.get("단가"),
                        "max_qty": 0,
                    }
                    for r in order_table
                ]
            infrequent_items = odata_raw.get("infrequent_items") or []

            tc = order_meta.get("total_cost")
            avg = order_meta.get("recent_weekly_avg")
            sub_diff = ""
            if tc is not None and avg and avg > 0:
                pct = round((tc / avg - 1.0) * 100)
                if pct >= 0:
                    sub_diff = f'<div class="ao-card-sub gold-text">평소보다 ▲ {pct}% (최근 8회 평균 {avg:,}원)</div>'
                else:
                    sub_diff = f'<div class="ao-card-sub">평소보다 ▼ {abs(pct)}% (최근 8회 평균 {avg:,}원)</div>'

            last_order = order_meta.get("last_order")
            lo_html = ""
            if isinstance(last_order, dict) and last_order.get("items"):
                lo_html = (
                    f'<div class="ao-card-sub">지난 발주 ({html.escape(str(last_order.get("date")))}) '
                    f'{int(last_order.get("total", 0)) / 10000:,.1f}만원</div>'
                )

            tc_display = f"{tc:,}원" if tc is not None else "-"

            target_ord = odata_raw.get("target_order") or next_order(today=today_kst(), cfg=store_cfg)
            deliv_ko = weekday_ko(int(target_ord.get("delivery_weekday", 3)))

            stock_choices = {}
            with st.container(key="order_card"):
                st.markdown(
                    f'<div class="ao-card-title">📦 발주 제안 · 재고 체크</div>'
                    f'<div class="ao-card-value">{tc_display}</div>'
                    f"{sub_diff}{lo_html}",
                    unsafe_allow_html=True,
                )
                if odata_raw.get("trend_note"):
                    st.caption(f"📈 {_md_safe(odata_raw['trend_note'])}")
                st.caption(f"다음 입고({deliv_ko})까지 재고가 어떤가요?")

                for idx, it in enumerate(raw_order_items):
                    iname = str(it.get("item", ""))
                    iunit = str(it.get("unit", ""))
                    iqty = int(it.get("final_qty", it.get("qty", 0)))
                    st.markdown(
                        f'<div class="order-item-row">'
                        f'<span class="order-item-name">{html.escape(iname)} '
                        f'<span class="order-item-unit">{html.escape(iunit)}</span></span>'
                        f'<span class="order-item-qty">제안 ×{iqty}</span>'
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                    wkey = f"stock_{run_id}_{idx}"
                    if hasattr(st, "segmented_control"):
                        picked = st.segmented_control(
                            f"{iname} 재고",
                            options=list(STOCK_OPTIONS),
                            default="보통",
                            key=wkey,
                            label_visibility="collapsed",
                        )
                    else:
                        picked = st.radio(
                            f"{iname} 재고",
                            options=list(STOCK_OPTIONS),
                            index=0,
                            horizontal=True,
                            key=wkey,
                            label_visibility="collapsed",
                        )
                    stock_choices[iname] = picked or "보통"

                extra_selected: List[dict] = []
                with st.expander("➕ 가끔 주문하는 품목"):
                    if infrequent_items:
                        for idx, inf in enumerate(infrequent_items):
                            ow = f" · {inf['ordered_weeks']}" if inf.get("ordered_weeks") else ""
                            lbl = f"{inf['item']} ({inf['unit']}){ow}"
                            chk = st.checkbox(lbl, key=f"extra_chk_{run_id}_{idx}")
                            if chk:
                                max_v = max(int(inf.get("max_qty") or 20), 1)
                                def_v = min(max(int(inf.get("typical_low") or 1), 1), max_v)
                                eqty = st.number_input(
                                    f"{inf['item']} 수량",
                                    min_value=1,
                                    max_value=max_v,
                                    value=def_v,
                                    step=1,
                                    key=f"extra_qty_{run_id}_{idx}",
                                )
                                extra_selected.append(
                                    {
                                        "item": inf["item"],
                                        "unit": inf["unit"],
                                        "qty": int(eqty),
                                        "unit_price": inf.get("unit_price"),
                                    }
                                )
                    else:
                        st.caption("제외된 저빈도 품목이 없습니다.")

                with st.expander("✏️ 직접 추가"):
                    c_name, c_qty = st.columns([3, 1])
                    new_item_name = c_name.text_input(
                        "품목명",
                        placeholder="예: 나모나키 메이슈 4L",
                        key=f"custom_name_{run_id}",
                        label_visibility="collapsed",
                    )
                    new_item_qty = c_qty.number_input(
                        "수량",
                        min_value=1,
                        max_value=99,
                        value=1,
                        step=1,
                        key=f"custom_qty_{run_id}",
                        label_visibility="collapsed",
                    )
                    if st.button("목록에 추가", key=f"custom_add_{run_id}", width="stretch"):
                        cleaned_name = new_item_name.strip()
                        if cleaned_name:
                            cur_custom = list(st.session_state.get("custom_order_items") or [])
                            cur_custom.append({"item": cleaned_name, "qty": int(new_item_qty), "unit": ""})
                            st.session_state["custom_order_items"] = cur_custom
                            st.rerun()

                    custom_items = list(st.session_state.get("custom_order_items") or [])
                    if custom_items:
                        for cidx, ci in enumerate(custom_items):
                            rc1, rc2 = st.columns([4, 1])
                            rc1.write(f"- {_md_safe(ci['item'])} ×{ci['qty']} *(단가 미확인)*")
                            if rc2.button("삭제", key=f"custom_del_{run_id}_{cidx}"):
                                custom_items.pop(cidx)
                                st.session_state["custom_order_items"] = custom_items
                                st.rerun()

            if order_meta.get("cost_warning"):
                render_alert_card(f"⚠️ 총액 주의: {order_meta['cost_warning']}", is_fail=False)

            # 최종 주문표 계산 및 렌더링
            stocked_items = apply_stock(raw_order_items, stock_choices)
            custom_items = list(st.session_state.get("custom_order_items") or [])
            final_order = build_final_order(stocked_items, extra_selected, custom_items)

            with st.container(key="final_order_card"):
                final_tc = final_order["total_cost"]
                unpriced_cnt = final_order["unpriced_count"]
                unpriced_html = (
                    f'<div class="ao-card-sub gold-text">단가 미확인 {unpriced_cnt}건은 총액에서 제외</div>'
                    if unpriced_cnt > 0
                    else ""
                )
                changed_html = ""
                if final_order["changed_lines"]:
                    c_lis = "".join(f"<li>• {_html_safe(line)}</li>" for line in final_order["changed_lines"])
                    changed_html = f'<ul class="order-changed-list">{c_lis}</ul>'

                if final_order["final_items"]:
                    f_lis = "".join(
                        f'<li><span>{html.escape(str(r["item"]))} {html.escape(str(r.get("unit", "")))}</span>'
                        f'<span class="order-qty">×{r["qty"]}</span></li>'
                        for r in final_order["final_items"]
                    )
                    final_list_html = f'<ul class="order-list">{f_lis}</ul>'
                else:
                    final_list_html = '<div class="ao-card-sub">주문할 품목이 없습니다.</div>'

                st.markdown(
                    f'<div class="ao-card-title">🧾 최종 주문표</div>'
                    f'<div class="ao-card-value">{final_tc:,}원</div>'
                    f"{unpriced_html}"
                    f"{changed_html}"
                    f"{final_list_html}",
                    unsafe_allow_html=True,
                )

                sms_text = format_order_sms(
                    final_order["final_items"],
                    cfg=store_cfg,
                    today=today_kst(),
                    target_order=target_ord,
                )
                st.caption(f"📲 {supplier_name} 발주 문자 (복사해서 보내세요)")
                st.code(sms_text, language=None, wrap_lines=True)

                csv_df = pd.DataFrame(final_order["comparison_rows"])
                csv_bytes = csv_df.to_csv(index=False).encode("utf-8-sig")
                st.download_button(
                    "⬇️ 발주 비교 CSV 내려받기",
                    data=csv_bytes,
                    file_name=f"order_compare_{today_kst().strftime('%Y%m%d')}.csv",
                    mime="text/csv",
                    width="stretch",
                    key=f"dl_order_csv_{run_id}",
                )

        # ④ 🖼️ 포스터 카드 (+ 저장 버튼)
        if "image" in results:
            img_data = results["image"].get("data") or {}
            img_url = img_data.get("url")
            img_path = Path(str(img_url)) if img_url else None
            if img_url and (str(img_url).startswith("http") or (img_path and img_path.is_file())):
                with st.container(key="poster_card"):
                    st.markdown('<div class="ao-card-title">🖼️ 포스터</div>', unsafe_allow_html=True)
                    st.image(str(img_url), width="stretch")
                    if img_path and img_path.is_file():
                        st.download_button(
                            "⬇️ 포스터 저장",
                            data=img_path.read_bytes(),
                            file_name=f"poster_{today_kst().strftime('%Y%m%d')}.png",
                            mime="image/png",
                            width="stretch",
                        )
            else:
                render_alert_card("캔바·미리캔버스 등에서 아래 설명으로 직접 만들 수 있어요", is_fail=False)
                st.code(img_data.get("prompt", ""), language=None, wrap_lines=True)

        # ④-2 📱 세로 포스터 (버튼 눌렀을 때만 생성)
        if "content" in results:
            scene = ((results["content"].get("data") or {}).get("image_prompt") or "").strip()
            if st.button("📱 세로 포스터 만들기", key="btn_poster_v", width="stretch"):
                with st.spinner("세로 포스터를 그리는 중이에요 (20~40초)"):
                    res = safe_execute(
                        "image",
                        image_agent,
                        {"image_prompt": scene, "size": "1024x1536"},
                        retries=2,
                        fallback=image_fallback,
                    )
                st.session_state["poster_v"] = res.model_dump()

            pv = st.session_state.get("poster_v")
            if pv:
                pv_data = pv.get("data") or {}
                pv_url = pv_data.get("url")
                pv_path = Path(str(pv_url)) if pv_url else None
                if pv_url and (str(pv_url).startswith("http") or (pv_path and pv_path.is_file())):
                    with st.container(key="poster_v_card"):
                        st.markdown('<div class="ao-card-title">📱 세로 포스터</div>', unsafe_allow_html=True)
                        st.image(str(pv_url), width="stretch")
                        if pv_path and pv_path.is_file():
                            st.download_button(
                                "⬇️ 세로 포스터 저장",
                                data=pv_path.read_bytes(),
                                file_name=f"poster_vertical_{today_kst().strftime('%Y%m%d')}.png",
                                mime="image/png",
                                width="stretch",
                                key="dl_poster_v",
                            )
                else:
                    render_alert_card("세로 포스터를 만들지 못했어요. 잠시 후 다시 눌러 주세요.", is_fail=True)

        # ⑤ ✍️ 홍보 콘텐츠 카드 (인스타 / 블로그 / 쇼츠 선택 유지 + 줄바꿈 복사 박스)
        if "content" in results:
            cdata = results["content"].get("data") or {}
            if cdata:
                with st.container(key="promo_card"):
                    st.markdown('<div class="ao-card-title">✍️ 홍보 콘텐츠</div>', unsafe_allow_html=True)
                    promo_tab = (
                        st.segmented_control(
                            "홍보 종류",
                            ["인스타", "블로그", "쇼츠"],
                            default="인스타",
                            key="promo_tab",
                            label_visibility="collapsed",
                            width="stretch",
                        )
                        or "인스타"
                    )

                    if promo_tab == "인스타":
                        insta_text = (cdata.get("instagram") or "").strip()
                        if insta_text:
                            st.write(_md_safe(insta_text))
                            st.caption("복사하기")
                            st.code(insta_text, language=None, wrap_lines=True)
                        else:
                            st.caption("인스타그램 문구가 없습니다.")

                    elif promo_tab == "블로그":
                        blog_title = (cdata.get("blog_title") or "").strip()
                        blog_intro = (cdata.get("blog_intro") or "").strip()
                        if blog_title:
                            st.markdown(f"**{_md_safe(blog_title)}**")
                        if blog_intro:
                            st.write(_md_safe(blog_intro))
                        blog_copy = "\n\n".join(x for x in (blog_title, blog_intro) if x)
                        if blog_copy:
                            st.caption("복사하기")
                            st.code(blog_copy, language=None, wrap_lines=True)
                        else:
                            st.caption("블로그 문구가 없습니다.")

                        if st.button("📝 본문 전체 쓰기", key="btn_blog_full", width="stretch"):
                            with st.spinner("블로그 본문을 쓰는 중이에요 (10~20초)"):
                                res = safe_execute(
                                    "content",
                                    blog_full_agent,
                                    {
                                        "blog_title": blog_title,
                                        "blog_intro": blog_intro,
                                        "featured_menus": cdata.get("featured_menus") or [],
                                        "instagram": cdata.get("instagram") or "",
                                    },
                                    retries=2,
                                    fallback=blog_full_fallback,
                                )
                            st.session_state["blog_full"] = res.model_dump()

                        bf = st.session_state.get("blog_full")
                        if bf:
                            bf_data = bf.get("data") or {}
                            paras = bf_data.get("paragraphs") or []
                            tags = bf_data.get("tags") or []
                            st.divider()
                            for p in paras:
                                st.write(_md_safe(p))
                            if tags:
                                st.caption(" ".join(f"#{t}" for t in tags))
                            full_copy = "\n\n".join([blog_title] + paras) if blog_title else "\n\n".join(paras)
                            if tags:
                                full_copy += "\n\n" + " ".join(f"#{t}" for t in tags)
                            st.caption("본문 전체 복사하기")
                            st.code(full_copy, language=None, wrap_lines=True)
                            for w in bf_data.get("warnings") or []:
                                render_alert_card(f"⚠️ {str(w).replace('~', '～')}", is_fail=not bf.get("success", True))

                    else:
                        shorts_lines = _format_shorts_lines(cdata.get("shorts_script"))
                        if shorts_lines:
                            for idx, line in enumerate(shorts_lines, start=1):
                                st.write(f"{idx}. {_md_safe(line)}")
                            shorts_copy = "\n".join(f"{idx}. {line}" for idx, line in enumerate(shorts_lines, 1))
                            st.caption("복사하기")
                            st.code(shorts_copy, language=None, wrap_lines=True)
                        else:
                            st.caption("쇼츠 대본이 없습니다.")

            for w in cdata.get("warnings") or []:
                render_alert_card(f"⚠️ {str(w).replace('~', '～')}", is_fail=False)

        # ⑥ ✅ 할 일 카드 (다른 결과 카드와 동일한 모양)
        checklist = parts.get("checklist") or []
        if checklist:
            with st.container(key="todo_card"):
                st.markdown('<div class="ao-card-title">✅ 할 일</div>', unsafe_allow_html=True)
                for idx, item_text in enumerate(checklist):
                    st.checkbox(item_text, key=f"todo_{idx}_{abs(hash(item_text))}")

        # ⑦ 🔍 자세히 보기
        with st.expander("🔍 자세히 보기"):
            plan = state.get("plan") or {}
            if plan.get("reasoning"):
                st.markdown(f"**계획 근거:** {_md_safe(plan['reasoning'])}")

            status_chips = []
            for aname, ares in results.items():
                lbl = AGENT_LABELS.get(aname, aname)
                icon = "🔁" if ares.get("used_fallback") else ("✅" if ares.get("success") else "❌")
                status_chips.append(f"{icon} {lbl}")
            chips(status_chips)

            if "order" in results and results["order"].get("data"):
                odata = results["order"]["data"]
                if odata.get("trend_note"):
                    st.caption(f"📈 추세 보정: {_md_safe(odata['trend_note'])}")
                oitems = (odata.get("plan") or {}).get("items") or []
                if oitems:
                    st.markdown("**발주 상세 근거**")
                    df_o = pd.DataFrame(oitems).rename(
                        columns={
                            "item": "품목",
                            "base_qty": "기준",
                            "adjust": "보정",
                            "final_qty": "확정",
                            "qty": "수량",
                            "unit": "단위",
                            "unit_price": "단가",
                            "cost": "금액",
                            "reason": "이유",
                        }
                    )
                    cols = [
                        c
                        for c in ["품목", "기준", "보정", "확정", "단위", "단가", "금액", "이유"]
                        if c in df_o.columns
                    ]
                    if "확정" not in cols and "수량" in df_o.columns:
                        cols.insert(1, "수량")
                    st.dataframe(df_o[cols], hide_index=True, width="stretch")
                if odata.get("missing_frequent_items"):
                    st.caption(f"자주 주문 품목 누락 확인: {', '.join(odata['missing_frequent_items'])}")
                adjusted = odata.get("adjusted_items") or odata.get("adjustments") or []
                if adjusted:
                    st.markdown("**발주 검증 제외·조정 내역**")
                    for adj in adjusted:
                        st.write(f"- {_md_safe(adj)}")

            if "sales" in results and results["sales"].get("data"):
                insight = results["sales"]["data"].get("insight")
                if insight:
                    st.markdown("**매출 분석**")
                    st.write(_md_safe(insight))

            if "image" in results and results["image"].get("success"):
                img_prompt = (results["image"].get("data") or {}).get("prompt")
                if img_prompt:
                    st.markdown("**사용한 이미지 프롬프트**")
                    st.code(img_prompt, language=None, wrap_lines=True)

            ev_list = parts.get("events") or []
            if ev_list:
                st.markdown("**다가오는 매장 사정**")
                for ev in ev_list[:5]:
                    st.write(f"- {ev['start_date']} ~ {ev['end_date']}: {ev['title']} (영향: {ev['impact']})")

            logs = st.session_state.get("last_office_log") or []
            st.markdown(f"**실행 로그** (소요 시간: {state.get('elapsed', 0)}초)")
            st.code("\n".join(logs) if logs else "로그 없음", language=None)


# ------------------------------------------------------------------
# 페이지 2: 💬 손님 응대
# ------------------------------------------------------------------
elif page == "customer":
    _render_header(store_name, active_mode, show_fault_badge=True, compact_title="💬 손님 응대")

    example_qs = [
        "월요일에도 영업해요?",
        "IPA 있어요?",
        "단체 20명 예약 돼요?",
    ]
    picked_q = None
    c_row1 = st.columns(2)
    if c_row1[0].button(example_qs[0], width="stretch"):
        picked_q = example_qs[0]
    if c_row1[1].button(example_qs[1], width="stretch"):
        picked_q = example_qs[1]
    if st.button(example_qs[2], width="stretch"):
        picked_q = example_qs[2]

    custom_q = st.text_input("손님 질문", placeholder="예: 주차 가능해요? / Do you have draft beer?")
    if st.button("답변 만들기", type="primary", width="stretch") and custom_q.strip():
        picked_q = custom_q.strip()

    if picked_q:
        with st.spinner("답변을 준비 중입니다..."):
            res = run_agent("customer", {"task": picked_q, "question": picked_q})
        st.session_state["last_customer_q"] = picked_q
        st.session_state["last_customer_res"] = res.model_dump()

    last_res = st.session_state.get("last_customer_res")
    if last_res:
        answer_text = (last_res.get("data") or {}).get("answer", "")
        q_asked = st.session_state.get("last_customer_q", "")
        ans_html = "<br>".join(_html_safe(ln) for ln in answer_text.splitlines())
        render_section_card(
            f"💬 추천 답변 ({q_asked})",
            f'<div style="font-size:16px;line-height:1.65;color:#1B2A41;">{ans_html}</div>',
            tone="gold",
        )
        st.caption("문자·카톡 복사")
        st.code(answer_text, language=None, wrap_lines=True)
        if last_res.get("used_fallback"):
            render_alert_card(f"🔁 폴백 답변: {last_res.get('message', '')}", is_fail=False)


# ------------------------------------------------------------------
# 페이지 3: 📈 매출 차트
# ------------------------------------------------------------------
elif page == "sales":
    _render_header(store_name, active_mode, show_fault_badge=True, compact_title="📈 매출 차트")

    if daily_df.empty:
        st.info("표시할 매출 데이터가 없습니다.")
    else:
        period = st.radio(
            "기간",
            ["3개월", "6개월", "1년", "전체"],
            index=1,
            horizontal=True,
            label_visibility="collapsed",
        )

        chart_df = daily_df.sort_values("date").copy()
        chart_df["일 매출"] = chart_df["sales"] / 10000.0
        for n in (5, 20, 60, 120):
            chart_df[f"{n}일선"] = chart_df["일 매출"].rolling(n).mean()

        max_dt = chart_df["date"].max()
        days_map = {"3개월": 90, "6개월": 180, "1년": 365, "전체": None}
        span_days = days_map[period]
        if span_days is not None:
            min_dt = max_dt - pd.Timedelta(days=int(span_days))
            view_df = chart_df[chart_df["date"] >= min_dt].copy()
        else:
            min_dt = chart_df["date"].min()
            view_df = chart_df.copy()

        series_cols = ["일 매출", "5일선", "20일선", "60일선", "120일선"]
        melted = view_df.melt(
            id_vars=["date"],
            value_vars=series_cols,
            var_name="구분",
            value_name="매출(만원)",
        ).dropna(subset=["매출(만원)"])

        color_scale = alt.Scale(
            domain=series_cols,
            range=["#D9D2C5", "#B8892F", "#1B2A41", "#3A7D7C", "#A89F91"],
        )
        stroke_scale = alt.Scale(
            domain=series_cols,
            range=[1.2, 1.8, 2.1, 2.0, 1.9],
        )

        line_chart = (
            alt.Chart(melted)
            .mark_line()
            .encode(
                x=alt.X("date:T", title="날짜", axis=alt.Axis(format="%-m/%-d")),
                y=alt.Y("매출(만원):Q", title="매출(만원)"),
                color=alt.Color(
                    "구분:N",
                    scale=color_scale,
                    legend=alt.Legend(orient="bottom", title=None, columns=3),
                ),
                strokeWidth=alt.StrokeWidth("구분:N", scale=stroke_scale, legend=None),
                tooltip=[
                    alt.Tooltip("date:T", title="날짜", format="%Y-%m-%d"),
                    alt.Tooltip("구분:N", title="항목"),
                    alt.Tooltip("매출(만원):Q", title="매출(만원)", format=",.1f"),
                ],
            )
            .properties(height=260)
        )

        layers = []
        if not events_df.empty:
            ev_rows = []
            for _, row in events_df.iterrows():
                sd = pd.Timestamp(row["start_date"])
                ed = pd.Timestamp(row["end_date"]) + pd.Timedelta(days=1)
                if ed >= min_dt and sd <= max_dt:
                    ev_rows.append(
                        {
                            "start": max(sd, min_dt),
                            "end": min(ed, max_dt + pd.Timedelta(days=1)),
                            "title": str(row["title"]),
                        }
                    )
            if ev_rows:
                ev_shade_df = pd.DataFrame(ev_rows)
                shade_layer = (
                    alt.Chart(ev_shade_df)
                    .mark_rect(color="#1B2A41", opacity=0.06)
                    .encode(
                        x="start:T",
                        x2="end:T",
                        tooltip=[
                            alt.Tooltip("title:N", title="매장 사정"),
                            alt.Tooltip("start:T", title="시작", format="%Y-%m-%d"),
                            alt.Tooltip("end:T", title="종료", format="%Y-%m-%d"),
                        ],
                    )
                )
                layers.append(shade_layer)

        layers.append(line_chart)
        st.altair_chart(alt.layer(*layers).interactive(), width="stretch")

        with st.expander("자세히 보기 (월별 순매출)"):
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
                width="stretch",
            )


# ------------------------------------------------------------------
# 페이지 4: ⚙️ 설정 (사이드바 대체)
# ------------------------------------------------------------------
elif page == "settings":
    _render_header(store_name, active_mode, show_fault_badge=False, compact_title="⚙️ 설정")

    # 매장 선택 (설맥 실제 데이터 ↔ 한마당 숯불갈비 데모)
    with st.container(key="settings_info"):
        st.markdown('<div class="ao-card-title">🏪 매장 선택</div>', unsafe_allow_html=True)
        store_opt_real = "설맥 가평현리점 (실제 데이터)"
        store_opt_demo = "한마당 숯불갈비 (데모)"
        if has_db_url:
            cur_idx = 0 if st.session_state["store_choice"] == "store" else 1
            picked_label = st.radio(
                "매장 선택",
                [store_opt_real, store_opt_demo],
                index=cur_idx,
                key="store_choice_radio",
                label_visibility="collapsed",
            )
            new_mode = "store" if picked_label == store_opt_real else "demo"
            if new_mode != st.session_state["store_choice"]:
                st.session_state["store_choice"] = new_mode
                set_mode_override(new_mode)
                st.cache_data.clear()
                for k in (
                    "last_office_state",
                    "last_office_log",
                    "last_request_kind",
                    "active_quick",
                    "custom_order_items",
                    "blog_full",
                    "poster_v",
                    "promo_tab",
                    "last_customer_q",
                    "last_customer_res",
                ):
                    st.session_state.pop(k, None)
                st.session_state["page"] = "home"
                st.rerun()
        else:
            st.caption("실제 매장 DB(DATABASE_URL)가 없어 데모 매장만 선택할 수 있습니다.")
            st.radio(
                "매장 선택",
                [store_opt_demo],
                index=0,
                disabled=True,
                label_visibility="collapsed",
            )

    mode_desc = {
        "store": "매장닥터 Supabase DB (읽기 전용 view 연결)",
        "demo": "데모 매장(한마당 숯불갈비) 시뮬레이션 데이터",
        "demo(대체)": "매장 DB 연결 실패로 데모 데이터 자동 대체 중",
    }.get(active_mode, active_mode)
    render_section_card(
        "현재 데이터 모드",
        f'<div style="font-size:17px;font-weight:700;">{html.escape(active_mode)}</div>'
        f'<div class="ao-card-sub">{html.escape(mode_desc)}</div>',
    )

    with st.container(key="settings_faults"):
        st.markdown('<div class="ao-card-title">🧪 실패 시연 스위치</div>', unsafe_allow_html=True)
        f_image = st.checkbox("이미지 모델 고장 (400 에러 → 폴백)", value=FAULTS["image"], key="fault_image")
        f_sup = st.checkbox("비서실장 계획 고장 (규칙 기반 폴백)", value=FAULTS["supervisor"], key="fault_supervisor")
        f_weather = st.checkbox("날씨 API 고장 (평년 기온 대체)", value=FAULTS["weather"], key="fault_weather")
        f_db = st.checkbox("매장 DB 고장 (데모 데이터 대체)", value=FAULTS["db"], key="fault_db")

        prev_db = st.session_state.get("prev_fault_db", FAULTS["db"])
        FAULTS["image"] = f_image
        FAULTS["supervisor"] = f_sup
        FAULTS["weather"] = f_weather
        FAULTS["db"] = f_db
        if f_db != prev_db:
            st.session_state["prev_fault_db"] = f_db
            clear_cache()
            st.cache_data.clear()
            st.rerun()

    agent_lines = "".join(
        f'<li><span><strong>{html.escape(AGENT_LABELS.get(k, k))}</strong> '
        f'<span style="color:#6B7280;font-size:12px;">({html.escape(k)})</span></span>'
        f'<span style="color:#6B7280;font-size:13px;">{html.escape(v["desc"])}</span></li>'
        for k, v in REGISTRY.items()
    )
    render_section_card("전문 에이전트 목록", f'<ul class="order-list">{agent_lines}</ul>')

    history_label = html.escape(str(store_cfg.get("order_history_label") or "거래처 발주"))
    render_section_card(
        "버전 및 데이터 기준",
        '<div style="font-size:13px;line-height:1.65;color:#6B7280;">'
        "• 사장님 AI 비서실 v1.0 (Supervisor + LangGraph 멀티에이전트)<br>"
        "• 순매출 기준: 부가세 제외 일별 매출 / 원가율: 달력 기준 최근 30일 재료비 ÷ 순매출<br>"
        f"• 발주 비교 기준: {history_label} 최근 8회 평균 (부가세 포함, 보증금 제외)"
        "</div>",
    )


# ------------------------------------------------------------------
# 하단 고정 네비게이션 바 (🏠 홈 / 💬 손님 / 📈 매출 / ⚙️ 설정)
# ------------------------------------------------------------------
with st.container(key="bottom_nav"):
    nav_cols = st.columns(4)
    nav_items = [
        ("home", "🏠\n홈"),
        ("customer", "💬\n손님"),
        ("sales", "📈\n매출"),
        ("settings", "⚙️\n설정"),
    ]
    for col, (target_page, label) in zip(nav_cols, nav_items):
        btn_type = "primary" if page == target_page else "secondary"
        if col.button(label, key=f"nav_{target_page}", type=btn_type, width="stretch"):
            if page != target_page:
                st.session_state["page"] = target_page
                st.rerun()
