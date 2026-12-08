from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Source(BaseModel):
    id: str
    url: str
    title: str
    kind: Literal["website", "news", "fixture"]
    text: str


class Signal(BaseModel):
    title: str
    detail: str
    source_id: str
    quote: str = Field(description="Verbatim text from the source that supports the signal")
    grounded: bool = False


class Research(BaseModel):
    domain: str
    company_name: str
    summary: str
    industry: str
    employee_estimate: str | None = None
    signals: list[Signal]
    sources: list[Source]
    model: str
    cost_usd: float
    latency_s: float

    @property
    def grounded_signals(self) -> list[Signal]:
        return [s for s in self.signals if s.grounded]

    def source(self, source_id: str) -> Source | None:
        return next((s for s in self.sources if s.id == source_id), None)


class CriterionScore(BaseModel):
    name: str
    weight: float
    score: float = Field(ge=0, le=1)
    reasoning: str


class FitScore(BaseModel):
    domain: str
    score: int = Field(ge=0, le=100)
    tier: Literal["A", "B", "C"]
    criteria: list[CriterionScore]
    summary: str
    model: str
    cost_usd: float
    latency_s: float


class Contact(BaseModel):
    first_name: str
    last_name: str
    title: str
    email: str | None
    company: str
    domain: str
    synthetic: bool = True

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class Opener(BaseModel):
    contact_email: str | None
    text: str
    signal_index: int
    signal_title: str
    grounded: bool
    issues: list[str] = []
    model: str
    cost_usd: float


class Email(BaseModel):
    to: str
    subject: str
    body: str