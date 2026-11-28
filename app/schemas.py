from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator, model_validator


KIND_LABELS = {
    "announcement": "Хабарландыру",
    "lecture": "Дәріс",
    "practice": "Практикалық жұмыс",
    "slides": "Презентация",
    "guide": "Әдістемелік құрал",
}
STATE_LABELS = {
    "draft": "Нобай",
    "pending": "Тексеруде",
    "returned": "Түзетуге қайтарылды",
    "published": "Жарияланды",
}
ROLE_LABELS = {"student": "Студент", "teacher": "Оқытушы", "admin": "Әкімші"}
Kind = Literal["announcement", "lecture", "practice", "slides", "guide"]
Identifier = Annotated[int, Field(gt=0)]
ShortName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=150)]
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, password: str) -> str:
        if len(password.encode()) > 72:
            raise ValueError("Құпиясөз 72 байттан аспауы керек.")
        return password


class PublicationWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=12000)]
    kind: Kind
    subject_id: Identifier
    group_id: Identifier | None = None
    recipient_id: Identifier | None = None

    @model_validator(mode="after")
    def check_audience(self):
        if self.group_id is not None and self.recipient_id is not None:
            raise ValueError("Бір топты немесе бір студентті таңдаңыз.")
        return self


class FileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    original_name: str
    size_bytes: int


class PublicationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str
    kind: str
    state: str
    subject_id: int
    author_id: int
    group_id: int | None
    recipient_id: int | None
    created_at: datetime
    published_at: datetime | None
    attachments: list[FileRead]


class CatalogRead(BaseModel):
    items: list[PublicationRead]
    total: int
    page: int
    pages: int


class Review(BaseModel):
    action: Literal["approve", "return", "withdraw"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""

    @model_validator(mode="after")
    def require_reason(self):
        if self.action != "approve" and len(self.note) < 3:
            raise ValueError("Кемінде үш таңбадан тұратын себебін жазыңыз.")
        return self


class NameWrite(BaseModel):
    name: ShortName


class UserAssignment(BaseModel):
    role: Literal["student", "teacher"]
    group_id: Identifier | None = None
