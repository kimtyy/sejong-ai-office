"""
실제 매장 정보(store_info.md) 및 발주 목록(store_catalog.json) 초안 자동 생성 스크립트.
최근 90일 판매 메뉴(datasource.get_top_menus)를 조회해 카테고리별 메뉴·가격 초안을 만들고,
기존 파일이 있을 경우 덮어쓰지 않고 안전하게 초안 파일로 저장한다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from agents.datasource import current_mode, get_top_menus

STORE_INFO_DIR = Path(__file__).resolve().parent / "store_info"

# 주류 카테고리 판별용 키워드 (한글/영문 모두 대응)
ALCOHOL_KEYWORDS = (
    "주류",
    "맥주",
    "생맥주",
    "소주",
    "술",
    "하이볼",
    "와인",
    "막걸리",
    "사케",
    "alcohol",
    "beer",
    "soju",
    "liquor",
    "drink",
)


def _round_100(value: float) -> int:
    """금액을 100원 단위로 반올림한다."""
    return int(round(value / 100.0) * 100)


def _prepare_menu_rows(df: pd.DataFrame) -> pd.DataFrame:
    """수량/금액 0인 항목(서비스 등)을 제외하고 메뉴별 대표 판매가를 계산한다."""
    if df.empty:
        return pd.DataFrame(columns=["name", "category", "quantity", "amount", "unit_price"])

    valid = df[(df["quantity"] > 0) & (df["amount"] > 0)].copy()
    if valid.empty:
        return pd.DataFrame(columns=["name", "category", "quantity", "amount", "unit_price"])

    valid["category"] = valid["category"].fillna("기타").astype(str).str.strip()
    valid.loc[valid["category"] == "", "category"] = "기타"
    valid["name"] = valid["name"].astype(str).str.strip()
    valid["unit_price"] = (valid["amount"] / valid["quantity"]).apply(_round_100)

    # 같은 메뉴가 여러 가격으로 존재하면 가장 많이 팔린 행의 가격을 대표로 선택
    valid = valid.sort_values("quantity", ascending=False).drop_duplicates(subset=["name"], keep="first")
    return valid.reset_index(drop=True)


def _build_store_info_md(menus: pd.DataFrame) -> str:
    """store_info.md 초안 마크다운 본문을 생성한다."""
    lines = [
        "[매장 정보]",
        "- 상호: (사장님 확인 필요)",
        "- 위치: (사장님 확인 필요)",
        "- 영업시간: (사장님 확인 필요)",
        "- 휴무일: (사장님 확인 필요)",
        "- 좌석: (사장님 확인 필요)",
        "- 주차: (사장님 확인 필요)",
        "- 예약: (사장님 확인 필요)",
        "- 결제 수단: (사장님 확인 필요)",
        "",
        "[메뉴]",
    ]

    if menus.empty:
        lines.append("- (조회된 판매 메뉴 없음 — 사장님 확인 필요)")
    else:
        # 카테고리별 총 판매량이 많은 순서대로 정렬
        cat_order = (
            menus.groupby("category")["quantity"]
            .sum()
            .sort_values(ascending=False)
            .index.tolist()
        )
        for cat in cat_order:
            lines.append(f"### {cat}")
            sub = menus[menus["category"] == cat].sort_values("quantity", ascending=False)
            for _, row in sub.iterrows():
                lines.append(f"- {row['name']} {int(row['unit_price']):,}원")
            lines.append("")

    lines.extend(
        [
            "[이벤트/정책]",
            "- 할인: (사장님 확인 필요)",
            "- 생일 혜택: (사장님 확인 필요)",
            "- 미성년자 출입: (사장님 확인 필요)",
            "- 반려동물: (사장님 확인 필요)",
        ]
    )
    return "\n".join(lines).strip() + "\n"


def _build_catalog_draft(menus: pd.DataFrame) -> dict:
    """주류 상위 메뉴를 추출해 store_catalog.json 초안 딕셔너리를 생성한다."""
    if menus.empty:
        items = []
    else:
        is_alcohol = menus["category"].str.lower().apply(
            lambda c: any(kw in c for kw in ALCOHOL_KEYWORDS)
        )
        alc_menus = menus[is_alcohol].sort_values("quantity", ascending=False)
        target = alc_menus.head(15) if not alc_menus.empty else menus.sort_values("quantity", ascending=False).head(10)
        items = [
            {
                "item": row["name"],
                "unit": "(박스/케그 등 입력)",
                "max_qty": 0,
            }
            for _, row in target.iterrows()
        ]

    return {
        "_안내": "사장님이 실제 발주 단위와 최대 수량을 채워야 함",
        "items": items,
    }


def main() -> None:
    """최근 90일 판매 메뉴로 매장 정보 및 발주 목록 초안을 생성한다."""
    STORE_INFO_DIR.mkdir(parents=True, exist_ok=True)

    raw_menus = get_top_menus(days=90, n=80)
    mode = current_mode()
    print(f"데이터 모드: {mode} | 조회된 메뉴 수: {len(raw_menus)}")

    menus = _prepare_menu_rows(raw_menus)

    # 1. store_info.md 초안 저장 (기존 파일이 있으면 덮어쓰지 않고 store_info_draft.md로 저장)
    info_path = STORE_INFO_DIR / "store_info.md"
    if info_path.exists():
        info_path = STORE_INFO_DIR / "store_info_draft.md"
    info_path.write_text(_build_store_info_md(menus), encoding="utf-8")
    print(f"매장 정보 초안 저장 완료: {info_path}")

    # 2. store_catalog.json 초안 저장 (파일이 없을 때만 생성)
    catalog_path = STORE_INFO_DIR / "store_catalog.json"
    if catalog_path.exists():
        print(f"발주 목록 파일이 이미 존재하여 건너뜀: {catalog_path}")
    else:
        catalog_data = _build_catalog_draft(menus)
        catalog_path.write_text(
            json.dumps(catalog_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"발주 목록 초안 저장 완료: {catalog_path}")


if __name__ == "__main__":
    main()
