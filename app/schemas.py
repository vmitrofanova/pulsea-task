import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_SQLITE_ID = 2**63 - 1


def normalize_phone(value: str) -> str:
    value = value.strip(" ")
    if not re.fullmatch(r"\+?[0-9 ()-]+", value):
        raise ValueError("Некорректный формат телефона")
    compact = re.sub(r"[ ()-]", "", value)
    digits = compact.lstrip("+")
    if len(digits) != 11 or digits[0] not in "78" or compact.startswith("+8"):
        raise ValueError("Ожидается номер из 11 цифр с префиксом +7, 7 или 8")
    return "+7" + digits[1:]


class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    phone: str = Field(max_length=64)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return normalize_phone(value)


class ORMResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PlanResponse(ORMResponse):
    id: int
    name: str
    lessons: int | None
    days: int
    price: int


class MembershipCreate(BaseModel):
    plan_id: int = Field(gt=0, le=MAX_SQLITE_ID, strict=True)


class MembershipResponse(ORMResponse):
    id: int
    client_id: int
    plan_id: int
    purchased_at: datetime
    expires_at: datetime
    remaining_lessons: int | None


class ClientResponse(ORMResponse):
    id: int
    name: str
    phone: str


class ClientDetail(ClientResponse):
    active_membership: MembershipResponse | None


class VisitResponse(ORMResponse):
    id: int
    client_id: int
    membership_id: int
    visited_at: datetime


class VisitCreated(VisitResponse):
    remaining_lessons: int | None
