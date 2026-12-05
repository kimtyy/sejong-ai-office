"""
1단계 구현 확인용 테스트 스크립트.
예시 데이터 조회, 매출 통계 계산, 매출 분석 에이전트 안전 실행(safe_execute),
일 매출 및 5/20/60일 이동평균선 차트 저장(chart_sales.png)을 순서대로 검증한다.
"""

from __future__ import annotations

import json

import matplotlib

# GUI 창 없이 이미지 파일로 저장하기 위해 Agg 백엔드 사용
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from agents.core import safe_execute
from agents.data import DATA
from agents.sales import sales_agent, sales_fallback, sales_stats


def main() -> None:
    """1단계 핵심 기능을 순서대로 실행하고 결과를 출력한다."""
    # 1. 예시 데이터 최근 7일 출력
    print("=" * 60)
    print("1. 예시 데이터 최근 7일")
    print("=" * 60)
    print(DATA.tail(7).to_string(index=False))

    # 2. sales_stats 결과 출력
    print("\n" + "=" * 60)
    print("2. sales_stats 결과")
    print("=" * 60)
    stats = sales_stats(DATA)
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    # 3. sales 에이전트를 safe_execute로 실행 → insight 출력
    print("\n" + "=" * 60)
    print("3. sales 에이전트 실행 결과 (safe_execute)")
    print("=" * 60)
    result = safe_execute(
        "sales",
        sales_agent,
        {"task": "최근 매출 추이와 원가율을 분석해줘"},
        fallback=sales_fallback,
    )
    print(f"성공 여부: {result.success} | 폴백 사용: {result.used_fallback} | 메시지: {result.message}")
    print(f"insight: {result.data['insight']}")

    # 4. matplotlib로 일 매출 + 5/20/60일 이동평균선 차트를 chart_sales.png로 저장
    print("\n" + "=" * 60)
    print("4. 매출 추이 차트 저장 (chart_sales.png)")
    print("=" * 60)

    # 윈도우 환경 한글 폰트 및 마이너스 기호 깨짐 방지 설정
    plt.rcParams["font.family"] = "Malgun Gothic"
    plt.rcParams["axes.unicode_minus"] = False

    df = DATA.copy()
    df["ma5"] = df["sales"].rolling(5).mean()
    df["ma20"] = df["sales"].rolling(20).mean()
    df["ma60"] = df["sales"].rolling(60).mean()

    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(df["date"], df["sales"] / 10000, label="일 매출", color="#b0bec5", linewidth=1.2, alpha=0.8)
    ax.plot(df["date"], df["ma5"] / 10000, label="5일 이동평균", color="#ef5350", linewidth=1.8)
    ax.plot(df["date"], df["ma20"] / 10000, label="20일 이동평균", color="#42a5f5", linewidth=2.0)
    ax.plot(df["date"], df["ma60"] / 10000, label="60일 이동평균", color="#66bb6a", linewidth=2.2)

    ax.set_title("설맥 (가평 현리점) 일 매출 및 이동평균선 추이", fontsize=14, fontweight="bold")
    ax.set_xlabel("날짜")
    ax.set_ylabel("매출 (만원)")
    ax.legend()
    ax.grid(True, linestyle="--", alpha=0.4)
    fig.tight_layout()

    output_path = "chart_sales.png"
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    print(f"차트 저장 완료: {output_path}")


if __name__ == "__main__":
    main()
