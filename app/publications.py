from contextlib import contextmanager
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Annotated
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import olefile
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import selectinload

from app.auth import Account, Admin, Db, Publisher
from app.database import UPLOAD_DIR
from app.models import Attachment, Material, StudyGroup, Subject, User
from app.schemas import CatalogRead, FileRead, Kind, PublicationRead, PublicationWrite, Review


router = APIRouter(prefix="/api/publications", tags=["Жарияланымдар"])
PAGE_SIZE = 9
MAX_FILES = 5
MAX_FILE_MB = 25
MAX_VIDEO_MB = 100
OFFICE_PARTS = {".docx": "word/document.xml", ".pptx": "ppt/presentation.xml", ".xlsx": "xl/workbook.xml"}
IMAGE_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif",
}
VIDEO_TYPES = {".mp4": "video/mp4", ".webm": "video/webm"}
FILE_TYPES = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain",
    **IMAGE_TYPES,
    **VIDEO_TYPES,
}


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def audience_filter(user: User):
    public = and_(Material.group_id.is_(None), Material.recipient_id.is_(None))
    if user.role == "admin":
        return True
    if user.role == "teacher":
        return or_(public, Material.author_id == user.id)
    group = and_(Material.group_id.is_not(None), Material.group_id == user.group_id)
    return or_(public, group, Material.recipient_id == user.id)


def load_visible(session: Db, user: User, publication_id: int) -> Material:
    statement = select(Material).where(Material.id == publication_id)
    if user.role != "admin":
        statement = statement.where(or_(
            and_(Material.status == "published", audience_filter(user)),
            and_(user.role == "teacher", Material.author_id == user.id),
        ))
    material = session.scalar(statement)
    if material is None:
        raise HTTPException(404, "Жарияланым табылмады.")
    return material


def catalog(session: Db, user: User, q="", subject=None, kind=None, page=1):
    conditions = [Material.status == "published", audience_filter(user)]
    if q:
        conditions.append(func.casefold(Material.title).contains(q.strip().casefold(), autoescape=True))
    if subject is not None:
        conditions.append(Material.subject_id == subject)
    if kind:
        conditions.append(Material.kind == kind)
    total = session.scalar(select(func.count()).select_from(Material).where(*conditions))
    pages = max(1, ceil(total / PAGE_SIZE))
    page = min(page, pages)
    items = session.scalars(
        select(Material).where(*conditions)
        .options(
            selectinload(Material.subject), selectinload(Material.author),
            selectinload(Material.group), selectinload(Material.attachments),
        )
        .order_by(Material.published_at.desc(), Material.id.desc())
        .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
    ).all()
    return {"items": items, "total": total, "page": page, "pages": pages}


def editable(session: Db, user: User, publication_id: int, **changes):
    conditions = [
        Material.id == publication_id,
        Material.status == "draft",
        Material.submitted_at.is_(None),
    ]
    if user.role != "admin":
        conditions.append(Material.author_id == user.id)
    result = session.execute(update(Material).where(*conditions).values(
        changes or {"status": Material.status}
    ))
    if result.rowcount != 1:
        raise HTTPException(409, "Тек өзіңіздің өңдеуге ашық жазбаңызды өзгерте аласыз.")
    return session.get(Material, publication_id, populate_existing=True)


def validate_scope(session: Db, data: PublicationWrite):
    if session.get(Subject, data.subject_id) is None:
        raise HTTPException(422, "Тізімнен пәнді таңдаңыз.")
    if data.group_id is not None and session.get(StudyGroup, data.group_id) is None:
        raise HTTPException(422, "Тізімнен топты таңдаңыз.")
    if data.recipient_id is not None:
        recipient = session.get(User, data.recipient_id)
        if recipient is None or recipient.role != "student":
            raise HTTPException(422, "Алушы ретінде студентті таңдаңыз.")


@router.get("", response_model=CatalogRead)
def list_publications(
    session: Db, user: Account, q: Annotated[str, Query(max_length=200)] = "",
    subject: Annotated[int | None, Query(gt=0)] = None, kind: Kind | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
):
    return catalog(session, user, q, subject, kind, page)


