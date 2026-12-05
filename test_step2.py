"""
2단계 구현 확인용 테스트 스크립트.
레지스트리(run_agent)를 통해 발주(order), 홍보 콘텐츠(content), 홍보 이미지(image),
손님 응대(customer), 미등록 에이전트 호출을 순서대로 실행해 정상 동작을 검증한다.
"""

from __future__ import annotations

import os

import pandas as pd

from agents.registry import run_agent


def main() -> None:
    """2단계 전문 에이전트 4개와 레지스트리를 순서대로 테스트한다."""
    summary_rows = []

    # 1. 발주 제안 에이전트 (order)
    print("=" * 60)
    print("1. run_agent('order')")
    print("=" * 60)
    res_order = run_agent("order", {"task": "이번 주 목요일 풍원식품 주류 발주를 제안해줘"})
    summary_rows.append(("order", res_order.success, res_order.used_fallback, res_order.message))
    print(f"success={res_order.success} | used_fallback={res_order.used_fallback} | message={res_order.message}")
    if res_order.data:
        print(f"\n[날씨 출처] {res_order.data.get('weather_source')}")
        print("[날씨 표]")
        print(pd.DataFrame(res_order.data.get("weather", [])).to_string(index=False))
        plan = res_order.data.get("plan", {})
        print(f"\n[발주 요약] {plan.get('summary')}")
        print("[발주 품목 표]")
        print(pd.DataFrame(plan.get("items", [])).to_string(index=False))
        total_cost = res_order.data.get("total_cost")
        if total_cost is not None:
            print(f"\n[예상 발주 총액] {total_cost:,}원")
        excluded = res_order.data.get("price_excluded_items", [])
        if excluded:
            print(f"[단가 미등록으로 총액 제외 품목] {', '.join(excluded)}")
        adjustments = res_order.data.get("adjustments", [])
        print("\n[검증으로 제거/조정된 품목]")
        if adjustments:
            for adj in adjustments:
                print(f"  - {adj}")
        else:
            print("  없음")

    # 2. 홍보 콘텐츠 에이전트 (content)
    print("\n" + "=" * 60)
    print("2. run_agent('content')")
    print("=" * 60)
    res_content = run_agent(
        "content",
        {
            "task": "이번 주말 대표 메뉴 홍보 콘텐츠를 만들어줘",
            "context": {"order": (res_order.data or {}).get("plan", {}).get("summary", "")},
        },
    )
    summary_rows.append(("content", res_content.success, res_content.used_fallback, res_content.message))
    print(f"success={res_content.success} | used_fallback={res_content.used_fallback} | message={res_content.message}")
    image_prompt = ""
    if res_content.data:
        print("\n[인스타그램 게시글]")
        print(res_content.data.get("instagram", ""))
        print(f"\n[블로그 제목] {res_content.data.get('blog_title', '')}")
        print("\n[15초 쇼츠 대본]")
        for idx, line in enumerate(res_content.data.get("shorts_script", []), start=1):
            print(f"  {idx}. {line}")
        image_prompt = res_content.data.get("image_prompt", "")
        print(f"\n[image_prompt] {image_prompt}")
        warnings = res_content.data.get("warnings", [])
        print(f"\n[warnings] {warnings if warnings else '없음'}")

    # 3. 홍보 이미지 에이전트 (image)
    print("\n" + "=" * 60)
    print("3. run_agent('image')")
    print("=" * 60)
    res_image = run_agent("image", {"task": "홍보 포스터 생성", "image_prompt": image_prompt})
    summary_rows.append(("image", res_image.success, res_image.used_fallback, res_image.message))
    print(f"success={res_image.success} | used_fallback={res_image.used_fallback} | message={res_image.message}")
    if res_image.data:
        img_target = res_image.data.get("url")
        if img_target and os.path.isfile(img_target):
            print(f"[저장된 이미지 파일 경로] {os.path.abspath(img_target)} (상대 경로: {img_target})")
        else:
            print(f"[이미지 URL / 파일 경로] {img_target}")
        if not res_image.success:
            print(f"[에러] {res_image.error}")

    # 4. 손님 응대 에이전트 (customer) - 질문 3개
    print("\n" + "=" * 60)
    print("4. run_agent('customer') - 질문 3개")
    print("=" * 60)
    questions = [
        "월요일에도 영업해요? 군인 할인 있나요?",
        "Do you have IPA? How much is it?",
        "강아지 데리고 가도 되나요?",
    ]
    for i, q in enumerate(questions, start=1):
        print(f"\n--- 질문 {i}: {q} ---")
        res_cust = run_agent("customer", {"task": q, "question": q})
        summary_rows.append((f"customer({i})", res_cust.success, res_cust.used_fallback, res_cust.message))
        print(f"success={res_cust.success} | used_fallback={res_cust.used_fallback} | message={res_cust.message}")
        if res_cust.data:
            print(f"[답변]\n{res_cust.data.get('answer', '')}")

    # 5. 미등록 에이전트 호출 테스트
    print("\n" + "=" * 60)
    print("5. run_agent('없는에이전트')")
    print("=" * 60)
    res_unknown = run_agent("없는에이전트", {"task": "테스트"})
    summary_rows.append(("없는에이전트", res_unknown.success, res_unknown.used_fallback, res_unknown.message))
    print(f"success={res_unknown.success} | used_fallback={res_unknown.used_fallback} | message={res_unknown.message} | error={res_unknown.error}")

    # 최종 요약표 출력
    print("\n" + "=" * 60)
    print("에이전트별 실행 결과 요약")
    print("=" * 60)
    print(
        pd.DataFrame(
            summary_rows,
            columns=["agent", "success", "used_fallback", "message"],
        ).to_string(index=False)
    )


if __name__ == "__main__":
    main()
