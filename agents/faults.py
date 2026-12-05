"""
실패 시연 스위치 모듈.
Streamlit 사이드바나 테스트에서 각 구성 요소(이미지, 비서실장, 날씨, 매장 DB)의
장애 상황을 안전하게 재현해 재시도·폴백 동작을 시연할 수 있도록 전역 플래그를 제공한다.
"""

from __future__ import annotations

from typing import Dict

# 실패 시연 스위치 (True로 켜면 해당 지점에서 의도적으로 에러 발생)
FAULTS: Dict[str, bool] = {
    "image": False,
    "supervisor": False,
    "weather": False,
    "db": False,
}


def any_fault_active() -> bool:
    """실패 시연 스위치 중 하나라도 켜져 있는지 반환한다."""
    return any(FAULTS.values())