@router.get("/{publication_id}", response_model=PublicationRead)
def get_publication(publication_id: int, session: Db, user: Account):
    return load_visible(session, user, publication_id)


def save_publication(session: Db, user: User, data: PublicationWrite, attachments=()):
    material = Material(**data.model_dump(), author_id=user.id, attachments=list(attachments))
    session.add(material)
    session.commit()
    return material


@router.post("", response_model=PublicationRead, status_code=201)
def create_publication(data: PublicationWrite, session: Db, user: Publisher):
    validate_scope(session, data)
    return save_publication(session, user, data)


@router.put("/{publication_id}", response_model=PublicationRead)
def edit_publication(publication_id: int, data: PublicationWrite, session: Db, user: Publisher):
    validate_scope(session, data)
    material = editable(session, user, publication_id, **data.model_dump())
    session.commit()
    return material


@router.delete("/{publication_id}", status_code=204)
def delete_publication(publication_id: int, session: Db, user: Publisher):
    material = editable(session, user, publication_id)
    paths = [UPLOAD_DIR / file.storage_key for file in material.attachments]
    session.delete(material)
    session.commit()
    for path in paths:
        path.unlink(missing_ok=True)


@router.post("/{publication_id}/submit", response_model=PublicationRead)
def submit(publication_id: int, session: Db, user: Publisher):
    material = editable(session, user, publication_id)
    if material.kind != "announcement" and not material.attachments:
        raise HTTPException(422, "Оқу материалына кемінде бір файл тіркеңіз.")
    material.submitted_at = now()
    material.review_note = None
    session.commit()
    return material


@router.post("/{publication_id}/review", response_model=PublicationRead)
def review(publication_id: int, decision: Review, session: Db, _user: Admin):
    condition = and_(Material.status == "draft", Material.submitted_at.is_not(None))
    changes = {"submitted_at": None, "published_at": None, "review_note": decision.note, "status": "draft"}
    if decision.action == "approve":
        changes.update(status="published", published_at=now(), review_note=None)
    if decision.action == "withdraw":
        condition = Material.status == "published"
    result = session.execute(update(Material).where(Material.id == publication_id, condition).values(changes))
    if result.rowcount != 1:
        if session.get(Material, publication_id) is None:
            raise HTTPException(404, "Жарияланым табылмады.")
        raise HTTPException(409, "Жарияланымның күйі өзгерді. Бетті жаңартыңыз.")
    session.commit()
    return session.get(Material, publication_id)


def valid_file(path: Path, suffix: str):
    if suffix == ".txt":
        try:
            return "\x00" not in path.read_text(encoding="utf-8-sig")
        except UnicodeError:
            return False
    if suffix in OFFICE_PARTS:
        try:
            with ZipFile(path) as archive:
                archive.getinfo(OFFICE_PARTS[suffix])
                return True
        except (BadZipFile, KeyError):
            return False
    if suffix == ".doc":
        try:
            with olefile.OleFileIO(str(path)) as document:
                return document.exists("WordDocument")
        except (OSError, ValueError):
            return False
    with path.open("rb") as file:
        header = file.read(128)
    if suffix == ".pdf":
        return header.startswith(b"%PDF-")
    if suffix in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR")
    if suffix == ".webp":
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if suffix == ".gif":
        return header.startswith((b"GIF87a", b"GIF89a"))
    if suffix == ".mp4":
        return header[4:8] == b"ftyp" and 16 <= int.from_bytes(header[:4], "big") <= path.stat().st_size
    return suffix == ".webm" and header.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in header


