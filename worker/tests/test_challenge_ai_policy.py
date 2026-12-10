"""AI-use policy judgement: a negated or hedged sentence must never become a permission."""

import pytest

from worker.challenges.ai_policy import analyze_ai_policy, ground_ai_policies
from worker.challenges.models import ChallengeAIAnalysis, PolicyAssessment

PERMISSIVE = {"ALLOWED", "REQUIRED"}


def _status(text: str) -> str:
    return analyze_ai_policy("테스트 공모전", text).ai_policy.status


@pytest.mark.parametrize(
    "text",
    [
        "생성형 AI 활용 허용 안 함",
        "생성형 AI 활용 허용하지 않음",
        "생성형 AI 활용은 허용되지 않습니다.",
        "AI를 활용한 작품은 출품할 수 없습니다",
        "AI를 활용한 작품은 출품 불가",
        "AI를 활용한 결과물은 접수가 불가합니다",
        "AI 활용 불가",
        "AI 사용을 금지합니다.",
        "생성형 AI를 사용할 수 없습니다.",
        "ChatGPT 사용 금지",
        "인공지능 도구 활용을 전면 금지합니다.",
        "AI 사용은 해서는 안 됩니다.",
    ],
)
def test_explicit_denial_is_prohibited(text):
    assert _status(text) == "PROHIBITED"


@pytest.mark.parametrize(
    "text",
    [
        "AI 사용 가능 여부는 추후 공지",
        "AI 활용 가능 여부는 검토 중입니다",
        "AI 활용 가능한지 문의 바랍니다",
        "AI 활용 허용 예정",
        "AI 활용 필수 여부 미정",
        "생성형 AI 활용 가능?",
        "AI 활용은 필수가 아닙니다",
        "AI 활용 필수 아님",
        "AI 활용 필수는 아니며 자유롭게 선택",
        "AI를 활용한 작품도 응모 가능",
        "AI를 활용한 작품은 감점 처리됩니다",
        "AI를 활용한 작품은 심사에서 제외",
        "AI를 활용한 작품은 수상 대상이 아닙니다",
        "AI 활용 가능성을 제시하는 아이디어",
        "AI 활용 가능한 분야를 조사",
        "AI 사용 금지는 아닙니다",
        "AI 활용을 금지하지 않습니다",
        "AI 사용 금지 여부는 추후 안내",
        "AI 활용 금지 조항 삭제",
        "번역 목적을 제외한 AI 사용 금지",
        "AI 사용 금지. 다만 번역에는 허용",
        "AI 활용 가능. 단, 영상 부문은 제외",
        "AI 활용 가능\n여부는 추후 공지",
        "AI 활용 가능 (주관기관의 사전 승인을 받은 경우)",
        "AI 사용 내역은 제출하지 않아도 됩니다",
    ],
)
def test_negated_or_hedged_text_is_never_permissive(text):
    assert _status(text) == "UNKNOWN"


@pytest.mark.parametrize(
    "text",
    [
        "AI를 활용한 작품은\n출품할 수 없습니다",
        "AI를 활용한\n작품은 출품 불가",
    ],
)
def test_wrapped_lines_are_not_read_as_permission(text):
    assert _status(text) not in PERMISSIVE


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("AI 활용 가능", "ALLOWED"),
        ("생성형 AI 활용이 허용됩니다.", "ALLOWED"),
        ("AI를 활용한 서비스 개발 공모전", "REQUIRED"),
        ("AI를 활용한 작품을 제출해야 합니다.", "REQUIRED"),
        ("AI 활용 가능(단, 사용 내역과 도구를 제출)", "LIMITED"),
        ("AI 활용 가능 부문은 일부에 한함. 그 외 부문은 불가", "LIMITED"),
        ("AI 사용 도구를 명시해야 하며 미명시 시 실격 처리하며 AI 사용 일부 제한", "LIMITED"),
    ],
)
def test_plain_statements_are_still_judged(text, expected):
    assert _status(text) == expected


def test_a_denial_elsewhere_cancels_a_permission():
    result = analyze_ai_policy(
        "테스트 공모전",
        "ChatGPT 등 생성형 AI 활용 가능.\nAI를 활용한 작품은 출품할 수 없습니다.",
    )
    assert result.ai_policy.status not in PERMISSIVE
    assert result.generative_ai.status not in PERMISSIVE


def test_negated_disclosure_is_not_reported_as_required():
    result = analyze_ai_policy(
        "테스트", "AI 사용 내역은 제출하지 않아도 됩니다. 프롬프트 제출 불필요"
    )
    assert result.ai_usage_disclosure_required is False
    assert result.prompt_disclosure_required is False


def _llm(status: str, evidence: str) -> ChallengeAIAnalysis:
    return ChallengeAIAnalysis(
        ai_policy=PolicyAssessment(status=status, confidence=0.9, evidence=evidence)
    )


@pytest.mark.parametrize(
    ("status", "evidence", "source"),
    [
        ("ALLOWED", "AI 활용 가능", "작품을 제출합니다."),
        ("ALLOWED", "AI 활용 가능", "AI 활용 가능 여부는 추후 공지"),
        ("ALLOWED", "생성형 AI 활용", "생성형 AI 활용 허용 안 함"),
        ("REQUIRED", "AI를 활용한 작품", "AI를 활용한 작품은 출품할 수 없습니다"),
        ("ALLOWED", "AI 활용", "AI 활용 아이디어를 모집합니다"),
        ("PROHIBITED", "AI 사용 금지", "AI 사용 금지는 아닙니다"),
        ("ALLOWED", "AI 활용 가능", "AI 활용 가능.\nAI 생성물은 출품 불가"),
    ],
)
def test_llm_judgement_must_be_backed_by_the_source(status, evidence, source):
    assert ground_ai_policies(_llm(status, evidence), source).ai_policy.status == "UNKNOWN"


@pytest.mark.parametrize(
    ("status", "evidence", "source"),
    [
        ("ALLOWED", "AI 활용 가능", "참가자는 AI 활용 가능합니다."),
        ("PROHIBITED", "AI 사용 금지", "AI 사용 금지"),
        ("REQUIRED", "AI 활용 필수", "생성형 AI 활용 필수"),
        ("LIMITED", "사용 도구를 제출 문서에 명시", "AI 사용 도구를 제출 문서에 명시"),
    ],
)
def test_llm_judgement_quoting_a_clear_sentence_is_kept(status, evidence, source):
    assert ground_ai_policies(_llm(status, evidence), source).ai_policy.status == status
