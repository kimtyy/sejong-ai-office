"""
홍보 콘텐츠 에이전트 모듈.
현재 모드의 매장 정보와 앞선 에이전트 결과를 참고해 한국어 인스타그램·블로그·15초 쇼츠 대본과
영어 포스터 프롬프트를 생성하며, 매장 정보에 없는 할인 요청 시 경고를 함께 반환한다.
"""

from __future__ import annotations

import json
import re
from typing import List, Tuple

from pydantic import BaseModel, Field

from .core import AgentResult, ask_llm, today_kst
from .datasource import get_top_menus
from .store_config import get_config
from .store_profile import get_store_info, get_store_name


class PromoContent(BaseModel):
    """홍보 콘텐츠 구조화 응답 형식"""

    instagram: str = Field(description="한국어 인스타그램 게시글 (이모지, 한국어 위주 해시태그 5개 포함, 5줄 이내)")
    blog_title: str = Field(description="한국어 네이버 블로그 제목")
    blog_intro: str = Field(description="한국어 블로그 도입부 3~4문장")
    shorts_script: List[str] = Field(description="한국어 15초 쇼츠 대본, 장면별 3~4줄")
    image_prompt: str = Field(
        description=(
            "홍보 포스터 이미지 생성을 위한 영어 프롬프트. "
            "음식·음료·매장 분위기만 영어로 묘사하고, 사람·인물·특정 직업·할인·간판·글자 관련 내용은 넣지 않는다."
        )
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="요청문에 매장 정보에 없는 할인·이벤트·혜택이 포함된 경우 '매장 정보에 없는 할인 요청: ...' 형식의 경고 목록",
    )
    featured_menus: List[str] = Field(
        default_factory=list,
        description="홍보글에서 강조한 실제 매장 메뉴 이름 목록 (2~3개)",
    )


def _season_ko(month: int) -> str:
    """월(1~12)을 한국 계절명으로 변환한다."""
    if month in (12, 1, 2):
        return "겨울"
    if month in (3, 4, 5):
        return "봄"
    if month in (6, 7, 8):
        return "여름"
    return "가을"


def _get_weather_brief() -> str:
    """Open-Meteo 예보를 짧게 요약해 반환한다. 실패 시 빈 문자열을 돌려준다."""
    try:
        from .order import get_weather

        w_list = get_weather(days=3)
        parts = [
            f"{w['날짜']}: 최고 {w['최고']}°C / 최저 {w['최저']}°C / 강수확률 {w['강수확률']}%"
            for w in w_list
        ]
        return ", ".join(parts)
    except Exception:  # noqa: BLE001
        return ""


def _check_wrong_season_warning(data: dict, current_season: str, existing_warnings: List[str]) -> List[str]:
    """현재 계절과 다른 계절 단어(봄/여름/가을/겨울)가 문장이나 해시태그에 들어가면 경고를 추가한다."""
    warnings = list(existing_warnings)
    other_seasons = [s for s in ("봄", "여름", "가을", "겨울") if s != current_season]
    texts = [
        str(data.get("instagram") or ""),
        str(data.get("blog_title") or ""),
        str(data.get("blog_intro") or ""),
        " ".join(str(x) for x in (data.get("shorts_script") or [])),
    ]
    joined = "\n".join(texts)
    found = [s for s in other_seasons if s in joined]
    if found:
        warnings.append(f"현재 계절({current_season})과 맞지 않는 표현 포함: {', '.join(found)}")
    return warnings


def _check_missing_discount_warning(task: str, store_info: str, existing_warnings: List[str]) -> List[str]:
    """요청문에 할인 관련 내용이 있으나 매장 정보에 실제 할인 정책이 없으면 경고를 보강한다."""
    warnings = list(existing_warnings)
    discount_keywords = ("할인", "무료", "쿠폰", "증정", "특가")
    if not any(kw in task for kw in discount_keywords):
        return warnings

    # 매장 정보에서 '(사장님 확인 필요)'가 아닌 실제 할인/혜택 줄이 있는지 확인
    has_real_discount = any(
        any(kw in line for kw in discount_keywords) and "확인 필요" not in line
        for line in store_info.splitlines()
    )
    if not has_real_discount and not any("할인" in w for w in warnings):
        warnings.append(f"매장 정보에 없는 할인 요청: {task}")
    return warnings


