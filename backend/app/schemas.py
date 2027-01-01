from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    budget_usd: float = Field(default=1.0, gt=0, le=100000)
    owner_email: str | None = Field(default=None, max_length=255)
    webhook_url: str | None = Field(default=None, max_length=500)

    @field_validator("webhook_url")
    @classmethod
    def _webhook_must_be_http(cls, value):
        if value is not None and not value.startswith(("http://", "https://")):
            raise ValueError("webhook_url must start with http:// or https://")
        return value


class ProjectOut(BaseModel):
    id: int
    name: str
    budget_usd: float
    spent_usd: float
    budget_used_pct: float
    webhook_url: str | None = None


class ProjectCreated(ProjectOut):
    api_key: str  # shown once at creation; only its hash is stored


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    max_tokens: int = Field(default=256, ge=1, le=1024)
    # auto = complexity rules decide; cheap/strong force that tier.
    tier: Literal["auto", "cheap", "strong"] = "auto"


class ChatResponse(BaseModel):
    answer: str
    model: str
    provider: str
    tier: str
    routing_reason: str
    cache_hit: bool
    # exact | similarity | None when a provider answered.
    cache_type: str | None = None
    similarity: float | None = None
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    latency_ms: float
    mock: bool


class ApiKeyOut(BaseModel):
    id: int
    project_id: int
    masked_key: str  # prefix plus ellipsis; the full key is never returned again
    revoked: bool
    created_at: str | None = None


class ApiKeyRotated(BaseModel):
    api_key: str  # shown once; only its hash is stored
    key: ApiKeyOut
    revoked_key_id: int


class OpenAIMessage(BaseModel):
    role: str = Field(min_length=1, max_length=40)
    # OpenAI allows a plain string or a list of content parts.
    content: str | list[dict[str, Any]]


class OpenAIChatRequest(BaseModel):
    # "auto"/"cheap"/"strong" route by tier; a catalogue model name pins
    # that model. Anything else is rejected with the valid choices listed.
    model: str = Field(default="auto", min_length=1, max_length=120)
    messages: list[OpenAIMessage] = Field(min_length=1, max_length=100)
    max_tokens: int | None = Field(default=None, ge=1, le=1024)
    temperature: float | None = None  # accepted for compatibility, not used
    # stream=true replies with Server-Sent Events in OpenAI chunk shape.
    stream: bool = False


class ModelPatch(BaseModel):
    """Update a catalogue model: estimated prices and/or enabled state.

    Price changes are stored as a new pricing row, so earlier cost
    estimates keep the prices that were current when they were made.
    """
    input_usd_per_1m: float | None = Field(default=None, ge=0, le=100000)
    output_usd_per_1m: float | None = Field(default=None, ge=0, le=100000)
    enabled: bool | None = None


class PurgeRequests(BaseModel):
    """Delete request-log rows older than this many days."""
    older_than_days: int = Field(ge=0, le=3650)


def _clean_keywords(value):
    if value is None:
        return None
    cleaned = []
    for item in value:
        word = " ".join(str(item).split()).lower()
        if not word:
            raise ValueError("keywords must not be empty")
        if len(word) > 60:
            raise ValueError("each keyword must be at most 60 characters")
        if word not in cleaned:
            cleaned.append(word)
    return cleaned


class RoutingSettingsPatch(BaseModel):
    """Partial update of the routing rules; omitted fields keep their
    current values. Keyword lists replace the stored list wholesale."""
    long_prompt_chars: int | None = Field(default=None, ge=1, le=100000)
    medium_prompt_chars: int | None = Field(default=None, ge=1, le=100000)
    multi_question_count: int | None = Field(default=None, ge=1, le=50)
    strong_score_threshold: int | None = Field(default=None, ge=1, le=20)
    strong_keywords: list[str] | None = Field(default=None, max_length=100)
    cheap_keywords: list[str] | None = Field(default=None, max_length=100)

    @field_validator("strong_keywords", "cheap_keywords")
    @classmethod
    def _keywords_are_clean(cls, value):
        return _clean_keywords(value)
