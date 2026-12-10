"""
6-M3: 식자재 예측 가능성 분석 — 매칭 사전 정리 + 사장님 정답 비교 그래프 (읽기 전용).
ai_office.purchase_items와 ai_office.menu_sales를 매입 마지막 날짜 기준 최근 26주로 맞춰 비교하고,
'매입 1단위당 판매량'을 사장님 정답과 대조해 PPT용 그래프(chart_6m_answer_check.png)를 생성한다.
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

# 순살닭 매입 품목명은 사장님 확인 후 채움 (비어 있으면 보류 안내만 출력)
BONELESS_KEYWORDS: List[str] = []

ROOT_DIR = Path(__file__).resolve().parent.parent
CSV_OUT_DIR = ROOT_DIR / "outputs" / "analysis_6m"
PPT_OUT_DIR = ROOT_DIR / "analysis" / "output"
PPT_CHART_PATH = PPT_OUT_DIR / "chart_6m_answer_check.png"


def norm_text(s: object) -> str:
    """품목명·메뉴명 비교 전 공백·괄호·특수문자를 제거해 정규화한다."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", str(s or "")).lower()


def week_monday(dt_series: pd.Series) -> pd.Series:
    """각 날짜가 속한 주(월~일)의 월요일 날짜를 반환한다."""
    ts = pd.to_datetime(dt_series)
    return (ts - pd.to_timedelta(ts.dt.day_of_week, unit="D")).dt.normalize()


def stability_label(cv: float) -> str:
    """변동계수(CV) 기준 안정성 판정."""
    if pd.isna(cv):
        return "산출불가"
    if cv < 0.15:
        return "안정"
    if cv <= 0.30:
        return "보통"
    return "불안정"


def _cv(series: pd.Series) -> float:
    v = series.dropna()
    if len(v) < 2 or v.mean() == 0:
        return float("nan")
    return float(v.std(ddof=1) / v.mean())