# ── 6-F: 메뉴 온도 표현·예약 표현 코드 안전장치 ─────────────────────────
_GUARD_TEXT_FIELDS = ("instagram", "blog_title", "blog_intro")

_HOT_ADJ = "따뜻한|따끈한|따끈따끈한|뜨끈한|뜨끈뜨끈한|뜨거운"
_COLD_ADJ = "차가운|차디찬|얼음장같은|얼음장 같은"
_COLD_MENU = "빙수|냉면|생맥주|아이스크림|하이볼|에이드"
_HOT_MENU = "탕|찌개|전골|국밥|어묵탕|라면"
# 주의: 국물 요리의 "시원한"은 한국어 관용 표현(시원한 국물)이라 모순으로 보지 않는다.

_Q = "['\"‘’“”「」]?"
# 메뉴명 앞에 한 단어까지 허용(오레오 빙수, 카스 생맥주). 단 조사로 끝나는 단어(실내에서, 분위기의)는 제외.
_MENU_PREFIX = r"(?:(?P<pre>[가-힣A-Za-z0-9]{1,6})\s)?[가-힣A-Za-z0-9]*"
_PARTICLE_END = ("에서", "에", "의", "와", "과", "을", "를", "은", "는", "이", "가", "도", "로", "고", "며", "서")
_HOT_ON_COLD = re.compile(rf"(?P<adj>{_HOT_ADJ})\s*(?P<menu>{_Q}{_MENU_PREFIX}(?:{_COLD_MENU}))")
_COLD_ON_HOT = re.compile(rf"(?P<adj>{_COLD_ADJ})\s*(?P<menu>{_Q}{_MENU_PREFIX}(?:{_HOT_MENU}))")

_RESV_MUST = re.compile(
    r"(?:사전\s*)?예약\s*(?:은|이|도)?\s*(?:꼭\s*)?필수"
    r"(?!\s*(?:는|가|이)?\s*아니|\s*(?:는|가)?\s*아닙)"  # '필수 아니지만', '필수가 아니에요', '필수는 아닙니다'는 제외
    r"(?P<end>입니다|이에요|예요|에요|이니|니까)?"
    r"|필수\s*예약(?!\s*(?:은|이)?\s*(?:아니|아닙))"
)


def _fix_temp_text(text: str) -> Tuple[str, List[str]]:
    """차가운 메뉴 앞 '따뜻한' 류, 뜨거운 메뉴 앞 '차가운' 류 수식어를 지우고 수정 내역을 돌려준다."""
    fixed: List[str] = []

    def _drop(m: re.Match) -> str:
        pre = m.group("pre")
        if pre and pre.endswith(_PARTICLE_END):
            return m.group(0)  # "따뜻한 실내에서 생맥주"처럼 정상 문장은 그대로 둔다
        fixed.append(f"{m.group(0)} → {m.group('menu')}".replace("'", "").replace('"', ""))
        return m.group("menu")

    text = _HOT_ON_COLD.sub(_drop, text)
    text = _COLD_ON_HOT.sub(_drop, text)
    return text, fixed


def _fix_resv_text(text: str) -> Tuple[str, List[str]]:
    """'예약 필수' 류 표현을 '예약 가능'으로 바꾸고 수정 내역을 돌려준다."""
    fixed: List[str] = []

    def _rep(m: re.Match) -> str:
        end = m.groupdict().get("end")
        if end in ("입니다", "이에요", "예요", "에요"):
            new = "예약 가능합니다"
        elif end in ("이니", "니까"):
            new = "예약 가능하니"
        else:
            new = "예약 가능"
        fixed.append(f"{m.group(0)} → {new}")
        return new

    return _RESV_MUST.sub(_rep, text), fixed


def _store_requires_resv(store_info: str) -> bool:
    """매장 정보에 '예약'과 '필수'가 같은 줄에 있으면 True (그때는 예약 필수 표현을 허용)."""
    return any("예약" in ln and "필수" in ln for ln in store_info.splitlines())


