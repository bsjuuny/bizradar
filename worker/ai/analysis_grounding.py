"""Deterministic clean-up of an LLM ProjectExtraction against the text it was given.

The analysis prompt only ever sees notice metadata (title, organization, budget,
procurement class - see worker/jobs/analyze_job.py::_build_prompt_text), never the RFP
body. Asked for technologies, qualifications and experience anyway, qwen3.5:9b invented
them: a 2026-10-30 audit of 4,024 analyses found required_qualifications on 1,529 (38%),
technologies on 492 and min_experience_years on 70 - none of which the input contained.
Those values feed the match score (worker/matching/engine.py) and the market stats page,
so a made-up "정보보호관리체계 인증" zeroes a company's qualification score for no reason.

Rule here: a list item or number survives only if it literally appears in the source
text. With metadata-only input that empties most fields, which is the honest answer -
"not stated" scores full points in the match engine, the same benefit of the doubt it
gives any notice that states no requirement.

project_type gets title-keyword rules ahead of the model. The same audit found the model
labelled anything containing "AI" as AI_ML (779 of 899 - including 행사, 박람회, 교육 and
개인정보 영향평가 notices) and 감리 notices as AI_ML/OTHER/SYSTEM_BUILD (87 of 182 as
AI_ML). Keywords only override when they are unambiguous; otherwise the model's answer
stands, except AI_ML without any AI word in the title.
"""

from __future__ import annotations

import re

from worker.ai.schemas import ProjectExtraction, ProjectType

# Checked in this order; first hit wins. Events first, so "AI·SW마에스트로 수료식
# 행사용역" is an event, not an AI project - unless the title also builds a system
# ("유등축제 AI플랫폼 개발", "사이버연수원 클라우드 서비스 전환"), then the model decides.
# 행사 not inside 이행사업/여행사; 연수 not 연수원.
_EVENT_PATTERN = re.compile(
    r"(?<![이여])행사|박람회|수료식|연수(?!원)|축제|시상식|세미나(?!실)|포럼|경진대회"
)
# "제작" is left out: 부스 제작, 영상 제작 are part of running an event.
_SYSTEM_BUILD_KEYWORDS = ("구축", "개발", "고도화", "전환", "도입")
_CONSULTING_KEYWORDS = (
    "감리",
    "영향평가",
    "컨설팅",
    "전략수립",
    "전략 수립",
    "정보화전략",
    "ISP",
    "ISMP",
    "BPR",
    "마스터플랜",
)
_MAINTENANCE_KEYWORDS = ("유지보수", "유지관리")
# A title that also builds/buys something is not pure maintenance ("구축 및 유지관리").
_BUILD_KEYWORDS = ("구축", "개발", "고도화", "구입", "구매", "도입", "전환", "제작")
# Appearing in the title isn't enough for a qualification: the 2026-10-30 data had
# "재공고" and "SW임차" pass a plain substring check. A real one names what it is.
_QUALIFICATION_MARKERS = ("인증", "등록", "면허", "자격", "실적", "허가", "지정")
# ...and the source has to talk about the bidder. "ISMS-P 인증 대응 시스템 구축" names
# what is delivered, not what a bidder must hold.
_BIDDER_REQUIREMENT_CUES = ("참가자격", "자격요건", "입찰자격", "보유", "등록업체", "이상")

# "AI" as its own token - not inside a Latin word (MAIN, KAIST, FAIR). Korean on either
# side is fine ("지역AI신뢰성", "AIㆍ디지털"), and so are AI-prefixed acronyms (AIoT, AIDT,
# AISW) - a lowercase letter after it is what marks a word like "Aim".
_AI_PATTERN = re.compile(
    r"(?<![A-Za-z])AI(?:oT)?(?![a-z])|인공지능|머신러닝|딥러닝|(?<![A-Za-z])LLM(?![A-Za-z])|생성형|챗봇"
)


def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
    return any(k in text for k in keywords)


def rule_project_type(title: str) -> ProjectType | None:
    """The project type the title alone settles, or None when the model should decide."""
    if _EVENT_PATTERN.search(title) and not _contains_any(title, _SYSTEM_BUILD_KEYWORDS):
        return "OTHER"
    if _contains_any(title, _CONSULTING_KEYWORDS):
        return "CONSULTING"
    if _contains_any(title, _MAINTENANCE_KEYWORDS) and not _contains_any(title, _BUILD_KEYWORDS):
        return "MAINTENANCE"
    return None


def _fallback_without_ai(title: str) -> ProjectType:
    return "SYSTEM_BUILD" if _contains_any(title, _BUILD_KEYWORDS) else "OTHER"


def resolve_project_type(title: str, model_type: ProjectType) -> ProjectType:
    ruled = rule_project_type(title)
    if ruled is not None:
        return ruled
    if model_type == "AI_ML" and not _AI_PATTERN.search(title):
        return _fallback_without_ai(title)
    return model_type


def _norm(text: str) -> str:
    return "".join(text.split()).lower()


def _grounded(items: list[str], source: str) -> list[str]:
    return [item for item in items if item.strip() and _norm(item) in source]


def _technology_stated(name: str, source_text: str, source: str) -> bool:
    name = name.strip()
    if not name:
        return False
    if name.isascii():
        # "Go" is not in "Google", "Java" is not in "JavaScript".
        pattern = r"\s*".join(re.escape(part) for part in name.split())
        return (
            re.search(rf"(?<![A-Za-z0-9]){pattern}(?![A-Za-z0-9])", source_text, re.IGNORECASE)
            is not None
        )
    return _norm(name) in source


def _qualification_stated(item: str, source: str) -> bool:
    return (
        _contains_any(item, _QUALIFICATION_MARKERS)
        and _norm(item) not in _QUALIFICATION_MARKERS
        and _contains_any(source, _BIDDER_REQUIREMENT_CUES)
    )


def _experience_stated(years: int, source_text: str) -> bool:
    # "3년 이상" / "경력 3년" - not a contract term ("유지보수(3년)", "3년간") nor the tail
    # of a year like "2028년".
    return (
        re.search(rf"(?<!\d){years}\s*년\s*이상", source_text) is not None
        or re.search(rf"(?:경력|실적)\s*{years}\s*년", source_text) is not None
    )


def ground_extraction(
    extraction: ProjectExtraction, *, title: str, source_text: str
) -> ProjectExtraction:
    source = _norm(source_text)
    years = extraction.min_experience_years
    return extraction.model_copy(
        update={
            "project_type": resolve_project_type(title, extraction.project_type),
            "technologies": [
                t
                for t in extraction.technologies
                if _technology_stated(t.name, source_text, source)
            ],
            "required_roles": _grounded(extraction.required_roles, source),
            "requirements": _grounded(extraction.requirements, source),
            "risks": _grounded(extraction.risks, source),
            "required_qualifications": [
                q
                for q in _grounded(extraction.required_qualifications, source)
                if _qualification_stated(q, source)
            ],
            "min_experience_years": (
                years if years is not None and _experience_stated(years, source_text) else None
            ),
        }
    )
