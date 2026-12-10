"""
6-M4: 부재료 참고표 + 순살 오매칭 수정 + 6개 재료 정답 비교 그래프 (읽기 전용).
ai_office.purchase_items와 ai_office.menu_sales를 매입 마지막 날짜 기준 최근 26주로 맞춰 비교하고,
사장님 정답 = 100% 기준 6개 재료 가로 막대 그래프(analysis/output/chart_6m_answer_check.png)를 생성한다.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Callable, Dict, List, Tuple

import matplotlib
import numpy as np
import pandas as pd
import psycopg
from dotenv import load_dotenv

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams["font.family"] = "Malgun Gothic"
plt.rcParams["axes.unicode_minus"] = False

# 순살닭 매입 키워드 (정규화 후 비교, 거래처 필터 없음, 돼지·소·뼈 부위·오매칭 제외)
BONELESS_KEYWORDS: List[str] = ["닭다리살", "닭정육", "다리살"]
BONELESS_EXCLUDES: Tuple[str, ...] = (
    "돈까스",
    "가라아게",
    "뼈",
    "통다리",
    "북채",
    "윙",
    "봉",
    "돼지",
    "뒷다리",
    "소",
    "우",
)

_KG_MULTI_PAT = re.compile(r"(\d+(?:\.\d+)?)\s*kg\s*[*xX×]\s*(\d+)", re.IGNORECASE)
_KG_SINGLE_PAT = re.compile(r"(\d+(?:\.\d+)?)\s*kg", re.IGNORECASE)
_G_SINGLE_PAT = re.compile(r"(\d+(?:\.\d+)?)\s*g(?:\b|[^a-zA-Z])", re.IGNORECASE)
_PACK_PAT = re.compile(r"(\d+)\s*(?:팩|입|봉|개입)", re.IGNORECASE)

ROOT_DIR = Path(__file__).resolve().parent.parent
CSV_OUT_DIR = ROOT_DIR / "outputs" / "analysis_6m"
PPT_OUT_DIR = ROOT_DIR / "analysis" / "output"
PPT_CHART_PATH = PPT_OUT_DIR / "chart_6m_answer_check.png"


def norm_text(s: object) -> str:
    """품목명·메뉴명 비교 전 공백·괄호·특수문자를 제거해 정규화한다."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", str(s or "")).lower()


def parse_kg_per_unit(name: str, qty_raw: object = None, unit_val: object = None) -> float | None:
    """품목명·quantity_raw·unit에서 단위당 kg 용량을 추출한다. 없으면 None."""
    text = f"{name or ''} {qty_raw or ''} {unit_val or ''}"
    m_mul = _KG_MULTI_PAT.search(text)
    if m_mul:
        return float(m_mul.group(1)) * float(m_mul.group(2))
    m_one = _KG_SINGLE_PAT.search(text)
    if m_one:
        return float(m_one.group(1))
    m_g = _G_SINGLE_PAT.search(text)
    if m_g:
        return float(m_g.group(1)) / 1000.0
    return None


def parse_pack_hint(name: str, qty_raw: object = None, unit_val: object = None) -> str:
    """품목명·quantity_raw·unit에서 kg/g/팩 용량 표기 문자열을 추출한다."""
    text = f"{name or ''} {qty_raw or ''} {unit_val or ''}"
    hints: List[str] = []
    m_mul = _KG_MULTI_PAT.search(text)
    if m_mul:
        hints.append(m_mul.group(0))
    else:
        m_one = _KG_SINGLE_PAT.search(text)
        if m_one:
            hints.append(m_one.group(0))
        else:
            m_g = _G_SINGLE_PAT.search(text)
            if m_g:
                hints.append(m_g.group(0).strip())
    m_pk = _PACK_PAT.search(text)
    if m_pk:
        hints.append(m_pk.group(0))
    return ", ".join(hints) if hints else "표기없음"


def week_monday(dt_series: pd.Series) -> pd.Series:
    """각 날짜가 속한 주(월~일)의 월요일 날짜를 반환한다."""
    ts = pd.to_datetime(dt_series)
    return (ts - pd.to_timedelta(ts.dt.day_of_week, unit="D")).dt.normalize()


def _cv(series: pd.Series) -> float:
    v = series.dropna()
    if len(v) < 2 or v.mean() == 0:
        return float("nan")
    return float(v.std(ddof=1) / v.mean())


from matplotlib.lines import Line2D
from matplotlib.patches import Patch


