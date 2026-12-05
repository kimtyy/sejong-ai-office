"""
3-B 모드별 매장 정보·발주 목록 분리 검증 스크립트.
store 모드와 demo 모드에서 get_store_info() 앞 20줄 및 get_order_catalog()를 비교 출력하고,
store 모드에서 실제 매장 파일이 없을 때 customer 에이전트가 폴백으로 동작하는지 확인한다.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from agents import store_profile
from agents.customer import clear_vectorstore_cache
from agents.datasource import clear_cache, current_mode
from agents.registry import run_agent


def print_profile(label: str) -> None:
    """현재 모드의 매장 정보 앞 20줄과 발주 목록을 출력한다."""
    print("\n" + "=" * 64)
    print(f"[{label}] current_mode() = {current_mode()}")
    print("=" * 64)

    print("\n--- get_store_info() 앞 20줄 ---")
    try:
        info = store_profile.get_store_info()
        lines = info.splitlines()
        for line in lines[:20]:
            print(line)
        if len(lines) > 20:
            print(f"... (총 {len(lines)}줄 중 20줄 출력)")
    except FileNotFoundError as e:
        print(f"(파일 없음 예외 발생: {e})")

    print("\n--- get_order_catalog() ---")
    try:
        catalog = store_profile.get_order_catalog()
        print(json.dumps(catalog, ensure_ascii=False, indent=2))
    except FileNotFoundError as e:
        print(f"(파일 없음 예외 발생: {e})")


def main() -> None:
    """두 모드 프로필 출력 및 store_ 파일 미존재 시 customer 폴백을 검증한다."""
    original_mode = os.environ.get("DATA_MODE")

    try:
        # 1. store 모드 확인
        os.environ["DATA_MODE"] = "store"
        clear_cache()
        print_profile("1. store 모드")

        # 2. demo 모드 확인
        os.environ["DATA_MODE"] = "demo"
        clear_cache()
        print_profile("2. demo 모드")

        # 3. store 모드에서 store_ 파일이 없을 때 customer 에이전트 폴백 확인
        print("\n" + "=" * 64)
        print("[3. store_ 파일 미존재 시 customer 에이전트 폴백 확인]")
        print("=" * 64)
        os.environ["DATA_MODE"] = "store"
        clear_cache()
        clear_vectorstore_cache()

        orig_dir = store_profile.STORE_INFO_DIR
        with tempfile.TemporaryDirectory() as empty_dir:
            store_profile.STORE_INFO_DIR = Path(empty_dir)
            try:
                res = run_agent(
                    "customer",
                    {"task": "월요일에도 영업해요?", "question": "월요일에도 영업해요?"},
                )
                print(
                    f"success={res.success} | used_fallback={res.used_fallback} | "
                    f"message={res.message}"
                )
                print(f"error={res.error}")
                print(f"answer={res.data.get('answer') if res.data else None}")
            finally:
                store_profile.STORE_INFO_DIR = orig_dir
                clear_vectorstore_cache()
    finally:
        if original_mode is None:
            os.environ.pop("DATA_MODE", None)
        else:
            os.environ["DATA_MODE"] = original_mode


if __name__ == "__main__":
    main()
