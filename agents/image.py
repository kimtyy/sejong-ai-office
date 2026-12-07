"""
홍보 이미지 에이전트 모듈.
OpenAI 이미지 생성 API를 호출해 매장 홍보 포스터를 제작하며,
실패 시 사용자가 직접 제작할 수 있도록 영어 프롬프트만 돌려주는 폴백을 제공한다.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

from .core import AgentResult, get_secret, has_api_key, now_kst
from .faults import FAULTS

# 이미지 생성 모델명 (환경변수/st.secrets의 IMAGE_MODEL 우선 사용, 실패 시연 시 외부 변경 가능)
IMAGE_MODEL = get_secret("IMAGE_MODEL", "gpt-image-2")

# 한국 동네 수제맥주 호프집 분위기를 고정하기 위한 스타일 가이드
STYLE_GUIDE = (
    "Photorealistic photo of a cozy small neighborhood beer pub (hof) in a small town in Gyeonggi-do, South Korea. "
    "Korean-style interior: simple wooden tables, warm pendant lights, Korean draft beer in 500cc glass mugs. "
    "Korean pub food: Korean fried chicken (half fried, half yangnyeom), french fries, dried pollack (nogari) with mayo dip. "
    "Evening atmosphere, inviting and warm."
)

# 이미지에 포함되지 않아야 할 요소 (부정 프롬프트)
NEGATIVE = (
    "No flags of any country, no soldiers, no military uniforms, no salute, no weapons, "
    "no people's faces, no text, no letters, no signs, no logos."
)


def _normalize_size(size: str | None) -> str:
    """허용된 이미지 크기('1024x1024', '1024x1536')만 통과시키고 그 외는 기본 정사각형으로 반환한다."""
    return size if size in ("1024x1024", "1024x1536") else "1024x1024"


def image_agent(req: dict) -> AgentResult:
    """영어 프롬프트를 기반으로 홍보 포스터 이미지를 생성하고 URL 또는 파일 경로를 반환한다."""
    if not has_api_key():
        raise RuntimeError("OPENAI_API_KEY 없음")

    from openai import OpenAI

    size = _normalize_size(req.get("size"))
    is_vertical = size == "1024x1536"

    # content 에이전트가 넘긴 장면 설명을 스타일 가이드 및 부정 프롬프트로 감싼다
    scene_prompt = (req.get("image_prompt") or "").strip()
    if scene_prompt:
        final_prompt = f"{STYLE_GUIDE} Scene focus: {scene_prompt} {NEGATIVE}"
    else:
        final_prompt = f"{STYLE_GUIDE} {NEGATIVE}"

    if is_vertical:
        final_prompt += (
            " Vertical portrait composition for a phone screen and Instagram story. "
            "Main food and drinks in the lower two thirds, calm uncluttered space at the top."
        )

    # 실패 시연 스위치가 켜져 있으면 존재하지 않는 모델명으로 호출해 실제 400 에러를 유도
    model_name = "gpt-image-999" if FAULTS.get("image") else IMAGE_MODEL

    client = OpenAI()
    res = client.images.generate(
        model=model_name,
        prompt=final_prompt,
        size=size,
        quality="low",
        n=1,
    )
    img = res.data[0]
    url = getattr(img, "url", None)

    # gpt-image 계열처럼 URL 없이 base64 데이터(b64_json)만 온 경우 outputs/ 폴더에 PNG 저장
    if not url and getattr(img, "b64_json", None):
        out_dir = Path("outputs")
        out_dir.mkdir(parents=True, exist_ok=True)
        timestamp = now_kst().strftime("%Y%m%d_%H%M%S")
        prefix = "poster_v" if is_vertical else "poster"
        path = out_dir / f"{prefix}_{timestamp}.png"
        with open(path, "wb") as f:
            f.write(base64.b64decode(img.b64_json))
        url = str(path)

    return AgentResult(
        agent="image",
        success=True,
        data={"url": url, "prompt": final_prompt, "size": size},
        message="홍보 이미지 생성 완료",
    )


def image_fallback(req: dict, err: str) -> AgentResult:
    """이미지 생성 실패 시 프롬프트만 담아 반환하는 폴백 함수."""
    prompt = req.get("image_prompt", "")
    return AgentResult(
        agent="image",
        success=False,
        data={"url": None, "prompt": prompt},
        message="이미지 생성 실패 → 프롬프트만 제공 (캔바 등에서 직접 제작)",
        error=err,
    )
