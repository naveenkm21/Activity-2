"""Request/response schemas. Secrets are never part of any response model."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator


class RegisterIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=72)

    @field_validator("password")
    @classmethod
    def strong(cls, v: str) -> str:
        if not (re.search(r"[A-Za-z]", v) and re.search(r"\d", v)):
            raise ValueError("password must contain letters and digits")
        if len(v.encode("utf-8")) > 72:
            raise ValueError("password is too long")
        return v


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UserOut(BaseModel):
    id: str
    email: str
    full_name: str
    created_at: str
    preferences: dict


class ProfileIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=72)

    @field_validator("new_password")
    @classmethod
    def strong(cls, v: str) -> str:
        return RegisterIn.strong(v)


class PipelineIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)


class SampleIn(BaseModel):
    scenario_id: str = Field(min_length=3, max_length=80)


class EdgeIn(BaseModel):
    upstream: str = Field(min_length=1, max_length=200)
    downstream: str = Field(min_length=1, max_length=200)


class LLMSettingsIn(BaseModel):
    provider: Literal["none", "ollama", "openai_compatible"]
    model: str = Field(min_length=1, max_length=120)
    base_url: str | None = Field(default=None, max_length=300)

    @field_validator("base_url")
    @classmethod
    def url(cls, v: str | None) -> str | None:
        if v and not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{2,5})?(/[A-Za-z0-9._~/\-]*)?", v):
            raise ValueError("base_url must be an http(s) URL")
        return v


class PreferencesIn(BaseModel):
    default_mode: Literal["full", "no_dependency_graph", "no_dependency_retrieval", "no_correlation", "no_validation"] = "full"
    retrieval_top_k: int = Field(default=8, ge=3, le=20)
    use_llm: bool = True


class ExperimentIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    modes: list[str] = Field(min_length=1, max_length=10)
    scenario_ids: list[str] = Field(min_length=1, max_length=50)
    use_llm: bool = False
