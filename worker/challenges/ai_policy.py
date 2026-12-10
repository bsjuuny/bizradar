"""Conservative rule fallback for Challenge AI-use policies.

A permission shown to a participant can get an entry disqualified, so every doubt resolves
to UNKNOWN: negated, hedged or conditional sentences never become ALLOWED or REQUIRED, and
PROHIBITED needs a denial attached directly to AI use.
"""

from __future__ import annotations

import re

from worker.challenges.models import ChallengeAIAnalysis, PolicyAssessment, PolicyStatus
from worker.challenges.parsers import classify_challenge_type, normalize_whitespace

_AI = r"(?:AI|인공지능|ChatGPT|챗\s*GPT|Claude|Gemini|Copilot|LLM)"
_USE = (
    rf"(?:생성형\s*)?{_AI}(?:\s*등)?(?:\s*(?:생성형\s*)?(?:AI|인공지능))?"
    r"(?:\s*(?:도구|기술|서비스|프로그램))?(?:\s*등)?(?:의|를|을)?\s*(?:사용|활용|이용)"
)
_DENY = (
    r"(?:은|는|이|을|를)?\s*(?:전면\s*|일체\s*|절대\s*)?"
    r"(?:금지|불허|불가|(?:허용|인정)\s*(?:안\s*(?:함|됨|됩)|(?:하|되)지\s*(?:않|아니))"
    r"|(?:하실|할)\s*수\s*없|해서는\s*안|하면\s*안|안\s*(?:됨|됩))"
)
_ENTRY = r"(?:작품|서비스|결과물|콘텐츠|출품작|산출물)"

_PATTERNS: dict[PolicyStatus, tuple[str, ...]] = {
    "PROHIBITED": (
        _USE + _DENY,
        rf"{_AI}\s*(?:를\s*|을\s*)?(?:사용|활용|이용)한\s*{_ENTRY}(?:은|는|의)?\s*"
        r"(?:출품|응모|접수|제출|참가)(?:은|는|이|가)?\s*(?:할\s*수\s*없|불가|금지)",
    ),
    "REQUIRED": (
        r"(?:생성형\s*)?AI\s*(?:도구\s*)?(?:사용|활용)\s*(?:이\s*)?필수",
        # Only when the sentence asks for such entries - not "…한 작품은/도 …".
        rf"(?:AI|인공지능)\s*(?:를\s*)?활용한\s*{_ENTRY}"
        r"(?:\s*(?:개발|제작|기획|아이디어))*\s*(?:을\s*|를\s*)?"
        r"(?:공모|모집|(?:(?:개발|제작|출품|제출|응모)\s*)?(?:해야|하여야))",
    ),
    "LIMITED": (
        r"AI\s*(?:사용|활용).{0,30}(?:범위|도구|내역).{0,20}(?:명시|제출|공개)",
        r"AI\s*(?:사용|활용).{0,20}(?:일부|제한|조건부)",
    ),
    "ALLOWED": (
        # "가능성", "가능한 분야" describe an idea, not a permission.
        r"(?:생성형\s*)?AI\s*(?:도구\s*)?(?:사용|활용)\s*(?:은\s*|이\s*)?(?:가능|허용)"
        r"(?!성|한|할|하게|되는)",
    ),
}

# Not decided yet, or a question.
_UNCERTAIN = re.compile(
    r"추후|미정|여부|검토|문의|예정|논의|협의|별도\s*(?:공지|안내|통보)|상이|다를\s*수"
    r"|인지|할지|될지|[?？]"
)
# Negation that changes what a "사용/활용 …" sentence means.
_NEGATION = re.compile(
    r"않|아니|아님|아닙|없|못\s*(?:함|합|해|한)|(?<![가-힣])안\s*(?:함|됨|됩|돼|되|된|할|합|해)"
    r"|(?<![제방답초])안(?:함|됨|돼)|불필요|면제"
)
_DENIAL = re.compile(r"금지|불허|불가|불인정|제외|감점|실격|취소|탈락|지양|삼가")
# Permission that only holds for some people, parts or circumstances.
_CONDITION = re.compile(
    r"다만|(?<![가-힣])단\s*[,:]|경우|한하|한해|에\s*한|일부|제한|조건|승인|허가를|부문"
)
_DOUBLE_NEGATION = re.compile(
    r"(?:금지|불허|불가|불가능).{0,12}?(?:않|아니|아님|아닙|없|해제|폐지|삭제|완화)"
)
_EXCEPTION = re.compile(r"다만|(?<![가-힣])단\s*[,:]|제외|이외|외에|일부|경우|한하|한해")
_QUALIFIER_START = re.compile(r"^\W*(?:단\s*[,:]|다만|그러나|하지만|여부)")
_DANGLING_END = re.compile(r"(?:은|는|을|를|의|한|및|또는|,)$")


def _sentences(text: str) -> list[str]:
    parts = [
        normalize_whitespace(part)
        for part in re.split(r"[\n。]|(?<=[.!?])\s+", text)
        if part.strip()
    ]
    # A wrapped line or a "단, …" clause belongs to the sentence it qualifies.
    merged: list[str] = []
    for part in parts:
        if merged and (_QUALIFIER_START.search(part) or _DANGLING_END.search(merged[-1])):
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