def store_attachment(file: UploadFile) -> Attachment:
    name = Path((file.filename or "").replace("\\", "/")).name
    suffix = Path(name).suffix.lower()
    if suffix not in FILE_TYPES or len(name) > 255:
        raise HTTPException(422, "Қолдау көрсетілетін құжат, сурет немесе бейне файлын таңдаңыз.")
    max_size_mb = MAX_VIDEO_MB if suffix in VIDEO_TYPES else MAX_FILE_MB
    max_bytes = max_size_mb * 1024 * 1024
    if file.size is not None and not 0 < file.size <= max_bytes:
        raise HTTPException(422, f"Бос файл жүктелмейді. Ең үлкен көлемі — {max_size_mb} МБ.")
    storage_key = uuid4().hex
    path = UPLOAD_DIR / storage_key
    try:
        with path.open("xb") as output:
            while chunk := file.file.read(1024 * 1024):
                if output.tell() + len(chunk) > max_bytes:
                    raise HTTPException(422, f"Файл көлемі {max_size_mb} МБ-тан аспауы керек.")
                output.write(chunk)
            size = output.tell()
        if not size or not valid_file(path, suffix):
            raise HTTPException(422, "Файл мазмұны таңдалған пішімге сәйкес келмейді.")
        return Attachment(
            original_name=name, storage_key=storage_key,
            content_type=FILE_TYPES[suffix], size_bytes=size,
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise


@contextmanager
def staged_attachments(files):
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"Бір жазбаға ең көбі {MAX_FILES} файл тіркеледі.")
    attachments = []
    try:
        for file in files:
            attachments.append(store_attachment(file))
        yield attachments
    except Exception:
        for attachment in attachments:
            (UPLOAD_DIR / attachment.storage_key).unlink(missing_ok=True)
        raise


@router.post("/with-attachments", response_model=PublicationRead, status_code=201)
def create_with_attachments(
    session: Db, user: Publisher,
    publication: Annotated[str, Form(description="PublicationWrite JSON")],
    files: Annotated[list[UploadFile] | None, File()] = None,
):
    try:
        data = PublicationWrite.model_validate_json(publication)
    except ValidationError as error:
        raise HTTPException(422, error.errors(include_input=False, include_context=False, include_url=False)) from None
    validate_scope(session, data)
    with staged_attachments(files or []) as attachments:
        return save_publication(session, user, data, attachments)


@router.post("/{publication_id}/attachments", response_model=FileRead, status_code=201)
def add_attachment(publication_id: int, session: Db, user: Publisher, file: Annotated[UploadFile, File()]):
    publication = load_visible(session, user, publication_id)
    if publication.state not in {"draft", "returned"} or (
        user.role != "admin" and publication.author_id != user.id
    ):
        raise HTTPException(409, "Тек өзіңіздің өңдеуге ашық жазбаңызды өзгерте аласыз.")
    session.rollback()
    with staged_attachments([file]) as (attachment,):
        material = editable(session, user, publication_id)
        if len(material.attachments) >= MAX_FILES:
            raise HTTPException(422, f"Бір жазбаға ең көбі {MAX_FILES} файл тіркеледі.")
        attachment.material_id = material.id
        session.add(attachment)
        session.commit()
    return attachment


def get_attachment(material: Material, file_id: int):
    attachment = next((file for file in material.attachments if file.id == file_id), None)
    if attachment is None:
        raise HTTPException(404, "Файл табылмады.")
    return attachment


@router.get("/{publication_id}/attachments/{file_id}")
def download(publication_id: int, file_id: int, session: Db, user: Account, preview: bool = False):
    attachment = get_attachment(load_visible(session, user, publication_id), file_id)
    path = UPLOAD_DIR / attachment.storage_key
    if not path.is_file():
        raise HTTPException(404, "Файл табылмады.")
    inline = preview and attachment.content_type in {*IMAGE_TYPES.values(), *VIDEO_TYPES.values()}
    return FileResponse(
        path, media_type=attachment.content_type if inline else "application/octet-stream",
        filename=attachment.original_name, content_disposition_type="inline" if inline else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.delete("/{publication_id}/attachments/{file_id}", status_code=204)
def delete_attachment(publication_id: int, file_id: int, session: Db, user: Publisher):
    attachment = get_attachment(editable(session, user, publication_id), file_id)
    path = UPLOAD_DIR / attachment.storage_key
    session.delete(attachment)
    session.commit()
    path.unlink(missing_ok=True)