# ── 6-K2: 인스타 해시태그(지역 태그 보장, 최대 5개) & 예약 부정 표현 정리 ──
_HASHTAG_RE = re.compile(r"#([0-9A-Za-z가-힣_]+)")
_RESV_AWKWARD_NEG = re.compile(
    r"(?:사전\s*)?예약(?:은|이|도)?\s*필수(?:는|가)?\s*아니(?:지만|나|어도|더라도)\s*(?:가능(?:하니|합니다|해요))?"
)


def _ensure_region_hashtags(instagram: str, region_tags: List[str]) -> str:
    """인스타그램 해시태그를 중복 제거·최대 5개로 정리하고 region_tags 중 최소 1개를 보장한다."""
    if not instagram:
        return instagram

    found = _HASHTAG_RE.findall(instagram)
    unique: List[str] = []
    for t in found:
        if t not in unique:
            unique.append(t)
    unique = unique[:5]

    clean_region = [str(r).strip().lstrip("#") for r in (region_tags or []) if str(r).strip()]
    if clean_region:
        has_region = any(any(rt in tag or tag in rt for rt in clean_region) for tag in unique)
        if not has_region:
            primary = clean_region[0]
            if len(unique) >= 5:
                unique[-1] = primary
            else:
                unique.append(primary)

    # 본문에서 기존 해시태그를 깔끔히 제거하고 마지막 줄에 정리된 해시태그를 붙임
    body = _HASHTAG_RE.sub("", instagram)
    body_lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in body.splitlines()]
    body_text = "\n".join(ln for ln in body_lines if ln)
    tag_line = " ".join(f"#{t}" for t in unique)
    if body_text and tag_line:
        return f"{body_text}\n{tag_line}"
    return tag_line or body_text


def _clean_awkward_resv_neg(text: str, store_info: str) -> str:
    """예약 가능 매장에서 LLM이 만든 '예약은 필수 아니지만 가능하니' 같은 어색한 부정 표현을 자연스럽게 바꾼다."""
    if _store_requires_resv(store_info):
        return text
    return _RESV_AWKWARD_NEG.sub("예약도 가능하니", text)


def _apply_fact_guards(data: dict, store_info: str, existing_warnings: List[str]) -> List[str]:
    """홍보 문구 4개 항목에 온도·예약 안전장치를 적용해 data를 고치고, 고친 내역을 warnings에 추가한다."""
    warnings = list(existing_warnings)
    temp_fixed: List[str] = []
    resv_fixed: List[str] = []
    check_resv = not _store_requires_resv(store_info)

    def _clean(t: str) -> str:
        t, f = _fix_temp_text(t)
        temp_fixed.extend(f)
        if check_resv:
            t, f = _fix_resv_text(t)
            resv_fixed.extend(f)
        return t

    for key in _GUARD_TEXT_FIELDS:
        if data.get(key):
            data[key] = _clean(str(data[key]))
    if data.get("shorts_script"):
        data["shorts_script"] = [_clean(str(x)) for x in data["shorts_script"]]

    if temp_fixed:
        warnings.append("메뉴와 맞지 않는 온도 표현 자동 수정: " + ", ".join(temp_fixed))
    if resv_fixed:
        warnings.append("매장 정보와 다른 예약 표현 자동 수정: " + ", ".join(resv_fixed))
    return warnings


