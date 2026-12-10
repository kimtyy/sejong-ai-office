"""
사장님 AI 비서실 전용 모바일 우선 UI 스타일 및 카드 컴포넌트 모듈.
아이보리(#FAF7F2)·네이비(#1B2A41)·골드(#B8892F) 팔레트, Pretendard 글꼴,
모바일 3열 압축 KPI, 통일된 카드 스타일, 하단 고정 네비게이션 CSS를 제공한다.
"""

from __future__ import annotations

import html
from typing import Iterable, List, Optional

import streamlit as st


def apply_style() -> None:
    """전역 CSS(Pretendard, 아이보리/네이비/골드 테마, 모바일 최적화, 하단 고정 메뉴)를 주입한다."""
    st.markdown(
        """
        <style>
        @import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard/dist/web/static/pretendard.css');

        :root {
            --bg-ivory: #FAF7F2;
            --card-white: #FFFFFF;
            --navy: #1B2A41;
            --muted: #6B7280;
            --gold: #B8892F;
            --warn-bg: #FBF3E2;
            --fail-bg: #FBECEC;
            --fail-border: #D9534F;
            --shadow: 0 2px 12px rgba(27, 42, 65, 0.06);
        }

        html, body, [class*="css"], .stApp {
            font-family: 'Pretendard', -apple-system, BlinkMacSystemFont, 'Malgun Gothic', sans-serif !important;
            background-color: var(--bg-ivory) !important;
            color: var(--navy) !important;
            font-size: 15px;
        }

        /* 앱처럼 보이도록 기본 헤더·메뉴·Deploy·푸터·사이드바 열기 버튼(») 숨김 */
        #MainMenu { display: none !important; }
        footer { display: none !important; }
        [data-testid="stHeader"],
        [data-testid="stDecoration"],
        [data-testid="stToolbar"] {
            display: none !important;
            height: 0 !important;
            min-height: 0 !important;
        }
        [data-testid="stDeployButton"], .stAppDeployButton { display: none !important; }
        [data-testid="collapsedControl"], [data-testid="stSidebarCollapsedControl"] { display: none !important; }

        /* 제목 위 보이지 않는 <style> 주입·높이 0 iframe 컨테이너와 세로 gap 제거 */
        [data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] style),
        [data-testid="stElementContainer"]:has(iframe[height="0"]) {
            display: none !important;
            margin: 0 !important;
            padding: 0 !important;
        }

        /* 상단 여백 축소: Streamlit 메인 컨테이너 기본 padding-top 제거 (~12px 유지) */
        [data-testid="stAppViewContainer"], .stMain {
            padding-top: 0 !important;
            margin-top: 0 !important;
        }
        [data-testid="stMainBlockContainer"], .stMainBlockContainer {
            padding-top: 12px !important;
            margin-top: 0 !important;
        }

        /* 데스크톱 본문 최대 폭 720px 가운데 정렬 + 상단 여백 12px + 하단 고정 메뉴 여백(90px+) */
        .block-container {
            max-width: 720px !important;
            padding-top: 12px !important;
            padding-bottom: 96px !important;
            padding-left: 1.2rem !important;
            padding-right: 1.2rem !important;
            margin: 0 auto !important;
        }

        /* 상단 헤더 바 (좌 제목 / 우 작은 ⚙️ 또는 ← 홈 버튼 — 모바일 1줄 유지) */
        .st-key-top_header_bar {
            margin-bottom: 10px !important;
        }
        .st-key-top_header_bar [data-testid="stHorizontalBlock"] {
            flex-wrap: nowrap !important;
            align-items: center !important;
            gap: 8px !important;
        }
        .st-key-top_header_bar [data-testid="stColumn"]:first-child {
            flex: 1 1 auto !important;
            min-width: 0 !important;
            width: auto !important;
        }
        .st-key-top_header_bar [data-testid="stColumn"]:last-child {
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 40px !important;
        }
        .st-key-top_header_bar .app-header {
            margin-bottom: 0 !important;
        }
        .st-key-top_header_bar .stButton > button {
            min-width: 40px !important;
            width: auto !important;
            height: 36px !important;
            padding: 0 10px !important;
            font-size: 14px !important;
            line-height: 1 !important;
            white-space: nowrap !important;
            border-radius: 10px !important;
        }

        /* 상단 헤더 (데스크톱: 좌 제목 / 우 배지) */
        .app-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 8px;
            margin-bottom: 14px;
        }
        .app-title {
            font-size: 22px;
            font-weight: 800;
            color: var(--navy);
            letter-spacing: -0.02em;
            margin: 0;
            line-height: 1.25;
        }
        .app-store {
            font-size: 13px;
            color: var(--muted);
            margin-top: 2px;
        }
        .header-badges {
            display: flex;
            gap: 6px;
            flex-wrap: wrap;
            align-items: center;
        }
        /* 홈 외 서브페이지(손님·매출·설정) 한 줄 컴팩트 헤더 */
        .app-header.compact {
            flex-direction: row !important;
            align-items: center !important;
            justify-content: space-between !important;
            margin-bottom: 10px !important;
        }
        .app-header.compact .app-title {
            font-size: 18px !important;
        }
        .app-header.compact .mode-badge {
            font-size: 11px !important;
            padding: 3px 8px !important;
        }
        .mode-badge {
            display: inline-flex;
            align-items: center;
            gap: 4px;
            padding: 4px 10px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 600;
            background: #FFFFFF;
            border: 1px solid rgba(27, 42, 65, 0.12);
            color: var(--navy);
            box-shadow: 0 1px 4px rgba(27, 42, 65, 0.05);
        }
        .mode-badge.fail {
            background: var(--fail-bg);
            border-color: var(--fail-border);
            color: #991B1B;
        }
        .mode-badge.warn {
            background: var(--warn-bg);
            border-color: var(--gold);
            color: #7C5817;
        }

        /* 공통 카드 */
        .ao-card {
            background: var(--card-white);
            border-radius: 16px;
            box-shadow: var(--shadow);
            padding: 16px 20px;
            margin-bottom: 12px;
            border: 1px solid rgba(27, 42, 65, 0.06);
        }
        .ao-card.gold {
            border-left: 4px solid var(--gold);
        }
        .ao-card.warn {
            background: var(--warn-bg);
            border: 1px solid var(--gold);
            color: #6B4A10;
        }
        .ao-card.fail {
            background: var(--fail-bg);
            border: 1px solid var(--fail-border);
            color: #8B1D1D;
        }
        .ao-card-title {
            font-size: 13px;
            font-weight: 600;
            color: var(--muted);
            margin-bottom: 6px;
        }
        .ao-card-value {
            font-size: 28px;
            font-weight: 800;
            color: var(--navy);
            line-height: 1.2;
            letter-spacing: -0.02em;
        }
        .ao-card-sub {
            font-size: 13px;
            color: var(--muted);
            margin-top: 6px;
        }
        .ao-card-sub.gold-text {
            color: var(--gold);
            font-weight: 600;
        }

        /* Streamlit 컨테이너를 카드처럼 통일 (.st-key-todo_card 등) */
        .st-key-todo_card,
        .st-key-poster_card,
        .st-key-promo_card,
        .st-key-settings_faults,
        .st-key-settings_info {
            background: var(--card-white);
            border-radius: 16px;
            box-shadow: var(--shadow);
            padding: 16px 20px;
            margin-bottom: 12px;
            border: 1px solid rgba(27, 42, 65, 0.06);
        }

        /* 복사 박스(st.code)가 360px 모바일에서도 가로로 잘리지 않고 자동 줄바꿈되도록 처리 */
        [data-testid="stCodeBlock"] pre,
        [data-testid="stCodeBlock"] code,
        .stCode pre,
        .stCode code {
            white-space: pre-wrap !important;
            word-break: break-word !important;
            overflow-wrap: anywhere !important;
        }

        /* 홍보 카드 내부 작은 탭 스타일 */
        .st-key-promo_card .stTabs [data-baseweb="tab"] {
            font-size: 13px !important;
            padding: 6px 12px !important;
        }

        /* KPI 3열 그리드 (데스크톱·모바일 모두 3열 유지) */
        .kpi-grid {
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 10px;
            margin-bottom: 14px;
        }
        .kpi-grid .ao-card {
            margin-bottom: 0;
            padding: 16px;
        }

        /* 발주 품목 줄 */
        .order-list {
            margin: 12px 0 4px 0;
            padding: 0;
            list-style: none;
        }
        .order-list li {
            padding: 7px 0;
            border-bottom: 1px solid rgba(27, 42, 65, 0.07);
            font-size: 15px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .order-list li:last-child {
            border-bottom: none;
        }
        .order-qty {
            font-weight: 700;
            color: var(--navy);
        }

        /* 칩 목록 */
        .ao-chips {
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
            margin: 6px 0 10px 0;
        }
        .ao-chip {
            display: inline-block;
            padding: 4px 10px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 600;
            background: #F1ECE3;
            color: var(--navy);
        }

        /* 일반 버튼 스타일 */
        .stButton > button {
            border-radius: 12px !important;
            font-weight: 600 !important;
            padding: 0.55rem 0.85rem !important;
            border: 1px solid rgba(27, 42, 65, 0.14) !important;
            background-color: #FFFFFF !important;
            color: var(--navy) !important;
            box-shadow: 0 1px 4px rgba(27, 42, 65, 0.05) !important;
        }
        .stButton > button:hover {
            border-color: var(--gold) !important;
            color: var(--navy) !important;
        }
        .stButton > button[kind="primary"] {
            background-color: var(--navy) !important;
            color: #FFFFFF !important;
            border: 1.5px solid var(--gold) !important;
        }

        /* 하단 고정 네비게이션 바 (모바일 앱 스타일) */
        .st-key-bottom_nav {
            position: fixed !important;
            bottom: 0 !important;
            left: 50% !important;
            transform: translateX(-50%) !important;
            width: 100% !important;
            max-width: 720px !important;
            background: #FFFFFF !important;
            border-top: 1px solid #E8E2D6 !important;
            box-shadow: 0 -2px 12px rgba(27, 42, 65, 0.07) !important;
            z-index: 999 !important;
            padding: 4px 8px calc(6px + env(safe-area-inset-bottom)) 8px !important;
            margin: 0 !important;
        }
        .st-key-bottom_nav [data-testid="stHorizontalBlock"] {
            flex-wrap: nowrap !important;
            gap: 2px !important;
            align-items: stretch !important;
        }
        .st-key-bottom_nav [data-testid="stColumn"] {
            width: 25% !important;
            flex: 1 1 0% !important;
            min-width: 0 !important;
        }
        .st-key-bottom_nav .stButton > button {
            border: none !important;
            border-radius: 0 !important;
            box-shadow: none !important;
            background: transparent !important;
            color: #9CA3AF !important;
            font-size: 11px !important;
            font-weight: 600 !important;
            line-height: 1.3 !important;
            padding: 6px 2px 5px 2px !important;
            min-height: 52px !important;
            white-space: pre-line !important;
        }
        .st-key-bottom_nav .stButton > button[kind="primary"] {
            background: transparent !important;
            color: var(--navy) !important;
            border-bottom: 2.5px solid var(--gold) !important;
        }
        .st-key-bottom_nav .stButton > button p {
            font-size: 11px !important;
            line-height: 1.35 !important;
            margin: 0 !important;
            white-space: pre-line !important;
        }

        /* 모바일 최적화 (640px 이하) */
        @media (max-width: 640px) {
            [data-testid="stMainBlockContainer"], .stMainBlockContainer,
            .block-container {
                padding-top: 12px !important;
                padding-bottom: 96px !important;
                padding-left: 12px !important;
                padding-right: 12px !important;
            }
            .app-header {
                flex-direction: column;
                align-items: flex-start;
                gap: 6px;
                margin-bottom: 10px;
            }
            .app-title {
                font-size: 22px !important;
            }
            .app-store {
                font-size: 13px !important;
            }
            /* KPI 3장 한 줄 3열 압축 유지 */
            .kpi-grid {
                grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
                gap: 6px !important;
                margin-bottom: 10px !important;
            }
            .kpi-grid .ao-card {
                padding: 10px 8px !important;
                border-radius: 12px !important;
            }
            .kpi-grid .ao-card-title {
                font-size: 11px !important;
                margin-bottom: 4px !important;
                white-space: nowrap !important;
            }
            .kpi-grid .ao-card-value {
                font-size: 18px !important;
                white-space: nowrap !important;
            }
            .kpi-grid .ao-card-sub {
                font-size: 11px !important;
                margin-top: 4px !important;
                white-space: nowrap !important;
            }
            /* 일반 카드 큰 숫자 24px */
            .ao-card-value {
                font-size: 24px !important;
            }
            /* 빠른 요청 2열 버튼은 모바일에서도 2열 유지 */
            [data-testid="stHorizontalBlock"]:has(.stButton) {
                flex-wrap: nowrap !important;
                gap: 8px !important;
            }
            [data-testid="stHorizontalBlock"]:has(.stButton) > [data-testid="stColumn"] {
                width: 50% !important;
                flex: 1 1 0% !important;
                min-width: 0 !important;
            }
            .st-key-bottom_nav [data-testid="stColumn"] {
                width: 25% !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def card(
    title: str,
    value: str,
    sub: Optional[str] = None,
    tone: str = "normal",
    sub_gold: bool = False,
) -> str:
    """단일 카드 HTML 문자열을 생성한다 (tone: normal | gold | warn | fail)."""
    t_esc = html.escape(str(title))
    v_esc = html.escape(str(value))
    sub_cls = "ao-card-sub gold-text" if sub_gold else "ao-card-sub"
    sub_html = f'<div class="{sub_cls}">{html.escape(str(sub))}</div>' if sub else ""
    tone_cls = tone if tone in ("gold", "warn", "fail") else ""
    return (
        f'<div class="ao-card {tone_cls}">'
        f'<div class="ao-card-title">{t_esc}</div>'
        f'<div class="ao-card-value">{v_esc}</div>'
        f"{sub_html}"
        f"</div>"
    )


def render_kpi_grid(cards_html: List[str]) -> None:
    """KPI 카드 3장을 데스크톱·모바일 모두 3열 그리드로 렌더링한다."""
    st.markdown(f'<div class="kpi-grid">{"".join(cards_html)}</div>', unsafe_allow_html=True)


def render_section_card(title: str, body_html: str, tone: str = "normal") -> None:
    """통일된 카드 제목(13px)과 HTML 본문을 담은 카드를 렌더링한다."""
    tone_cls = tone if tone in ("gold", "warn", "fail") else ""
    title_html = f'<div class="ao-card-title">{html.escape(title)}</div>' if title else ""
    st.markdown(
        f'<div class="ao-card {tone_cls}">{title_html}{body_html}</div>',
        unsafe_allow_html=True,
    )


def render_alert_card(message: str, is_fail: bool = False) -> None:
    """경고(연한 골드) 또는 실패(연한 붉은) 카드를 렌더링한다."""
    tone = "fail" if is_fail else "warn"
    st.markdown(
        f'<div class="ao-card {tone}" style="padding:12px 16px;font-weight:600;font-size:14px;">'
        f"{html.escape(message)}</div>",
        unsafe_allow_html=True,
    )


def chips(items: Iterable[str]) -> None:
    """짧은 태그 목록을 칩 배지 형태로 렌더링한다."""
    tags = [f'<span class="ao-chip">{html.escape(str(x))}</span>' for x in items if str(x).strip()]
    if tags:
        st.markdown(f'<div class="ao-chips">{"".join(tags)}</div>', unsafe_allow_html=True)