def _plain_prohibition(line: str) -> bool:
    return not (_UNCERTAIN.search(line) or _DOUBLE_NEGATION.search(line) or _EXCEPTION.search(line))


def _holds(line: str, status: PolicyStatus) -> bool:
    """False when something else in the sentence undermines the matched status."""
    if status == "PROHIBITED":
        return _plain_prohibition(line)
    if _UNCERTAIN.search(line) or _NEGATION.search(line):
        return False
    if status == "LIMITED":
        return True
    return not (_DENIAL.search(line) or _CONDITION.search(line))


def _casts_doubt(line: str) -> bool:
    """An AI-use sentence that denies or questions something cancels permissions elsewhere."""
    if not re.search(_AI, line, re.I) or not re.search(r"사용|활용|이용|출품|응모|생성물", line):
        return False
    return bool(_UNCERTAIN.search(line) or _NEGATION.search(line) or _DENIAL.search(line))


def _assess(sentences: list[str], *, doubted: bool, topic: str | None = None) -> PolicyAssessment:
    candidates = sentences
    if topic:
        topic_re = re.compile(topic, re.I)
        candidates = [line for line in candidates if topic_re.search(line)]
    found: dict[PolicyStatus, str] = {}
    statuses: tuple[PolicyStatus, ...] = ("PROHIBITED", "REQUIRED", "LIMITED", "ALLOWED")
    for status in statuses:
        for pattern in _PATTERNS[status]:
            compiled = re.compile(pattern, re.I)
            line = next(
                (c for c in candidates if compiled.search(c) and _holds(c, status)),
                None,
            )
            if line is not None:
                found[status] = line
                break
    permissive = "REQUIRED" in found or "ALLOWED" in found
    if "PROHIBITED" in found and (permissive or "LIMITED" in found):
        return PolicyAssessment()  # the notice contradicts itself
    if doubted:
        found.pop("REQUIRED", None)
        found.pop("ALLOWED", None)
    for status in statuses:
        if status in found:
            line = found[status]
            section = line.split(":", 1)[0] if ":" in line else None
            return PolicyAssessment(
                status=status,
                confidence=0.95,
                evidence=line[:500],
                source_section=section[:100] if section else None,
                reason="명시적 규정 문구와 일치",
            )
    return PolicyAssessment()


def _asks_to_disclose(sentences: list[str], pattern: str) -> bool:
    compiled = re.compile(pattern, re.I)
    return any(
        compiled.search(line) and not (_UNCERTAIN.search(line) or _NEGATION.search(line))
        for line in sentences
    )


_QUOTE_NEEDS: dict[PolicyStatus, str] = {
    "PROHIBITED": r"금지|불허|불가|없|않|안\s*(?:함|됨|됩)",
    "REQUIRED": r"필수|해야|하여야|반드시",
    "LIMITED": r"제한|일부|조건|명시|제출|공개|표기|범위|한해|한하|승인",
    "ALLOWED": r"가능|허용|수\s*있|자유",
}


def ground_ai_policies(analysis: ChallengeAIAnalysis, source_text: str) -> ChallengeAIAnalysis:
    """Downgrade model judgements the notice text itself does not plainly support."""
    sentences = _sentences(source_text)
    doubted = any(_casts_doubt(line) for line in sentences)
    updates: dict[str, PolicyAssessment] = {}
    for name, value in analysis:
        if not isinstance(value, PolicyAssessment) or value.status == "UNKNOWN":
            continue
        quote = re.sub(r"\s+", "", value.evidence or "")
        hosts = [line for line in sentences if quote and quote in re.sub(r"\s+", "", line)]
        supported = bool(hosts) and all(
            _holds(line, value.status) and re.search(_QUOTE_NEEDS[value.status], line)
            for line in hosts
        )
        if not supported or (doubted and value.status in ("ALLOWED", "REQUIRED")):
            updates[name] = PolicyAssessment()
    return analysis.model_copy(update=updates)


def analyze_ai_policy(title: str, original_text: str) -> ChallengeAIAnalysis:
    sentences = _sentences(f"{title}\n{original_text}")
    doubted = any(_casts_doubt(line) for line in sentences)

    def assess(topic: str | None = None) -> PolicyAssessment:
        return _assess(sentences, doubted=doubted, topic=topic)

    return ChallengeAIAnalysis(
        challenge_type=classify_challenge_type(title, original_text),
        ai_policy=assess(),
        ai_coding=assess(r"AI\s*(?:코딩|coding)|코드\s*생성|Copilot"),
        generative_ai=assess(r"생성형\s*AI|ChatGPT|Claude|Gemini"),
        ai_image=assess(r"AI\s*(?:이미지|그림)|이미지\s*생성"),
        ai_video=assess(r"AI\s*(?:영상|비디오)|영상\s*생성"),
        ai_audio=assess(r"AI\s*(?:음성|오디오|음악)|음성\s*생성"),
        external_ai_api=assess(r"외부\s*(?:AI\s*)?API|OpenAI\s*API"),
        prompt_disclosure_required=_asks_to_disclose(
            sentences, r"프롬프트.{0,20}(?:명시|공개|제출)"
        ),
        ai_usage_disclosure_required=_asks_to_disclose(
            sentences, r"AI\s*(?:사용|활용).{0,30}(?:명시|공개|제출)"
        ),
    )
