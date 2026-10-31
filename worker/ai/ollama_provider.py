"""Ollama-backed AIProvider - local-only, never called from Railway (docs/ARCHITECTURE.md).

Methods are declared `async` to match the AIProvider interface, but the HTTP call
underneath is a plain sync httpx.Client, not httpx.AsyncClient: a local Ollama instance
serves one generation at a time regardless, so concurrent requests wouldn't be faster,
just queued - there's no real concurrency to gain by making the I/O actually async here.

Verified live before this shipped (2026-08-07): a single extract_project call against
qwen3:8b on CPU took ~61s and produced valid, schema-conforming JSON with correct Korean
text - see docs/DATA_PIPELINE.md and docs/VERIFICATION_REPORT.md.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from pydantic import ValidationError

from worker.ai.base import AIProvider, AIProviderError
from worker.ai.schemas import ProjectExtraction
from worker.challenges.models import ChallengeAIAnalysis
from worker.config import Settings, get_settings

logger = logging.getLogger(__name__)

# v3 bounded array lengths; v4 dedupes list fields (schemas.py); v5 says the input is
# metadata only and adds 조달분류 (output is also grounded - ai/analysis_grounding.py)
PROMPT_VERSION = "v5"
CHALLENGE_PROMPT_VERSION = "challenge-v1"
# A single call was observed at ~61s on CPU; leave generous headroom rather than
# guessing at a "safe" lower number that might flake on a slower run.
REQUEST_TIMEOUT_SECONDS = 300.0

# Every array field has maxItems. Without it, a live run produced a genuine repetition
# loop: required_qualifications came back with the same certification name duplicated
# ~15 times before the string got cut off mid-word - schema-valid (list[str] has no
# length constraint) but useless, and the next real item then timed out at 300s, almost
# certainly the same failure mode costing enough extra generation time to blow the
# budget. Bounding array length is a direct mitigation, not a guess.
_PROJECT_EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "project_type": {
            "type": "string",
            "enum": [
                "SYSTEM_BUILD",
                "MAINTENANCE",
                "CONSULTING",
                "DATA_ANALYTICS",
                "AI_ML",
                "INFRASTRUCTURE",
                "OTHER",
            ],
        },
        "technologies": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "confidence": {"type": "number"},
                    "evidence": {"type": "string"},
                },
                "required": ["name", "confidence", "evidence"],
            },
        },
        "required_roles": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        "requirements": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        "risks": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        "summary": {"type": "string"},
        "min_experience_years": {"type": ["integer", "null"]},
        "required_qualifications": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
    },
    "required": ["project_type", "summary"],
}

_POLICY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {
            "type": "string",
            "enum": ["REQUIRED", "ALLOWED", "LIMITED", "PROHIBITED", "UNKNOWN"],
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "evidence": {"type": ["string", "null"]},
        "source_section": {"type": ["string", "null"]},
        "reason": {"type": ["string", "null"]},
    },
    "required": ["status", "confidence", "evidence"],
}

_CHALLENGE_ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "challenge_type": {
            "type": "string",
            "enum": [
                "CONTEST",
                "HACKATHON",
                "AI_COMPETITION",
                "DATA_COMPETITION",
                "DEV_COMPETITION",
                "IDEA_COMPETITION",
                "STARTUP_COMPETITION",
                "AWARD",
                "PUBLIC_DATA_COMPETITION",
                "OTHER",
            ],
        },
        "ai_policy": _POLICY_SCHEMA,
        "ai_coding": _POLICY_SCHEMA,
        "generative_ai": _POLICY_SCHEMA,
        "ai_image": _POLICY_SCHEMA,
        "ai_video": _POLICY_SCHEMA,
        "ai_audio": _POLICY_SCHEMA,
        "external_ai_api": _POLICY_SCHEMA,
        "prompt_disclosure_required": {"type": "boolean"},
        "ai_usage_disclosure_required": {"type": "boolean"},
    },
    "required": [
        "challenge_type",
        "ai_policy",
        "ai_coding",
        "generative_ai",
        "ai_image",
        "ai_video",
        "ai_audio",
        "external_ai_api",
        "prompt_disclosure_required",
        "ai_usage_disclosure_required",
    ],
}


def _json_object(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = text.removeprefix("```json").removeprefix("```")
        text = text.removesuffix("```").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise json.JSONDecodeError("No JSON object found", text, 0)
    return text[start : end + 1]


class OllamaProvider(AIProvider):
    def __init__(
        self, settings: Settings | None = None, client: httpx.Client | None = None
    ) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self._owns_client = client is None

    def __enter__(self) -> OllamaProvider:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def _get_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)
        return self._client

    def get_model_digest(self) -> str | None:
        """Short digest for the configured model, for provenance tracking
        (project_analyses.model_version) - not a semantic version, Ollama doesn't have
        one; a content digest is the closest honest equivalent."""
        try:
            resp = self._get_client().get(f"{self.settings.ollama_base_url}/api/tags")
            resp.raise_for_status()
            for model in resp.json().get("models", []):
                if model.get("name") == self.settings.ollama_model:
                    digest = model.get("digest", "")
                    return digest[:12] or None
        except httpx.HTTPError:
            logger.warning("ollama: could not fetch model digest", exc_info=True)
        return None

    def _generate(self, prompt: str, schema: dict[str, Any]) -> str:
        # think=False is required, not optional, for a thinking-capable model (verified
        # live against qwen3.5:9b 2026-08-26): with structured `format` and thinking left
        # on, the model puts its entire JSON answer inside the `thinking` field and
        # leaves `response` empty - every single call fails "no 'response' field" even
        # though the model produced a valid answer. Setting think=False moves the same
        # output back into `response` where the rest of this class expects it.
        resp = self._get_client().post(
            f"{self.settings.ollama_base_url}/api/generate",
            json={
                "model": self.settings.ollama_model,
                "prompt": prompt,
                "format": schema,
                "think": False,
                "stream": False,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        response_text = data.get("response")
        if not response_text:
            raise AIProviderError(f"Ollama returned no 'response' field: {list(data.keys())}")
        return response_text

    def _extract_with_repair(self, prompt: str) -> ProjectExtraction:
        raw = self._generate(prompt, _PROJECT_EXTRACTION_SCHEMA)
        try:
            return ProjectExtraction.model_validate_json(raw)
        except (ValidationError, json.JSONDecodeError) as first_error:
            logger.warning(
                "ollama: validation failed, attempting one repair",
                extra={"error": str(first_error)},
            )
            repair_prompt = (
                f"{prompt}\n\n이전 응답이 스키마와 맞지 않았다 ({first_error}). "
                "다시 올바른 JSON으로만 답하라."
            )
            raw_retry = self._generate(repair_prompt, _PROJECT_EXTRACTION_SCHEMA)
            try:
                return ProjectExtraction.model_validate_json(raw_retry)
            except (ValidationError, json.JSONDecodeError) as second_error:
                raise AIProviderError(
                    f"Ollama output failed validation twice: {second_error}"
                ) from second_error

    async def extract_project(self, text: str) -> ProjectExtraction:
        prompt = (
            "다음은 공공 입찰공고의 목록 정보(공고명·기관·조달분류·예산)뿐이며 "
            "제안요청서 본문은 없다. 이 정보만으로 JSON으로 답하라. "
            "technologies에는 아래 글에 그 이름이 그대로 적힌 기술만 넣어라. "
            "min_experience_years, required_qualifications, requirements, risks, "
            "required_roles는 아래 글에 그대로 적혀 있을 때만 채우고, "
            "아니면 null 또는 빈 배열로 두라. 일반적인 공공 사업 관행으로 추측하지 마라. "
            "project_type은 공고명이 무엇을 하는 사업인지로 하나 고르라. "
            "SYSTEM_BUILD=시스템·플랫폼·기능의 구축·개발·고도화·도입, "
            "MAINTENANCE=운영·유지관리, CONSULTING=감리·ISP·ISMP·컨설팅·조사연구, "
            "DATA_ANALYTICS=데이터 구축·분석, AI_ML=AI 모델이나 AI 서비스 자체를 만드는 사업, "
            "INFRASTRUCTURE=서버·네트워크·장비·보안 인프라, OTHER=행사·교육 등 그 밖. "
            "공고명에 AI라는 낱말이 있다고 AI_ML로 정하지 마라. "
            "summary는 공고명을 한 문장으로 풀어 쓰고 없는 내용을 덧붙이지 마라. "
            "모든 배열 항목은 서로 중복되지 않아야 하며 각 배열은 최대 5개까지만 포함하라.\n\n"
            f"{text}"
        )
        return self._extract_with_repair(prompt)

    def _analyze_challenge_with_repair(self, prompt: str) -> ChallengeAIAnalysis:
        raw = self._generate(prompt, _CHALLENGE_ANALYSIS_SCHEMA)
        try:
            return ChallengeAIAnalysis.model_validate_json(_json_object(raw))
        except (ValidationError, json.JSONDecodeError) as first_error:
            repair_prompt = (
                f"{prompt}\n\n이전 응답이 스키마 검증에 실패했습니다: {first_error}. "
                "설명 없이 올바른 JSON 객체만 다시 반환하세요."
            )
            raw_retry = self._generate(repair_prompt, _CHALLENGE_ANALYSIS_SCHEMA)
            try:
                return ChallengeAIAnalysis.model_validate_json(_json_object(raw_retry))
            except (ValidationError, json.JSONDecodeError) as second_error:
                raise AIProviderError(
                    f"Challenge analysis failed validation twice: {second_error}"
                ) from second_error

    async def analyze_challenge(self, text: str) -> ChallengeAIAnalysis:
        prompt = (
            "다음 공모전 원문에서 명시적으로 확인되는 정보만 JSON으로 추출하세요. "
            "AI 사용 규정이 없거나 애매하면 반드시 UNKNOWN으로 두고 evidence는 null로 하세요. "
            "허용을 추측하지 마세요. evidence는 원문의 짧은 근거 문장을 그대로 사용하세요. "
            "AI 전체, AI 코딩, 생성형 AI, 이미지, 영상, 음성, 외부 AI API를 각각 판정하세요.\n\n"
            f"{text}"
        )
        return self._analyze_challenge_with_repair(prompt)

    async def classify_project(self, text: str) -> str:
        # Delegates to extract_project rather than a separate prompt: nothing in this
        # pipeline calls classify_project standalone yet (the rule filter, not the LLM,
        # does NON_IT/LIKELY_IT/UNKNOWN - see worker/ai/rule_filter.py), so a second,
        # untested prompt/schema for a code path nothing exercises isn't worth building.
        extraction = await self.extract_project(text)
        return extraction.project_type

    async def summarize_project(self, text: str) -> str:
        extraction = await self.extract_project(text)
        return extraction.summary

    async def extract_support_conditions(self, text: str) -> dict[str, Any]:
        raise NotImplementedError(
            "extract_support_conditions is Phase 6 (BizInfo/K-Startup) - not implemented yet"
        )