def content_agent(req: dict) -> AgentResult:
    """매장 정보와 컨텍스트를 바탕으로 한국어 홍보 콘텐츠와 영어 image_prompt를 생성한다."""
    from langchain_core.output_parsers import PydanticOutputParser

    parser = PydanticOutputParser(pydantic_object=PromoContent)
    context = req.get("context", {})
    store_info = get_store_info()
    top_menus = get_top_menus(days=28, n=8).to_dict(orient="records")
    task = req.get("task", "")

    # 오늘 날짜(KST), 요일, 계절, 날씨 예보 요약 준비
    today = today_kst()
    weekday_ko = "월화수목금토일"[today.weekday()]
    season = _season_ko(today.month)
    weather_brief = _get_weather_brief()
    weather_line = f"\n[날씨 예보] {weather_brief}" if weather_brief else ""

    prompt = f"""당신은 소상공인 매장의 SNS 마케터입니다.
아래 [오늘 날짜·계절], [매장 정보], [최근 4주 인기 메뉴 상위 8개], 앞선 분석 결과를 참고해 홍보 콘텐츠를 만드세요.

[작성 규칙]
1. instagram, blog_title, blog_intro, shorts_script는 모두 반드시 한국어로 작성하세요. 해시태그도 한국어 위주로 쓰세요. image_prompt만 영어로 작성합니다.
2. 현재는 {season}({today.month}월)입니다. 계절과 날씨에 맞지 않는 표현(예: 겨울에 '시원한 여름', '#여름음료' 등 다른 계절 표현)을 절대 쓰지 마세요. 계절 분위기는 매장·날씨·조명 같은 분위기에만 쓰고, 메뉴 자체의 성질을 바꾸지 마세요.
3. 메뉴 이름과 가격은 [매장 정보]와 [최근 4주 인기 메뉴 상위 8개]에 적힌 그대로만 사용하세요. 없는 메뉴나 가격을 지어내지 마세요.
4. 인스타그램 게시글과 15초 쇼츠 대본에는 [최근 4주 인기 메뉴 상위 8개] 또는 [매장 정보]의 실제 메뉴 이름을 반드시 2개 이상 구체적으로 쓰고, 강조한 메뉴 이름을 featured_menus에 넣으세요.
5. 실제 매장 메뉴와 무관한 이모지(예: 메뉴에 피자가 없는데 🍕 등)는 절대 쓰지 마세요.
6. 할인·이벤트·혜택은 [매장 정보]에 명확히 적힌 것만 언급하세요. 요청문에 할인 내용이 있더라도 [매장 정보]에 없거나 '(사장님 확인 필요)'로 비어 있으면 홍보글에 절대 쓰지 말고, warnings에 "매장 정보에 없는 할인 요청: <요청 내용>"을 추가하세요.
7. 과장 광고를 피하고 [매장 정보]에 없는 매장 특성이나 손님층을 지어내지 마세요.
8. [매장 정보]의 표현을 임의로 바꾸지 마세요. 매장 정보에 '예약 가능'이라고 되어 있으면 '예약 필수', '예약은 필수', '사전 예약 필수'라고 절대 쓰지 말고, '예약은 필수 아니지만'·'필수는 아니지만' 같은 어색한 부정 표현도 쓰지 마세요. 대신 '예약도 가능하니 미리 전화 주세요'처럼 자연스럽게 쓰세요. 매장 정보에 없는 조건도 붙이지 마세요.
9. image_prompt는 음식·음료·매장 분위기만 영어로 묘사합니다. 사람, 인물, 특정 직업, 할인, 간판, 글자에 관한 내용은 넣지 않습니다.
10. 메뉴 앞의 온도 수식어(따뜻한/따끈한/뜨거운/시원한/차가운)는 메뉴 성질과 맞을 때만 쓰세요. 빙수·냉면·생맥주·하이볼은 차가운 메뉴이므로 '따뜻한'을 붙이지 마세요(예: '따뜻한 오레오빙수' 금지). 탕·찌개·전골·어묵탕은 뜨거운 메뉴이므로 '차가운'을 붙이지 마세요. 겨울 분위기는 '따뜻한 가게 안에서 즐기는 오레오빙수'처럼 장소·분위기로 표현하세요.
11. 메뉴의 맛·재료·만드는 법·종류·곁들임(어울리는 음료나 음식)은 [매장 정보]에 적힌 설명만 쓰세요. 설명이 없는 메뉴는 이름과 '최근 인기 메뉴'라는 사실만 쓰고, 맛이나 재료를 상상해서 쓰지 마세요. 매장 메뉴에 없는 음료(차, 커피, 와인 등)를 곁들임으로 추천하지 마세요.

[오늘 날짜·계절] {today} ({weekday_ko}요일), {season}{weather_line}
[요청] {task}
[최근 4주 인기 메뉴 상위 8개] {json.dumps(top_menus, ensure_ascii=False)}
[매장 정보] {store_info}
[앞선 에이전트 결과 요약] {json.dumps(context, ensure_ascii=False)[:1500]}
{parser.get_format_instructions()}"""
    content = parser.parse(ask_llm(prompt))
    data = content.model_dump()
    cfg = get_config()
    warnings = _check_missing_discount_warning(task, store_info, data.get("warnings", []))
    warnings = _apply_fact_guards(data, store_info, warnings)
    # 6-K2: '예약은 필수 아니지만' 같은 어색한 부정 표현 정리 + 인스타 지역 해시태그(최대 5개) 보장
    for field in _GUARD_TEXT_FIELDS:
        if data.get(field):
            data[field] = _clean_awkward_resv_neg(str(data[field]), store_info)
    if data.get("shorts_script"):
        data["shorts_script"] = [_clean_awkward_resv_neg(str(x), store_info) for x in data["shorts_script"]]
    if data.get("instagram"):
        data["instagram"] = _ensure_region_hashtags(str(data["instagram"]), cfg.get("region_tags") or [])
    warnings.extend(
        _check_unlisted_items(
            [
                data.get("instagram") or "",
                data.get("blog_title") or "",
                data.get("blog_intro") or "",
                *(data.get("shorts_script") or []),
            ],
            store_info,
        )
    )
    warnings = _check_wrong_season_warning(data, season, warnings)
    data["warnings"] = warnings
    return AgentResult(
        agent="content",
        success=True,
        data=data,
        message="홍보 콘텐츠 완료",
    )


