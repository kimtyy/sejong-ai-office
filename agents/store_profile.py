"""
모드별 매장 정보 및 발주 품목 목록 로더 모듈.
store 모드에서는 환경변수/Streamlit Secrets(STORE_INFO_MD, STORE_CATALOG_JSON)를 먼저 확인하고,
없으면 로컬 파일(store_info/store_*)을 읽으며 둘 다 없으면 가짜 정보 대신 예외를 발생시킨다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

from .core import STORE_NAME, get_secret, log
from .datasource import current_mode

# 프로젝트 루트의 store_info 디렉터리 경로
STORE_INFO_DIR = Path(__file__).resolve().parent.parent / "store_info"


def get_store_name() -> str:
    """현재 모드의 매장 정보에서 '상호:' 값을 읽어 반환한다 (없으면 기본값)."""
    try:
        info = get_store_info()
    except FileNotFoundError:
        return STORE_NAME

    for line in info.splitlines():
        stripped = line.strip().lstrip("- ").strip()
        if stripped.startswith("상호:"):
            name = stripped.split(":", 1)[1].strip()
            if name and "확인 필요" not in name:
                return name
    return STORE_NAME


def get_store_info() -> str:
    """현재 데이터 모드에 맞는 매장 안내 정보(마크다운 텍스트)를 반환한다."""
    mode = current_mode()
    if mode == "store":
        secret_md = get_secret("STORE_INFO_MD")
        if secret_md:
            return secret_md.strip()

        path = STORE_INFO_DIR / "store_info.md"
        if not path.exists():
            log("⚠️ 실제 매장 정보 파일 없음: store_info/store_info.md")
            raise FileNotFoundError("실제 매장 정보 파일 없음: store_info/store_info.md")
        return path.read_text(encoding="utf-8").strip()

    demo_path = STORE_INFO_DIR / "demo_info.md"
    return demo_path.read_text(encoding="utf-8").strip()


def get_order_catalog() -> List[Dict]:
    """현재 데이터 모드에 맞는 발주 가능 품목 목록(list[dict])을 반환한다."""
    mode = current_mode()
    if mode == "store":
        secret_json = get_secret("STORE_CATALOG_JSON")
        if secret_json:
            raw = json.loads(secret_json)
        else:
            path = STORE_INFO_DIR / "store_catalog.json"
            if not path.exists():
                log("⚠️ 실제 발주 목록 파일 없음: store_info/store_catalog.json")
                raise FileNotFoundError("실제 발주 목록 파일 없음: store_info/store_catalog.json")
            raw = json.loads(path.read_text(encoding="utf-8"))
    else:
        path = STORE_INFO_DIR / "demo_catalog.json"
        raw = json.loads(path.read_text(encoding="utf-8"))

    # 초안 파일처럼 {"_안내": ..., "items": [...]} 딕셔너리 형태도 호환 처리
    if isinstance(raw, dict):
        items = raw.get("items", [])
    elif isinstance(raw, list):
        items = raw
    else:
        items = []

    return [row for row in items if isinstance(row, dict) and "item" in row]
