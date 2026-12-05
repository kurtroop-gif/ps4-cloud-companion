
from fastapi import HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)


class SaveMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    game_title: str | None = Field(default=None, max_length=200)
    save_subtitle: str | None = Field(default=None, max_length=200)
    dir_name: str | None = Field(default=None, max_length=64)

    account_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    ps4_user_id: int | None = Field(default=None, ge=1, le=2**31 - 1)
    ps4_user_name: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def complete_profile(self):
        if (self.ps4_user_id is None) != (self.ps4_user_name is None):
            raise ValueError("Profile ID and name must be supplied together")
        return self

    @field_validator("game_title", "save_subtitle", "dir_name", "ps4_user_name")
    @classmethod
    def clean_label(cls, value):
        if value and any(ord(ch) < 32 and ch not in "\t\r\n" or 0xD800 <= ord(ch) <= 0xDFFF
                         for ch in value):
            raise ValueError("Invalid save metadata text")
        return " ".join(value.split()) or None if value else None

def upload_metadata(raw, fields):
    try:
        if raw is not None:
            return SaveMetadata.model_validate_json(raw)
        return SaveMetadata.model_validate({key: fields[key] for key in SaveMetadata.model_fields if key in fields})
    except ValidationError as exc:
        raise HTTPException(400, "Invalid save metadata") from exc