def content_fallback(req: dict, err: str) -> AgentResult:
    """LLM 호출 실패 시 매장 설정(store_config)을 반영한 중립적인 기본 한국어 템플릿을 반환한다."""
    store_name = get_store_name()
    cfg = get_config()
    biz_type = str(cfg.get("business_type") or "매장")
    raw_tags = cfg.get("fallback_hashtags") or cfg.get("region_tags") or ["동네맛집", "주말외식"]
    hashtags = " ".join(f"#{str(t).lstrip('#')}" for t in raw_tags[:5])
    data = {
        "instagram": (
            f"✨ 이번 주말도 {store_name}에서 편안한 시간 보내세요!\n"
            f"정성껏 준비한 대표 메뉴가 기다리고 있습니다.\n"
            f"{hashtags}"
        ),
        "blog_title": f"{store_name}, 이번 주말 편안하게 방문해 보세요!",
        "blog_intro": f"소중한 분들과 함께하기 좋은 {biz_type}, {store_name}입니다. 정성껏 준비한 대표 메뉴를 편하게 즐겨보세요.",
        "shorts_script": [
            "(매장 내부 따뜻한 조명 장면) 이번 주말, 기분 좋은 한 끼 생각날 때?",
            "(대표 메뉴 클로즈업) 정성껏 준비한 대표 메뉴",
            f"(테이블 전경) {store_name}에서 만나요!",
        ],
        "image_prompt": "warm evening dining table with signature Korean dishes in a cozy neighborhood restaurant",
        "warnings": [],
        "featured_menus": [],
    }
    return AgentResult(
        agent="content",
        success=True,
        data=data,
        message="기본 템플릿 제공 (폴백)",
        error=err,
    )


# ── 6-G: 블로그 본문 전체 (버튼으로만 호출) ─────────────────────────────
class BlogBody(BaseModel):
    """블로그 본문 구조화 응답 형식"""

    paragraphs: List[str] = Field(description="한국어 네이버 블로그 본문 5~6문단. 각 문단 2~4문장.")
    tags: List[str] = Field(default_factory=list, description="네이버 블로그 태그 5~8개, '#' 없이 한국어 단어")
    warnings: List[str] = Field(default_factory=list, description="매장 정보에 없는 내용을 요청받은 경우 경고")


