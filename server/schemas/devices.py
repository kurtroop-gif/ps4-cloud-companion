
from pydantic import BaseModel, ConfigDict, Field, field_validator


class DeviceInit(BaseModel):
    console_name: str | None = Field(default=None, max_length=100)

class ConsoleProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    ps4_user_id: int = Field(ge=1, le=2**31 - 1)
    ps4_user_name: str = Field(min_length=1, max_length=64)
    account_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")

    @field_validator("ps4_user_name")
    @classmethod
    def valid_name(cls, value):
        if any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError("Invalid profile name")
        return value
