from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('student', 'teacher', 'admin')"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str] = mapped_column(String(254, collation="NOCASE"), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(15), server_default="student")
    group_id: Mapped[int | None] = mapped_column(ForeignKey("study_groups.id"))
    group: Mapped[StudyGroup | None] = relationship()


class StudyGroup(Base):
    __tablename__ = "study_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)


class Subject(Base):
    __tablename__ = "subjects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)


class Material(Base):
    __tablename__ = "materials"
    __table_args__ = (CheckConstraint("status IN ('draft', 'published')"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(15), server_default="draft", index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    published_at: Mapped[datetime | None]
    group_id: Mapped[int | None] = mapped_column(ForeignKey("study_groups.id"))
    recipient_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime | None]
    review_note: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[Subject] = relationship()
    author: Mapped[User] = relationship(foreign_keys=[author_id])
    group: Mapped[StudyGroup | None] = relationship()
    recipient: Mapped[User | None] = relationship(foreign_keys=[recipient_id])
    attachments: Mapped[list[Attachment]] = relationship(
        order_by="Attachment.id", passive_deletes="all"
    )

    @property
    def state(self) -> str:
        if self.status == "published":
            return "published"
        if self.submitted_at is not None:
            return "pending"
        if self.review_note:
            return "returned"
        return "draft"


class Attachment(Base):
    __tablename__ = "attachments"
    __table_args__ = (CheckConstraint("size_bytes > 0"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    material_id: Mapped[int] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE"), index=True
    )
    original_name: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