def _guard_text_list(texts: List[str], store_info: str) -> Tuple[List[str], List[str]]:
    """문장 목록에 6-F 온도·예약 안전장치를 적용하고 (고친 목록, 수정 내역 경고)를 돌려준다."""
    temp_fixed: List[str] = []
    resv_fixed: List[str] = []
    check_resv = not _store_requires_resv(store_info)
    out: List[str] = []
    for t in texts:
        t, f = _fix_temp_text(str(t))
        temp_fixed.extend(f)
        if check_resv:
            t, f = _fix_resv_text(t)
            resv_fixed.extend(f)
        out.append(t)
    warnings: List[str] = []
    if temp_fixed:
        warnings.append("메뉴와 맞지 않는 온도 표현 자동 수정: " + ", ".join(temp_fixed))
    if resv_fixed:
        warnings.append("매장 정보와 다른 예약 표현 자동 수정: " + ", ".join(resv_fixed))
    return out, warnings


# 매장 메뉴에 없을 가능성이 높은 곁들임 품목 (매장 정보에 없으면 경고)
_UNLISTED_ITEMS = ("차 한 잔", "따뜻한 차", "커피", "와인", "막걸리", "칵테일", "위스키", "사케", "피자", "파스타", "스테이크")


def _check_unlisted_items(texts: List[str], store_info: str) -> List[str]:
    """홍보 문구에 매장 정보에 없는 곁들임 품목이 나오면 경고 문구 목록을 돌려준다."""
    joined = "\n".join(str(t) for t in texts)
    found = [w for w in _UNLISTED_ITEMS if w in joined and w not in store_info]
    return [f"매장 정보에 없는 품목 언급(사장님 확인): {', '.join(found)}"] if found else []


_BAD_TAG_WORDS = ("카페", "레스토랑", "이자카야", "브런치")


def _clean_tags(tags: List[str], store_info: str) -> List[str]:
    """매장 성격과 다른 업종·조사 붙은 말·띄어쓰기 포함 태그를 걸러 최대 8개를 돌려준다."""
    return [
        t for t in tags
        if t and " " not in t
        and not any(b in t and b not in store_info for b in _BAD_TAG_WORDS)
        and not t.endswith(("과", "와", "들과", "에서", "으로", "로"))
    ][:8]