def make_ppt_chart(answer_rows: List[Dict], out_path: Path) -> None:
    """PPT용 16:9 가로 막대 그래프 (사장님 정답 vs 데이터 26주 누적, 금액 미포함)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    labels = [f"{r['묶음']}\n({r['매입 단위']})" for r in answer_rows]
    answers = [float(r["사장님 정답"]) for r in answer_rows]
    actuals = [float(r["데이터(누적)"]) for r in answer_rows]
    diffs = [float(r["차이(%)"]) for r in answer_rows]

    y = np.arange(len(labels))
    bar_h = 0.34

    fig, ax = plt.subplots(figsize=(12.8, 7.2))
    fig.patch.set_facecolor("#FAF7F2")
    ax.set_facecolor("#FFFFFF")

    bars_ans = ax.barh(y - bar_h / 2, answers, height=bar_h, color="#1B2A41", label="사장님 정답 (경험 기준)")
    bars_dat = ax.barh(y + bar_h / 2, actuals, height=bar_h, color="#B8892F", label="데이터 계산 (최근 26주 누적)")

    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=15, fontweight="bold", color="#1B2A41")
    ax.invert_yaxis()
    ax.set_xlabel("매입 1단위당 판매 수량", fontsize=14, fontweight="bold", color="#1B2A41", labelpad=10)
    ax.tick_params(axis="x", labelsize=13, colors="#374151")

    xmax = max(max(answers), max(actuals)) * 1.28
    ax.set_xlim(0, xmax)
    ax.grid(axis="x", linestyle="--", alpha=0.35, color="#9CA3AF")
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)

    for b, val in zip(bars_ans, answers):
        ax.text(
            val + xmax * 0.015,
            b.get_y() + b.get_height() / 2,
            f"{val:.2f}".rstrip("0").rstrip("."),
            va="center",
            ha="left",
            fontsize=14,
            fontweight="bold",
            color="#1B2A41",
        )

    for b, val, diff in zip(bars_dat, actuals, diffs):
        ax.text(
            val + xmax * 0.015,
            b.get_y() + b.get_height() / 2,
            f"{val:.2f}  ({diff:+.1f}%)",
            va="center",
            ha="left",
            fontsize=14,
            fontweight="bold",
            color="#8F671D",
        )

    ax.set_title(
        "레시피 입력 없이, 매입과 판매만으로 찾은 재료 1단위당 판매량",
        fontsize=19,
        fontweight="bold",
        color="#1B2A41",
        pad=18,
    )
    ax.legend(loc="upper right", fontsize=13, frameon=True, facecolor="#FAF7F2", edgecolor="#E5DFD3")

    fig.text(
        0.5,
        0.02,
        "※ 데이터가 정답보다 소폭 낮은 차이는 조리 로스·시식·기말 재고 잔여분 포함에 따른 자연 오차입니다.",
        ha="center",
        fontsize=11.5,
        color="#6B7280",
    )

    fig.tight_layout(rect=[0.02, 0.06, 0.98, 0.96])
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
            # 뷰 존재 확인
            cur.execute(
                """
                SELECT 1 FROM information_schema.views
                WHERE table_schema = 'ai_office' AND table_name = 'purchase_items'
                """
            )
            if cur.fetchone() is None:
                print("뷰 없음 — sql/6m_purchase_items.sql 실행 필요")
                return

            # 분석 기간 끝을 purchase_items 마지막 날짜에 맞춤 (menu_sales도 동일 종료일 적용)
            cur.execute("SELECT MAX(date) FROM ai_office.purchase_items")
            end_dt = pd.Timestamp(cur.fetchone()[0]).normalize()
            start_dt = (end_dt - pd.Timedelta(weeks=26)).normalize()
            print("=" * 76)
            print(f"[6-M3 분석 기간] {start_dt.date()} ~ {end_dt.date()} (purchase_items 마지막 날짜 기준 26주)")
            print("=" * 76)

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
            pi_df["norm_name"] = pi_df["name"].apply(norm_text)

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
            ms_df["amount"] = pd.to_numeric(ms_df["amount"], errors="coerce").fillna(0.0)

            all_weeks = pd.date_range(
                start=week_monday(pd.Series([start_dt])).iloc[0],
                end=week_monday(pd.Series([end_dt])).iloc[0],
                freq="7D",
            )

            # ── 제외된 품목/메뉴 확인용 기록 ──
            excluded_log: Dict[str, List[str]] = {}

            # 뼈 치킨: 피자/폴드 제외된 메뉴 기록
            chk_menu_excluded = ms_df[
                ms_df["norm_name"].apply(lambda s: ("치킨" in s or "반반" in s) and ("순살" not in s) and any(x in s for x in ("피자", "폴드")))
            ]["name"].unique().tolist()
            excluded_log["뼈 치킨(메뉴 제외)"] = chk_menu_excluded

            # 빙수: 비타민우유 외 제외된 매입 품목 기록
            bingsu_pur_excluded = pi_df[
                pi_df["norm_name"].apply(lambda s: any(k in s for k in ("우유", "연유", "빙수")) and ("비타민우유" not in s))
            ]["name"].unique().tolist()
            excluded_log["빙수(매입 제외 — 팥은 보조표 분리)"] = bingsu_pur_excluded

            # 순살: 돈까스·가라아게 제외 기록
            boneless_pur_excluded = pi_df[
                pi_df["norm_name"].apply(lambda s: any(k in s for k in ("순살", "냉동닭")) and any(x in s for x in ("돈까스", "가라아게")))
            ]["name"].unique().tolist()
            excluded_log["순살(오매칭 매입 제외)"] = boneless_pur_excluded

            # 감자튀김: 전분 제외 기록
            fries_pur_excluded = pi_df[
                pi_df["norm_name"].apply(lambda s: any(k in s for k in ("감자", "후렌치", "프라이")) and ("전분" in s))
            ]["name"].unique().tolist()
            excluded_log["감자튀김(오매칭 매입 제외)"] = fries_pur_excluded

            # 동광건어 거래처 품목 확인용 출력
            dg_df = pi_df[pi_df["vendor"].str.contains("동광건어", na=False)]
            print("\n[확인용: 동광건어 거래처 매입 품목 (26주)]")
            if not dg_df.empty:
                dg_agg = dg_df.groupby("name", as_index=False).agg(수량=("quantity", "sum"), 횟수=("date", "count"))
                for _, r in dg_agg.iterrows():
                    print(f"  - {r['name']}: 수량 {r['수량']:g} ({int(r['횟수'])}회)")

            # ── 핵심 3묶음: 매입 1단위당 판매량 계산 ──
            core_specs: List[Tuple[str, str, str, float, Callable[[str], bool], Callable[[str], bool]]] = [
                (
                    "bone_chicken",
                    "뼈 치킨",
                    "생닭 1수",
                    1.0,
                    lambda s: ("치킨" in s or "반반" in s) and not any(x in s for x in ("순살", "피자", "폴드")),
                    lambda s: (
                        any(k in s for k in ("생닭", "육계", "염지"))
                        or bool(re.search(r"닭\d*호|\d+호닭", s))
                    )
                    and not any(x in s for x in ("순살", "냉동")),
                ),
                (
                    "meoktai",
                    "먹태",
                    "맛태 1봉",
                    10.0,
                    lambda s: "먹태" in s,
                    lambda s: any(k in s for k in ("맛태", "먹태", "황태채")),
                ),
                (
                    "bingsu",
                    "빙수",
                    "비타민우유 2.3L 1병",
                    7.0,
                    lambda s: "빙수" in s,
                    lambda s: "비타민우유" in s,
                ),
            ]

            answer_rows: List[Dict] = []
            print("\n" + "=" * 76)
            print("[작업 1] 핵심 3묶음 매칭 결과 (정규화 후 비교)")
            print("=" * 76)

            for slug, label, unit_desc, answer_val, menu_pred, pur_pred in core_specs:
                m_sub = ms_df[ms_df["norm_name"].apply(menu_pred)].copy()
                p_sub = pi_df[pi_df["norm_name"].apply(pur_pred)].copy()

                m_summary = m_sub.groupby("name")["quantity"].sum().sort_values(ascending=False).to_dict()
                p_summary = p_sub.groupby(["name", "vendor"])["quantity"].sum().sort_values(ascending=False).to_dict()

                print(f"\n  [{label}]")
                print(f"    - 매칭 메뉴 (합계 {int(m_sub['quantity'].sum()):,}개): {m_summary}")
                print(f"    - 매칭 매입 (합계 {p_sub['quantity'].sum():g}): {p_summary}")

                m_sub["week"] = week_monday(m_sub["date"])
                p_sub["week"] = week_monday(p_sub["date"])
                w_m = m_sub.groupby("week", as_index=True).agg(sales_qty=("quantity", "sum"))
                w_p = p_sub.groupby("week", as_index=True).agg(pur_qty=("quantity", "sum"))
                wk = pd.DataFrame(index=all_weeks).join(w_m).join(w_p).fillna(0.0)
                wk.index.name = "week"

                # 매입 1단위당 판매량 = 판매 ÷ 매입
                tot_sales = float(wk["sales_qty"].sum())
                tot_pur = float(wk["pur_qty"].sum())
                cum_yield = (tot_sales / tot_pur) if tot_pur > 0 else float("nan")

                wk["yield_8w"] = wk["sales_qty"].rolling(8).sum() / wk["pur_qty"].rolling(8).sum().replace(0, np.nan)
                wk["yield_12w"] = wk["sales_qty"].rolling(12).sum() / wk["pur_qty"].rolling(12).sum().replace(0, np.nan)

                y8_mean = float(wk["yield_8w"].dropna().mean()) if wk["yield_8w"].notna().any() else float("nan")
                y12_mean = float(wk["yield_12w"].dropna().mean()) if wk["yield_12w"].notna().any() else float("nan")
                cv8 = _cv(wk["yield_8w"])
                cv12 = _cv(wk["yield_12w"])
                diff_pct = ((cum_yield - answer_val) / answer_val * 100.0) if pd.notna(cum_yield) else float("nan")
                note = "로스·시식·재고 남음 포함" if (pd.notna(cum_yield) and cum_yield < answer_val) else "정답 이상"

                wk.to_csv(CSV_OUT_DIR / f"weekly_6m3_{slug}.csv", encoding="utf-8-sig")

                answer_rows.append(
                    {
                        "묶음": label,
                        "매입 단위": unit_desc,
                        "26주판매": int(tot_sales),
                        "26주매입": round(tot_pur, 1),
                        "데이터(누적)": round(cum_yield, 2),
                        "사장님 정답": answer_val,
                        "차이(%)": round(diff_pct, 1),
                        "8주평균": round(y8_mean, 2) if pd.notna(y8_mean) else None,
                        "12주평균": round(y12_mean, 2) if pd.notna(y12_mean) else None,
                        "CV_8주": round(cv8, 3) if pd.notna(cv8) else None,
                        "CV_12주": round(cv12, 3) if pd.notna(cv12) else None,
                        "해석": note,
                    }
                )

            # ── 빙수 보조표: 팥(빙수팥/통단팥) vs 팥빙수 ──
            pat_menu = ms_df[ms_df["norm_name"].apply(lambda s: "팥빙수" in s)]
            pat_pur = pi_df[pi_df["norm_name"].apply(lambda s: "빙수팥" in s or "통단팥" in s)]
            pat_sales = float(pat_menu["quantity"].sum())
            pat_qty = float(pat_pur["quantity"].sum())
            pat_yield = (pat_sales / pat_qty) if pat_qty > 0 else float("nan")
            print("\n  [보조표: 빙수팥/통단팥 vs 팥빙수]")
            print(f"    - 매칭 매입: {pat_pur.groupby('name')['quantity'].sum().to_dict()}")
            print(f"    - 26주 팥빙수 판매 {int(pat_sales)}개 ÷ 팥 매입 {pat_qty:g}팩 = 1팩(3kg)당 {pat_yield:.2f}개")

            # ── 순살 보류 안내 ──
            print("\n  [순살 치킨]")
            if not BONELESS_KEYWORDS:
                print("    - 순살 품목명 확인 필요 (BONELESS_KEYWORDS 미설정, 돈까스·가라아게 오매칭 제외 완료)")
            else:
                bl_sub = pi_df[
                    pi_df["norm_name"].apply(
                        lambda s: any(norm_text(k) in s for k in BONELESS_KEYWORDS)
                        and not any(x in s for x in ("돈까스", "가라아게"))
                    )
                ]
                print(f"    - 매칭 매입: {bl_sub.groupby('name')['quantity'].sum().to_dict()}")

            # ── 감자튀김: CSV만 유지, 보고 표에서는 제외 ──
            fr_m = ms_df[ms_df["norm_name"].apply(lambda s: any(k in s for k in ("감자", "후렌치", "프라이")))].copy()
            fr_p = pi_df[
                pi_df["norm_name"].apply(
                    lambda s: any(k in s for k in ("감자", "후렌치", "프라이")) and ("전분" not in s)
                )
            ].copy()
            fr_m["week"] = week_monday(fr_m["date"])
            fr_p["week"] = week_monday(fr_p["date"])
            fr_wk = (
                pd.DataFrame(index=all_weeks)
                .join(fr_m.groupby("week")["quantity"].sum().rename("sales_qty"))
                .join(fr_p.groupby("week")["quantity"].sum().rename("pur_qty"))
                .fillna(0.0)
            )
            fr_wk.to_csv(CSV_OUT_DIR / "weekly_fries.csv", encoding="utf-8-sig")
            print(f"\n  [감자튀김] 데이터 부족(매입 {len(fr_p)}건, 전분 제외) -> 보고 표 제외, CSV 유지")
            print(f"    - 매칭 매입(전분 제외): {fr_p.groupby('name')['quantity'].sum().to_dict()}")

            # ── 제외된 품목 전체 출력 ──
            print("\n" + "=" * 76)
            print("[제외된 품목 목록]")
            print("=" * 76)
            for k, v in excluded_log.items():
                print(f"  - {k}: {v}")

            # ── 작업 2: 사장님 정답 비교표 출력 ──
            ans_df = pd.DataFrame(answer_rows)
            print("\n" + "=" * 76)
            print("[작업 2] 사장님 정답 비교표 (매입 1단위당 판매량)")
            print("=" * 76)
            print(ans_df.to_string(index=False))

            # ── 작업 3: PPT용 그래프 생성 ──
            make_ppt_chart(answer_rows, PPT_CHART_PATH)
            print(f"\n[작업 3] PPT용 그래프 저장 완료 -> {PPT_CHART_PATH}")


if __name__ == "__main__":
    main()
