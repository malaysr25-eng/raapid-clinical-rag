"""The contracts: what the model must return at each step, and what the service returns to the caller."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- What the model returns (one step of the loop) ----

class ToolArguments(Strict):
    query: str | None = Field(default=None, description="icd10_lookup: a code such as N18.32, or a condition in words")
    member_id: str | None = Field(default=None, description="check_eligibility: for example MBR-1001")
    service_date: str | None = Field(default=None, description="check_eligibility: YYYY-MM-DD")
    expression: str | None = Field(default=None, description="calculate: arithmetic only, for example 81.4 / 1.62 ** 2")


class ToolRequest(Strict):
    name: Literal["icd10_lookup", "check_eligibility", "calculate"]
    arguments: ToolArguments


class Quote(Strict):
    source_id: str = Field(description="A chunk id from CONTEXT, or a tool result id such as tool-1")
    quote: str = Field(description="Words copied exactly from that source, at most 30 words")


class DraftClaim(Strict):
    text: str = Field(description="One factual sentence that answers part of the question")
    sources: list[Quote]


class ModelStep(Strict):
    """Either ask for tools, or finish."""
    action: Literal["call_tools", "finish"]
    tool_calls: list[ToolRequest] = []
    support: Literal["full", "partial", "none"] | None = Field(
        default=None, description="finish: how much of the question the sources answer")
    claims: list[DraftClaim] = []
    missing_information: list[str] = Field(default=[], description="What a reviewer would need that is not in the sources")
    model_confidence: Literal["high", "medium", "low"] | None = None


# ---- What the service returns ----

class Citation(Strict):
    number: int
    source_id: str
    source_type: Literal["document", "tool"]
    title: str
    section: str | None
    quote: str


class Claim(Strict):
    text: str
    citations: list[int] = Field(min_length=1)


class ToolRun(Strict):
    id: str
    name: str
    arguments: dict
    status: Literal["ok", "not_found", "invalid", "timeout", "error"]
    result: dict
    ms: int


class Confidence(Strict):
    level: Literal["high", "medium", "low", "none"]
    score: float = Field(ge=0, le=1)
    reasons: list[str]


class HumanReview(Strict):
    required: bool
    reasons: list[str]


class Passage(Strict):
    chunk_id: str
    doc_id: str
    title: str
    section: str
    score: float
    text: str


class Telemetry(Strict):
    request_id: str
    prompt_version: str
    model: str | None
    model_calls: int
    repairs: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    latency_ms: int
    errors: list[str]


class Answer(Strict):
    status: Literal["answered", "partial", "refused", "unavailable"]
    answer: str
    claims: list[Claim]
    citations: list[Citation]
    tool_runs: list[ToolRun]
    missing_information: list[str]
    confidence: Confidence
    human_review: HumanReview
    retrieved: list[Passage]
    telemetry: Telemetry


class AskRequest(Strict):
    query: str = Field(min_length=3, max_length=600)
    prompt_version: Literal["v1", "v2", "v3"] = "v3"