def blog_full_agent(req: dict) -> AgentResult:
    """이미 만든 블로그 제목·도입부를 이어받아 5~6문단 본문과 태그를 생성한다.

    req: {"blog_title": str, "blog_intro": str, "featured_menus": list, "instagram": str}
    """
    from langchain_core.output_parsers import PydanticOutputParser

    parser = PydanticOutputParser(pydantic_object=BlogBody)
    store_info = get_store_info()
    top_menus = get_top_menus(days=28, n=8).to_dict(orient="records")
    today = today_kst()
    weekday_ko = "월화수목금토일"[today.weekday()]
    season = _season_ko(today.month)
    weather_brief = _get_weather_brief()
    weather_line = f"\n[날씨 예보] {weather_brief}" if weather_brief else ""

    blog_title = (req.get("blog_title") or "").strip()
    blog_intro = (req.get("blog_intro") or "").strip()
    featured = req.get("featured_menus") or []
    cfg = get_config()
    region_tags = cfg.get("region_tags") or []
    region_tag_hint = ", ".join(region_tags) if region_tags else "지역맛집, 동네맛집"
    biz_type = str(cfg.get("business_type") or "매장")

    prompt = f"""당신은 소상공인 {biz_type}의 네이버 블로그 글을 대신 써 주는 마케터입니다.
아래 [블로그 제목]과 [도입부]를 그대로 이어받아 본문을 완성하세요.

[작성 규칙]
1. 모두 한국어로, 사장님이 직접 쓴 것처럼 친근한 존댓말로 쓰세요. 5~6문단, 각 문단 2~4문장.
2. 1문단은 [도입부]를 다듬어 그대로 시작합니다. 중간 문단은 [강조 메뉴]를 중심으로 메뉴 하나당 한 문단씩 맛·어울리는 곁들임·함께 오기 좋은 자리를 소개합니다. 메뉴 설명은 [매장 정보]에 적힌 내용만 쓰고, 설명이 없는 메뉴는 '최근 많이 찾으시는 메뉴'처럼 사실만 쓰세요. 매장 메뉴에 없는 음료·음식을 곁들임으로 추천하지 마세요.
3. 마지막 문단은 '방문 정보'입니다. [매장 정보]에 적힌 주소·영업시간·주차·예약 방법·전화번호를 **적힌 그대로** 정리하세요. 매장 정보에 없는 항목은 쓰지 마세요. 주소·영업시간·주차·예약·전화번호는 마지막 '방문 정보' 문단에서만 한 번 쓰고, 앞 문단에는 쓰지 마세요.
4. 현재는 {season}({today.month}월)입니다. 다른 계절 표현을 쓰지 마세요. 계절 분위기는 매장·날씨·조명 같은 분위기에만 쓰고 메뉴 자체의 성질을 바꾸지 마세요.
5. 메뉴 앞 온도 수식어는 메뉴 성질과 맞을 때만 쓰세요. 빙수·냉면·생맥주·하이볼에 '따뜻한'을 붙이지 마세요.
6. 메뉴 이름·가격은 [매장 정보]와 [최근 4주 인기 메뉴]에 적힌 그대로만 쓰세요. 없는 메뉴·가격·할인·이벤트를 지어내지 마세요.
7. [매장 정보]의 표현을 바꾸지 마세요. '예약 가능'을 '예약 필수'로 바꾸거나 '필수 아니지만' 같은 어색한 부정 표현을 쓰지 말고, '예약도 가능하니 미리 전화 주세요'처럼 자연스럽게 쓰세요.
8. 과장 광고("최고", "1등" 등) 없이, 손님층·매장 특성도 매장 정보에 있는 것만 쓰세요.
9. tags에는 한국어 태그 5~8개를 '#' 없이 넣으세요. 지역({region_tag_hint} 등)·실제 메뉴 이름·방문 상황(회식장소, 단체모임 등) 중심으로 쓰고, 매장 성격과 다른 업종(카페, 디저트카페, 레스토랑, 이자카야 등)이나 '친구들과'처럼 조사가 붙은 말은 쓰지 마세요.
10. 같은 표현('친구들과', '예약 가능', '따뜻한 분위기' 등)을 여러 문단에 반복하지 마세요. 문단마다 함께 오기 좋은 자리를 다르게(동료 회식, 가족, 연인, 단체 등 매장 정보에 맞는 범위에서) 쓰세요.

[오늘] {today} ({weekday_ko}요일), {season}{weather_line}
[블로그 제목] {blog_title}
[도입부] {blog_intro}
[강조 메뉴] {json.dumps(featured, ensure_ascii=False)}
[최근 4주 인기 메뉴] {json.dumps(top_menus, ensure_ascii=False)}
[매장 정보] {store_info}
{parser.get_format_instructions()}"""

    body = parser.parse(ask_llm(prompt))
    paragraphs = [p.strip() for p in body.paragraphs if str(p).strip()]
    if len(paragraphs) < 3:
        raise ValueError(f"블로그 본문 문단 부족: {len(paragraphs)}개")

    paragraphs, guard_warnings = _guard_text_list(paragraphs, store_info)
    paragraphs = [_clean_awkward_resv_neg(p, store_info) for p in paragraphs]
    warnings = list(body.warnings) + guard_warnings
    warnings = _check_wrong_season_warning({"blog_intro": "\n".join(paragraphs)}, season, warnings)
    warnings.extend(_check_unlisted_items(paragraphs, store_info))
    tags = [t.strip().lstrip("#") for t in body.tags if str(t).strip()][:8]
    tags = _clean_tags(tags, store_info)

    return AgentResult(
        agent="content",
        success=True,
        data={"paragraphs": paragraphs, "tags": tags, "warnings": warnings},
        message="블로그 본문 완료",
    )


def blog_full_fallback(req: dict, err: str) -> AgentResult:
    """본문 생성 실패 시 도입부만 돌려주고 직접 이어 쓰도록 안내한다."""
    intro = (req.get("blog_intro") or "").strip()
    return AgentResult(
        agent="content",
        success=False,
        data={
            "paragraphs": [intro] if intro else [],
            "tags": [],
            "warnings": ["블로그 본문 생성 실패 → 도입부만 제공합니다. 잠시 후 다시 눌러 주세요."],
        },
        message="블로그 본문 실패 (폴백)",
        error=err,
    )
