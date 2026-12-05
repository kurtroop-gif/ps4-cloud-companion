
from typing import Literal

from pydantic import BaseModel, Field


class WebLink(BaseModel):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class PlanChange(BaseModel):
    plan: Literal["free", "pro"]