def make_ppt_chart_6items(rows: List[Dict], out_path: Path) -> None:
    """PPT용 16:9 가로 막대 그래프 — 6개 재료 '사장님 정답 = 100%' 통일 (금액 미포함)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    labels = [r["차트레이블"] for r in rows]
    pcts = [float(r["정답대비(%)"]) for r in rows]
    bar_texts = [r["막대라벨"] for r in rows]

    y = np.arange(len(labels))
    bar_colors = ["#1B2A41" if abs(p - 100.0) <= 2.0 else "#B8892F" for p in pcts]

    fig, ax = plt.subplots(figsize=(12.8, 7.2))
    fig.patch.set_facecolor("#FAF7F2")
    ax.set_facecolor("#FFFFFF")

    bars = ax.barh(y, pcts, height=0.56, color=bar_colors, edgecolor="none", zorder=3)
    ax.axvline(100.0, color="#C0392B", linestyle="--", linewidth=2.0, zorder=4)

    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=14, fontweight="bold", color="#1B2A41")
    ax.invert_yaxis()
    ax.set_xlabel("사장님 정답 대비 비율 (%)", fontsize=13.5, fontweight="bold", color="#1B2A41", labelpad=10)
    ax.tick_params(axis="x", labelsize=12.5, colors="#374151")

    xmax = max(max(pcts), 100.0) * 1.38
    ax.set_xlim(0, xmax)
    ax.grid(axis="x", linestyle=":", alpha=0.4, color="#9CA3AF", zorder=0)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)

    for b, pct, txt in zip(bars, pcts, bar_texts):
        ax.text(
            pct + xmax * 0.014,
            b.get_y() + b.get_height() / 2,
            f"{pct:.1f}%  ({txt})",
            va="center",
            ha="left",
            fontsize=13,
            fontweight="bold",
            color="#1B2A41",
            zorder=5,
            bbox=dict(boxstyle="round,pad=0.18", facecolor="#FFFFFF", edgecolor="none", alpha=0.9),
        )

    fig.suptitle(
        "레시피 입력 없이, 영수증과 판매 기록만으로 찾은 재료 사용량 (사장님 정답 = 100%)",
        fontsize=17.5,
        fontweight="bold",
        color="#1B2A41",
        y=0.96,
    )
    ax.set_title(
        "100%보다 낮은 만큼 = 손질 로스·시식·남은 재고  (최근 26주 누적 기준)",
        fontsize=12.2,
        color="#6B7280",
        pad=32,
    )
    legend_handles = [
        Patch(facecolor="#1B2A41", edgecolor="none", label="정답과 거의 같음(±2%)"),
        Patch(facecolor="#B8892F", edgecolor="none", label="정답보다 적음 = 로스·시식·남은 재고"),
        Line2D([0], [0], color="#C0392B", linestyle="--", linewidth=2.0, label="사장님 정답 (100%)"),
    ]
    ax.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.075),
        ncol=3,
        fontsize=11,
        frameon=True,
        facecolor="#FAF7F2",
        edgecolor="#E5DFD3",
    )

    fig.tight_layout(rect=[0.01, 0.02, 0.99, 0.92])
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main() -> None:
    load_dotenv()
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        print("DATABASE_URL 미설정")
        sys.exit(1)

    CSV_OUT_DIR.mkdir(parents=True, exist_ok=True)
    PPT_OUT_DIR.mkdir(parents=True, exist_ok=True)

    with psycopg.connect(db_url, connect_timeout=10) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM information_schema.views
                WHERE table_schema = 'ai_office' AND table_name = 'purchase_items'
                """
            )
            if cur.fetchone() is None:
                print("뷰 없음 — sql/6m_purchase_items.sql 실행 필요")
                return

            cur.execute("SELECT MAX(date) FROM ai_office.purchase_items")
            end_dt = pd.Timestamp(cur.fetchone()[0]).normalize()
            start_dt = (end_dt - pd.Timedelta(weeks=26)).normalize()
            print("=" * 80)
            print(f"[6-M4 분석 기간] {start_dt.date()} ~ {end_dt.date()} (purchase_items 마지막 날짜 기준 26주)")
            print("=" * 80)

            cur.execute(
                """
                SELECT date, vendor, category, name, quantity, unit, amount, quantity_raw
                FROM ai_office.purchase_items
                WHERE date >= %s AND date <= %s
                ORDER BY date
                """,
                (start_dt.date(), end_dt.date()),
            )
            pi_df = pd.DataFrame(
                cur.fetchall(),
                columns=["date", "vendor", "category", "name", "quantity", "unit", "amount", "quantity_raw"],
            )
            pi_df["date"] = pd.to_datetime(pi_df["date"])
            pi_df["quantity"] = pd.to_numeric(pi_df["quantity"], errors="coerce").fillna(0.0)
            pi_df["amount"] = pd.to_numeric(pi_df["amount"], errors="coerce").fillna(0.0)
            pi_df["name"] = pi_df["name"].fillna("").astype(str).str.strip()
            pi_df["vendor"] = pi_df["vendor"].fillna("").astype(str).str.strip()
            pi_df["quantity_raw"] = pi_df["quantity_raw"].fillna("").astype(str).str.strip()
            pi_df["norm_name"] = pi_df["name"].apply(norm_text)
            pi_df["norm_vendor"] = pi_df["vendor"].apply(norm_text)

            cur.execute(
                """
                SELECT date, name, quantity, amount
                FROM ai_office.menu_sales
                WHERE date >= %s AND date <= %s
                ORDER BY date
                """,
                (start_dt.date(), end_dt.date()),
            )
            ms_df = pd.DataFrame(cur.fetchall(), columns=["date", "name", "quantity", "amount"])
            ms_df["date"] = pd.to_datetime(ms_df["date"])
            ms_df["name"] = ms_df["name"].fillna("").astype(str).str.strip()
            ms_df["norm_name"] = ms_df["name"].apply(norm_text)
            ms_df["quantity"] = pd.to_numeric(ms_df["quantity"], errors="coerce").fillna(0.0)

            all_weeks = pd.date_range(
                start=week_monday(pd.Series([start_dt])).iloc[0],
                end=week_monday(pd.Series([end_dt])).iloc[0],
                freq="7D",
            )

            # ── 작업 0: 순살 오매칭 수정 (돼지·뒷다리·소·우 제외) ──
            norm_bl_kws = [norm_text(k) for k in BONELESS_KEYWORDS]
            bl_matched = pi_df[
                pi_df["norm_name"].apply(
                    lambda s: any(kw in s for kw in norm_bl_kws)
                    and not any(ex in s for ex in BONELESS_EXCLUDES)
                )
            ]
            bl_excluded = pi_df[
                pi_df["norm_name"].apply(
                    lambda s: (any(k in s for k in ("순살", "냉동닭", "닭다리살", "닭정육", "다리살")))
                    and any(ex in s for ex in BONELESS_EXCLUDES)
                )
            ][["name", "vendor"]].drop_duplicates().to_dict(orient="records")

            print("\n[작업 0: 순살 오매칭 수정]")
            if bl_matched.empty:
                print("  - 순살: 매입 기록 없음(영수증 미입력)")
            else:
                print(f"  - 순살 매칭: {len(bl_matched)}건")
            print(f"  - 순살 제외 품목: {bl_excluded}")

            # ── 작업 1 & 3: 6개 재료 정답 비교표 (뼈 치킨, 먹태, 빙수(우유), 팥빙수, 쌈스테이크, 차돌양지) ──
            answer_rows: List[Dict] = []

            def _add_yield_item(
                slug: str,
                label: str,
                chart_label: str,
                unit_desc: str,
                unit_short: str,
                answer_val: float,
                menu_pred: Callable[[str], bool],
                pur_pred: Callable[[str], bool],
            ) -> None:
                m_sub = ms_df[ms_df["norm_name"].apply(menu_pred)].copy()
                p_sub = pi_df[pi_df["norm_name"].apply(pur_pred)].copy()
                m_sub["week"] = week_monday(m_sub["date"])
                p_sub["week"] = week_monday(p_sub["date"])
                wk = (
                    pd.DataFrame(index=all_weeks)
                    .join(m_sub.groupby("week")["quantity"].sum().rename("sales_qty"))
                    .join(p_sub.groupby("week")["quantity"].sum().rename("pur_qty"))
                    .fillna(0.0)
                )
                tot_s = float(wk["sales_qty"].sum())
                tot_p = float(wk["pur_qty"].sum())
                val = (tot_s / tot_p) if tot_p > 0 else float("nan")
                pct = (val / answer_val * 100.0) if pd.notna(val) else float("nan")
                diff = pct - 100.0
                wk["y8"] = wk["sales_qty"].rolling(8).sum() / wk["pur_qty"].rolling(8).sum().replace(0, np.nan)
                wk["y12"] = wk["sales_qty"].rolling(12).sum() / wk["pur_qty"].rolling(12).sum().replace(0, np.nan)
                ans_str = f"{int(answer_val)}{unit_short}" if answer_val == int(answer_val) else f"{answer_val:.1f}{unit_short}"
                val_str = f"{val:.2f}{unit_short}" if answer_val < 10 else f"{val:.1f}{unit_short}"
                answer_rows.append(
                    {
                        "묶음": label,
                        "차트레이블": chart_label,
                        "매입 단위": unit_desc,
                        "26주판매": int(tot_s),
                        "26주매입": f"{tot_p:g}",
                        "데이터": val_str,
                        "사장님 정답": ans_str,
                        "정답대비(%)": round(pct, 1),
                        "차이(%)": round(diff, 1),
                        "8주평균": round(float(wk["y8"].dropna().mean()), 2) if wk["y8"].notna().any() else None,
                        "12주평균": round(float(wk["y12"].dropna().mean()), 2) if wk["y12"].notna().any() else None,
                        "막대라벨": f"{val_str} / {ans_str}",
                    }
                )

            _add_yield_item(
                "bone_chicken",
                "뼈 치킨",
                "뼈 치킨\n(생닭 1수)",
                "생닭 1수",
                "마리",
                1.0,
                lambda s: ("치킨" in s or "반반" in s) and not any(x in s for x in ("순살", "피자", "폴드")),
                lambda s: (any(k in s for k in ("생닭", "육계", "염지")) or bool(re.search(r"닭\d*호|\d+호닭", s)))
                and not any(x in s for x in ("순살", "냉동")),
            )
            _add_yield_item(
                "meoktai",
                "먹태",
                "먹태\n(맛태 1봉)",
                "맛태 1봉",
                "접시",
                10.0,
                lambda s: "먹태" in s,
                lambda s: any(k in s for k in ("맛태", "먹태", "황태채")),
            )
            _add_yield_item(
                "bingsu_milk",
                "빙수(우유)",
                "빙수 (우유)\n(2.3L 1병)",
                "비타민우유 2.3L 1병",
                "개",
                7.0,
                lambda s: "빙수" in s,
                lambda s: "비타민우유" in s,
            )
            _add_yield_item(
                "patbingsu",
                "팥빙수",
                "팥빙수 (팥)\n(3kg 1팩)",
                "빙수팥 3kg 1팩",
                "개",
                16.0,
                lambda s: "팥빙수" in s,
                lambda s: "빙수팥" in s or "통단팥" in s,
            )

            # 황소축산 1) 쌈스테이크: quantity = kg, 1접시당 g (정답 200g)
            ssam_m = ms_df[ms_df["norm_name"].apply(lambda s: "쌈스테이" in s)]
            ssam_p = pi_df[
                pi_df["vendor"].str.contains("황소축산", na=False)
                & pi_df["norm_name"].apply(lambda s: "쌈스테이" in s)
            ]
            ssam_sales = int(ssam_m["quantity"].sum())
            ssam_kg = float(ssam_p["quantity"].sum())
            ssam_g = (ssam_kg * 1000.0 / ssam_sales) if ssam_sales > 0 else float("nan")
            ssam_pct = (ssam_g / 200.0 * 100.0) if pd.notna(ssam_g) else float("nan")
            answer_rows.append(
                {
                    "묶음": "쌈스테이크",
                    "차트레이블": "쌈스테이크\n(고기 1접시)",
                    "매입 단위": "황소축산 1kg",
                    "26주판매": ssam_sales,
                    "26주매입": f"{ssam_kg:g}kg",
                    "데이터": f"{round(ssam_g)}g",
                    "사장님 정답": "200g",
                    "정답대비(%)": round(ssam_pct, 1),
                    "차이(%)": round(ssam_pct - 100.0, 1),
                    "8주평균": None,
                    "12주평균": None,
                    "막대라벨": f"{round(ssam_g)}g / 200g",
                }
            )

            # 황소축산 2) 차돌양지쌀국수: quantity 1 = 3kg, 1그릇당 g (정답 120g)
            chadol_m = ms_df[ms_df["norm_name"].apply(lambda s: "차돌양지쌀국수" in s)]
            chadol_p = pi_df[
                pi_df["vendor"].str.contains("황소축산", na=False)
                & pi_df["norm_name"].apply(lambda s: "차돌양지" in s)
            ]
            chadol_sales = int(chadol_m["quantity"].sum())
            chadol_kg = float(chadol_p["quantity"].sum()) * 3.0
            chadol_g = (chadol_kg * 1000.0 / chadol_sales) if chadol_sales > 0 else float("nan")
            chadol_pct = (chadol_g / 120.0 * 100.0) if pd.notna(chadol_g) else float("nan")
            answer_rows.append(
                {
                    "묶음": "차돌양지쌀국수",
                    "차트레이블": "차돌양지쌀국수\n(고기 1그릇)",
                    "매입 단위": "황소축산 3kg/회",
                    "26주판매": chadol_sales,
                    "26주매입": f"{chadol_kg:g}kg({int(chadol_p['quantity'].sum())}회)",
                    "데이터": f"{round(chadol_g)}g",
                    "사장님 정답": "120g",
                    "정답대비(%)": round(chadol_pct, 1),
                    "차이(%)": round(chadol_pct - 100.0, 1),
                    "8주평균": None,
                    "12주평균": None,
                    "막대라벨": f"{round(chadol_g)}g / 120g",
                }
            )

            print("\n" + "=" * 80)
            print("[작업 1·3] 6개 재료 정답 비교표 (사장님 정답 = 100%)")
            print("=" * 80)
            ans_df = pd.DataFrame(answer_rows)
            print(
                ans_df[["묶음", "매입 단위", "26주판매", "26주매입", "데이터", "사장님 정답", "정답대비(%)", "차이(%)"]].to_string(
                    index=False
                )
            )

            # ── 작업 2: 부재료 참고표 (그래프 없음) ──
            print("\n" + "=" * 80)
            print("[작업 2] 부재료 참고표 (정답: 사장님 확인 필요)")
            print("=" * 80)

            fruit_bingsu_sales = int(ms_df[ms_df["norm_name"].apply(lambda s: "과일빙수" in s)]["quantity"].sum())
            oreo_bingsu_sales = int(ms_df[ms_df["norm_name"].apply(lambda s: "오레오빙수" in s)]["quantity"].sum())
            clam_sales = int(
                ms_df[ms_df["norm_name"].apply(lambda s: s in ("조개탕", "조개짬뽕탕") or "조개탕" in s or "조개짬뽕탕" in s)][
                    "quantity"
                ].sum()
            )
            eomuk_sales = int(ms_df[ms_df["norm_name"].apply(lambda s: "모듬어묵탕" in s)]["quantity"].sum())
            mandu_jeon_sales = int(ms_df[ms_df["norm_name"].apply(lambda s: "만두유부전골" in s)]["quantity"].sum())
            other_mandu_menus = (
                ms_df[ms_df["norm_name"].apply(lambda s: "만두" in s and "만두유부전골" not in s)]["name"].unique().tolist()
            )
            mandu_shared_note = f"다른 메뉴 공용 가능({', '.join(other_mandu_menus)})" if other_mandu_menus else ""

            sub_specs: List[Tuple[str, str, int, Callable[[pd.Series], bool], str]] = [
                # 과일빙수 부재료 (영문 품목명 포함, 청솔 스무디·칵테일얼음/피넛 제외)
                (
                    "과일빙수",
                    "냉동딸기",
                    fruit_bingsu_sales,
                    lambda r: any(k in r["norm_name"] for k in ("딸기", "strawberry", "strawb"))
                    and not any(x in r["norm_name"] for x in ("스무디", "청솔", "철솔")),
                    "",
                ),
                (
                    "과일빙수",
                    "냉동망고",
                    fruit_bingsu_sales,
                    lambda r: any(k in r["norm_name"] for k in ("망고", "mango"))
                    and not any(x in r["norm_name"] for x in ("스무디", "청솔", "철솔")),
                    "",
                ),
                (
                    "과일빙수",
                    "냉동블루베리",
                    fruit_bingsu_sales,
                    lambda r: any(k in r["norm_name"] for k in ("블루베리", "blueberry", "blueberr", "berry"))
                    and not any(x in r["norm_name"] for x in ("스무디", "청솔", "철솔", "딸기", "strawberry", "strawb")),
                    "",
                ),
                (
                    "과일빙수",
                    "후르츠칵테일",
                    fruit_bingsu_sales,
                    lambda r: any(k in r["norm_name"] for k in ("후르츠칵테일", "후르즈칵테일", "푸르츠칵테일", "후루츠칵테일", "칵테일"))
                    and not any(x in r["norm_name"] for x in ("얼음", "피넛")),
                    "",
                ),
                (
                    "과일빙수",
                    "키위",
                    fruit_bingsu_sales,
                    lambda r: any(k in r["norm_name"] for k in ("키위", "kiwi")),
                    "",
                ),
                ("과일빙수", "베트남연유", fruit_bingsu_sales, lambda r: "연유" in r["norm_name"], "과일빙수 부재료"),
                # 오레오빙수 부재료
                ("오레오빙수", "오레오오즈", oreo_bingsu_sales, lambda r: "오레오" in r["norm_name"], ""),
                (
                    "오레오빙수",
                    "쵸코시럽",
                    oreo_bingsu_sales,
                    lambda r: "초코시럽" in r["norm_name"] or "쵸코시럽" in r["norm_name"],
                    "다른 메뉴 공용 가능",
                ),
                # 조개탕·조개짬뽕탕
                ("조개탕+조개짬뽕탕", "바지락", clam_sales, lambda r: "바지락" in r["norm_name"], ""),
                (
                    "조개탕+조개짬뽕탕",
                    "생합(백합)",
                    clam_sales,
                    lambda r: "생합" in r["norm_name"] or "백합" in r["norm_name"],
                    "",
                ),
                # 모듬어묵탕
                (
                    "모듬어묵탕",
                    "환공어묵",
                    eomuk_sales,
                    lambda r: ("어묵" in r["norm_name"]) and ("환공" in r["norm_name"] or "환공" in r["norm_vendor"]),
                    "",
                ),
                (
                    "모듬어묵탕(타거래처)",
                    "기타 어묵",
                    eomuk_sales,
                    lambda r: ("어묵" in r["norm_name"]) and not ("환공" in r["norm_name"] or "환공" in r["norm_vendor"]),
                    "환공 외 별도 표시",
                ),
                # 만두유부전골
                ("만두유부전골", "김치만두", mandu_jeon_sales, lambda r: "김치만두" in r["norm_name"], mandu_shared_note),
                ("만두유부전골", "고기만두", mandu_jeon_sales, lambda r: "고기만두" in r["norm_name"], mandu_shared_note),
                ("만두유부전골", "유부", mandu_jeon_sales, lambda r: "유부" in r["norm_name"], ""),
            ]

            sub_rows: List[Dict] = []
            sub_match_details: List[str] = []
            for menu_grp, ing_name, m_sales, row_pred, extra_note in sub_specs:
                sub = pi_df[pi_df.apply(row_pred, axis=1)].copy()
                cnt = len(sub)
                qty_sum = float(sub["quantity"].sum()) if cnt else 0.0
                raw_vals = sorted(sub["quantity_raw"].unique().tolist())[:5] if cnt else []
                hints = sorted(
                    {
                        parse_pack_hint(nm, qr, u)
                        for nm, qr, u in zip(sub["name"], sub["quantity_raw"], sub["unit"])
                    }
                ) if cnt else []

                sub["unit_kg"] = (
                    [parse_kg_per_unit(nm, qr, u) for nm, qr, u in zip(sub["name"], sub["quantity_raw"], sub["unit"])]
                    if cnt
                    else []
                )
                kg_sub = sub[sub["unit_kg"].notna()] if cnt else pd.DataFrame()
                kg_total = float((kg_sub["unit_kg"] * kg_sub["quantity"]).sum()) if not kg_sub.empty else 0.0

                notes = []
                if cnt < 5:
                    notes.append("데이터 부족")
                if extra_note:
                    notes.append(extra_note)

                if cnt == 0:
                    per_str = "-"
                elif kg_total > 0 and len(kg_sub) == cnt:
                    per_str = f"1kg당 {m_sales / kg_total:.1f}개 (1단위당 {m_sales / qty_sum:.1f}개)"
                elif qty_sum > 0:
                    per_str = f"1단위당 {m_sales / qty_sum:.1f}개"
                else:
                    per_str = "-"

                sub_rows.append(
                    {
                        "메뉴묶음": f"{menu_grp}({m_sales})",
                        "부재료": ing_name,
                        "매입건수": cnt,
                        "수량합": round(qty_sum, 1),
                        "용량/raw": f"{'/'.join(hints)} | raw:{raw_vals}" if cnt else "-",
                        "1단위(kg)당 판매": per_str,
                        "정답": "사장님 확인 필요",
                        "비고": ", ".join(notes),
                    }
                )
                if cnt > 0:
                    pairs = (
                        sub.groupby(["name", "vendor"])["quantity"]
                        .agg(["count", "sum"])
                        .reset_index()
                    )
                    p_str = ", ".join(
                        f"{r['name']} [{r['vendor']}] ({int(r['count'])}건/{r['sum']:g})"
                        for _, r in pairs.iterrows()
                    )
                    sub_match_details.append(f"  - {menu_grp} / {ing_name}: {p_str}")

            sub_df = pd.DataFrame(sub_rows)
            print(sub_df.to_string(index=False))
            sub_df.to_csv(CSV_OUT_DIR / "sub_ingredients_6m4.csv", index=False, encoding="utf-8-sig")

            print("\n[부재료 매칭 품목명·거래처 상세]")
            for ln in sub_match_details:
                print(ln)

            # ── 6-M5 작업 1: 코스트코 26주 전체 품목 목록 (금액 제외) ──
            print("\n" + "=" * 80)
            print("[6-M5 작업 1] 코스트코 최근 26주 전체 품목 목록 (금액 제외)")
            print("=" * 80)
            costco_df = pi_df[pi_df["vendor"].str.contains("코스트코", na=False)]
            costco_agg = (
                costco_df.groupby("name", as_index=False)
                .agg(건수=("date", "count"), 수량합=("quantity", "sum"))
                .sort_values(["건수", "수량합"], ascending=[False, False])
            )
            print(costco_agg.to_string(index=False))

            # ── 6-M6: 감자튀김 기간 맞춤 (2026-10-05 ~ 2026-12-04) + 사장님 정답 비교 ──
            print("\n" + "=" * 80)
            print("[6-M6] 감자튀김 분석 (기간: 2026-10-05 ~ 2026-12-04, 표 A·B·C)")
            print("=" * 80)
            fries_kws = (
                "슈스트링",
                "크링클",
                "웨지",
                "반달",
                "테이터",
                "맥케인",
                "심플로트",
                "램웨스턴",
                "shoestring",
                "crinkle",
                "wedge",
                "tater",
                "fries",
            )
            fries_start = pd.Timestamp("2026-10-05")
            fries_df = pi_df[
                (pi_df["date"] >= fries_start)
                & pi_df["norm_name"].apply(
                    lambda s: any(k in s for k in fries_kws)
                    and ("전분" not in s)
                    and s not in ("p감자", "감자k")
                )
            ].copy()

            ms_fries_win = ms_df[ms_df["date"] >= fries_start]
            fries_menu_sales = int(ms_fries_win[ms_fries_win["norm_name"].apply(lambda s: "감자튀김" in s)]["quantity"].sum())
            bone_chk_sales = int(
                ms_fries_win[
                    ms_fries_win["norm_name"].apply(
                        lambda s: ("치킨" in s or "반반" in s) and not any(x in s for x in ("순살", "피자", "폴드"))
                    )
                ]["quantity"].sum()
            )
            sausage_m = ms_fries_win[ms_fries_win["norm_name"].apply(lambda s: "모듬소세지" in s or "모듬소시지" in s)]
            sausage_sales = int(sausage_m["quantity"].sum())
            print(
                f"  - 기간 내 판매 수 ({fries_start.date()} ~ {end_dt.date()}): "
                f"모듬감자튀김={fries_menu_sales}개, 뼈 치킨 4종={bone_chk_sales}개, "
                f"모듬소세지={sausage_sales}개 ({sausage_m.groupby('name')['quantity'].sum().to_dict()})"
            )

            if fries_df.empty:
                print("  - 매칭된 감자튀김 매입 품목 없음")
            else:
                fries_df["is_shoestring"] = fries_df["norm_name"].apply(
                    lambda s: "슈스트링" in s or "shoestring" in s
                )
                unit_kgs = []
                for nm, qr, u, is_shoe in zip(
                    fries_df["name"], fries_df["quantity_raw"], fries_df["unit"], fries_df["is_shoestring"]
                ):
                    uk = parse_kg_per_unit(nm, qr, u)
                    # 맥케인 슈스트링의 용량 미표기 3건은 2kg 제품으로 환산
                    if uk is None and is_shoe and ("맥케인" in norm_text(nm)):
                        uk = 2.0
                    unit_kgs.append(uk)
                fries_df["unit_kg"] = unit_kgs
                fries_df["total_kg"] = np.where(
                    fries_df["unit_kg"].notna(),
                    fries_df["unit_kg"] * fries_df["quantity"],
                    np.nan,
                )

                print(f"  - 매칭 매입 전체 목록 ({len(fries_df)}건 — 10건 미만으로 그래프 미포함):")
                for _, r in fries_df.iterrows():
                    kind = "슈스트링" if r["is_shoestring"] else "기타3종(테이터팜 포함)"
                    kg_str = f"{r['total_kg']:.2f}kg (단위 {r['unit_kg']:g}kg)" if pd.notna(r["total_kg"]) else "kg 미상"
                    print(
                        f"    * {r['date'].date()} | {r['vendor']} | {r['name']} | "
                        f"qty={r['quantity']:g} | raw={r['quantity_raw']!r} | {kind} | {kg_str}"
                    )

                kg_other3 = float(fries_df[~fries_df["is_shoestring"]]["total_kg"].sum())
                kg_shoe = float(fries_df[fries_df["is_shoestring"]]["total_kg"].sum())
                kg_all4 = kg_other3 + kg_shoe

                # 사장님 정답 사용량 (kg)
                ans_kg_a = fries_menu_sales * 0.300
                ans_kg_b = fries_menu_sales * 0.100 + bone_chk_sales * 0.120 + sausage_sales * 0.120
                ans_kg_c = ans_kg_a + ans_kg_b

                pct_a = (kg_other3 / ans_kg_a * 100.0) if ans_kg_a > 0 else float("nan")
                pct_b = (kg_shoe / ans_kg_b * 100.0) if ans_kg_b > 0 else float("nan")
                pct_c = (kg_all4 / ans_kg_c * 100.0) if ans_kg_c > 0 else float("nan")

                fries_tables = [
                    {
                        "구분": "표 A (슈스트링 제외 3종)",
                        "기간내판매": f"모듬감자튀김 {fries_menu_sales}개",
                        "정답사용량(kg)": f"{ans_kg_a:.2f}kg (300g×{fries_menu_sales})",
                        "매입(kg)": f"{kg_other3:.2f}kg ({int((~fries_df['is_shoestring']).sum())}건)",
                        "정답대비(%)": f"{pct_a:.1f}%",
                        "1접시당g": f"{kg_other3 * 1000 / fries_menu_sales:.1f}g" if fries_menu_sales else "-",
                    },
                    {
                        "구분": "표 B (슈스트링 공용)",
                        "기간내판매": f"감튀 {fries_menu_sales} + 뼈치킨 {bone_chk_sales} + 소세지 {sausage_sales}",
                        "정답사용량(kg)": f"{ans_kg_b:.2f}kg",
                        "매입(kg)": f"{kg_shoe:.2f}kg ({int(fries_df['is_shoestring'].sum())}건)",
                        "정답대비(%)": f"{pct_b:.1f}%",
                        "1접시당g": f"{kg_shoe * 1000 / (fries_menu_sales + bone_chk_sales + sausage_sales):.1f}g",
                    },
                    {
                        "구분": "표 C (참고: 4종 전체)",
                        "기간내판매": f"감튀 {fries_menu_sales} + 뼈치킨 {bone_chk_sales} + 소세지 {sausage_sales}",
                        "정답사용량(kg)": f"{ans_kg_c:.2f}kg",
                        "매입(kg)": f"{kg_all4:.2f}kg ({len(fries_df)}건)",
                        "정답대비(%)": f"{pct_c:.1f}%",
                        "1접시당g": f"감튀단독기준 {kg_all4 * 1000 / fries_menu_sales:.1f}g" if fries_menu_sales else "-",
                    },
                ]
                print("\n  [감자튀김 표 A·B·C (매입 kg ÷ 정답 사용량 kg × 100%)]")
                print(pd.DataFrame(fries_tables).to_string(index=False))

            # ── 6-M6b: 피타브래드 (쌈스테이크 부재료, 정답: 1봉(6개)당 3접시) ──
            print("\n" + "=" * 80)
            print("[6-M6b] 피타브래드 분석 (쌈스테이크 부재료, 정답: 1봉 6개 = 3접시)")
            print("=" * 80)
            pita_kws = ("피타", "피타브레드", "피타브래드", "pita")
            pita_df = pi_df[pi_df["norm_name"].apply(lambda s: any(k in s for k in pita_kws))].copy()
            if pita_df.empty:
                print("  - 피타브래드: 영수증 없음 (26주 내 매칭 0건)")
            else:
                first_pita_dt = pita_df["date"].min()
                # 매입 기록 시작일이 26주 시작일보다 늦으면 그 날짜부터 기간 맞춤
                pita_start = first_pita_dt if first_pita_dt > start_dt else start_dt
                pita_sales_cnt = int(
                    ms_df[(ms_df["date"] >= pita_start) & ms_df["norm_name"].apply(lambda s: "쌈스테이" in s)][
                        "quantity"
                    ].sum()
                )
                pita_sales_26w = int(ms_df[ms_df["norm_name"].apply(lambda s: "쌈스테이" in s)]["quantity"].sum())
                pita_bags = float(pita_df["quantity"].sum())
                ans_bags = pita_sales_cnt * 2.0 / 6.0
                pita_pct = (pita_bags / ans_bags * 100.0) if ans_bags > 0 else float("nan")
                dishes_per_bag = (pita_sales_cnt / pita_bags) if pita_bags > 0 else float("nan")

                print(f"  - 매칭 건수: {len(pita_df)}건 | 기간 맞춤: {pita_start.date()} ~ {end_dt.date()}")
                print(f"  - 기간 내 쌈스테이크 판매: {pita_sales_cnt}개 (26주 전체: {pita_sales_26w}개)")
                print(
                    f"  - 매입 합계: {pita_bags:g}봉 | 정답 필요 봉수: {ans_bags:.2f}봉 (판매×2÷6) | "
                    f"정답 대비: {pita_pct:.1f}% | 1봉당 판매: {dishes_per_bag:.2f}접시 (정답 3접시)"
                )
                print("  - 매칭 전체 목록 (날짜 / 거래처 / 품목명 / quantity / quantity_raw):")
                for _, r in pita_df.iterrows():
                    print(
                        f"    * {r['date'].date()} | {r['vendor']} | {r['name']} | "
                        f"qty={r['quantity']:g} | raw={r['quantity_raw']!r}"
                    )

                if len(pita_df) >= 10 and pd.notna(dishes_per_bag):
                    yield_pct = dishes_per_bag / 3.0 * 100.0
                    answer_rows.append(
                        {
                            "묶음": "피타브래드",
                            "차트레이블": "피타브래드\n(1봉 6개)",
                            "매입 단위": "피타브래드 1봉",
                            "26주판매": pita_sales_cnt,
                            "26주매입": f"{pita_bags:g}봉",
                            "데이터": f"{dishes_per_bag:.2f}접시",
                            "사장님 정답": "3접시",
                            "정답대비(%)": round(yield_pct, 1),
                            "차이(%)": round(yield_pct - 100.0, 1),
                            "8주평균": None,
                            "12주평균": None,
                            "막대라벨": f"{dishes_per_bag:.2f}접시 / 3접시",
                        }
                    )

            # ── 작업 3: 6개 재료 정답 비교 그래프 (--chart 옵션 시에만 재생성) ──
            if "--chart" in sys.argv:
                make_ppt_chart_6items(answer_rows, PPT_CHART_PATH)
                print(f"\n[작업 3] 6개 재료 PPT 그래프 저장 완료 -> {PPT_CHART_PATH}")


if __name__ == "__main__":
    main()
