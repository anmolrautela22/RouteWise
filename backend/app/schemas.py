from typing import Literal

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
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    latency_ms: float
    mock: bool
