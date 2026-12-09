"""
모드별 매장 정보 및 발주 품목 목록 로더 모듈.
store 모드는 store_info/store_info.md 파일을 먼저 읽고 없으면 Secrets(STORE_INFO_MD)를 사용하며,
발주 목록(store_catalog.json)은 Secrets(STORE_CATALOG_JSON)를 먼저 확인한 뒤 로컬 파일을 읽는다.
demo 모드는 store_info/demo/info.md, store_info/demo/catalog.json을 사용한다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

from .core import get_secret, log
from .datasource import current_mode
from .store_config import STORE_INFO_ROOT, get_config, store_dir

# 하위 호환용 경로 상수 (기존 테스트에서 임시 패치 가능)
STORE_INFO_DIR: Path = STORE_INFO_ROOT


def get_store_name() -> str:
    """현재 모드의 매장 정보에서 '상호:' 값을 읽어 반환한다 (없으면 store_config.json의 store_name)."""
    try:
        info = get_store_info()
        for line in info.splitlines():
            stripped = line.strip().lstrip("- ").strip()
            if stripped.startswith("상호:"):
                name = stripped.split(":", 1)[1].strip()
                if name and "확인 필요" not in name:
                    return name
    except FileNotFoundError:
        pass
    return str(get_config().get("store_name") or "우리 매장")


def get_store_info() -> str:
    """현재 데이터 모드에 맞는 매장 안내 정보(마크다운 텍스트)를 반환한다."""
    mode = current_mode()
    if mode == "store":
        path = STORE_INFO_DIR / "store_info.md"
        if path.exists():
            return path.read_text(encoding="utf-8").strip()

        secret_md = get_secret("STORE_INFO_MD")
        if secret_md:
            return secret_md.strip()

        log("⚠️ 실제 매장 정보 파일 없음: store_info/store_info.md")
        raise FileNotFoundError("실제 매장 정보 파일 없음: store_info/store_info.md")

    demo_path = store_dir(mode) / "info.md"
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
        path = store_dir(mode) / "catalog.json"
        raw = json.loads(path.read_text(encoding="utf-8"))

    # 초안 파일처럼 {"_안내": ..., "items": [...]} 딕셔너리 형태도 호환 처리
    if isinstance(raw, dict):
        items = raw.get("items", [])
    elif isinstance(raw, list):
        items = raw
    else:
        items = []

    return [row for row in items if isinstance(row, dict) and "item" in row]
