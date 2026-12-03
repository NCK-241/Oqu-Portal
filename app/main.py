from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exception_handlers import http_exception_handler

from app import auth, management, publications
from app.auth import Db, Viewer
from app.database import ROOT, init_db
from app.models import Material, StudyGroup, Subject, User
from app.schemas import KIND_LABELS, ROLE_LABELS, STATE_LABELS


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    # Prepare a fresh downloaded copy even when started directly with uvicorn.
    if auth.os.environ.get("PORTAL_LOCAL_DEMO", "1") == "1":
        from manage import demo
        demo(if_empty=True)
    auth.secret_key()
    yield


app = FastAPI(title="Oqu Portal — Оқу материалдары", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
app.include_router(auth.router)
app.include_router(publications.router)
app.include_router(management.router)
templates = Jinja2Templates(directory=ROOT / "templates")
templates.env.filters["localdate"] = lambda date: (
    (date + timedelta(hours=5)).strftime("%d.%m.%Y") if date else "—"
)
templates.env.filters["filesize"] = lambda size: (
    f"{size / (1024 * 1024):.1f} МБ" if size >= 1024 * 1024 else f"{size / 1024:.1f} КБ"
)
templates.env.globals.update(
    kinds=KIND_LABELS, states=STATE_LABELS, roles=ROLE_LABELS,
    portal_css_version=(ROOT / "static" / "portal.css").stat().st_mtime_ns,
    portal_js_version=(ROOT / "static" / "portal.js").stat().st_mtime_ns,
    attachment_accept=",".join(publications.FILE_TYPES),
    attachment_max_files=publications.MAX_FILES,
    attachment_file_mb=publications.MAX_FILE_MB,
    attachment_video_mb=publications.MAX_VIDEO_MB,
    preview_images=set(publications.IMAGE_TYPES.values()),
    preview_videos=set(publications.VIDEO_TYPES.values()),
)


def render(request, name, user=None, status=200, **context):
    return templates.TemplateResponse(
        request=request, name=name, context={
            "viewer": user, "csrf": getattr(request.state, "csrf", ""), **context,
        }, status_code=status, headers={"Cache-Control": "private, no-store"},
    )


@app.exception_handler(StarletteHTTPException)
async def page_error(request: Request, exc: StarletteHTTPException):
    if request.url.path.startswith(("/api/", "/static/")):
        return await http_exception_handler(request, exc)
    return render(request, "error.html", status=exc.status_code, message=exc.detail)


def login_redirect():
    return RedirectResponse("/login", status_code=303)


def reference_items(session: Db, model):
    return session.scalars(select(model).order_by(model.name)).all()


@app.get("/", include_in_schema=False)
def home(
    request: Request, session: Db, user: Viewer,
    q: Annotated[str, Query(max_length=200)] = "",
    subject: Annotated[str, Query(max_length=15)] = "",
    kind: Annotated[str, Query(max_length=40)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
):
    if user is None:
        return render(request, "welcome.html")
    if (subject and (not subject.isascii() or not subject.isdecimal() or int(subject) < 1)) or (
        kind and kind not in KIND_LABELS
    ):
        raise HTTPException(422, "Іздеу сүзгілерін тексеріңіз.")
    subject = int(subject) if subject else None
    data = publications.catalog(session, user, q, subject, kind, page)
    query = {key: value for key, value in {"q": q, "subject": subject, "kind": kind}.items() if value}
    return render(
        request, "catalog.html", user, **data, q=q, subject=subject, kind=kind,
        subjects=reference_items(session, Subject), nav="catalog",
        previous=urlencode({**query, "page": data["page"] - 1}),
        following=urlencode({**query, "page": data["page"] + 1}),
    )


@app.get("/login", include_in_schema=False)
@app.get("/register", include_in_schema=False)
def auth_page(request: Request, user: Viewer):
    if user is not None:
        return RedirectResponse("/", status_code=303)
    registering = request.url.path == "/register"
    return render(
        request, "auth.html", registering=registering,
        demo_available=not registering and auth.demo_available(request),
    )


@app.get("/publication/{publication_id}", include_in_schema=False)
def detail(request: Request, publication_id: int, session: Db, user: Viewer):
    if user is None:
        return login_redirect()
    item = publications.load_visible(session, user, publication_id)
    can_manage = user.role == "admin" or (user.role == "teacher" and item.author_id == user.id)
    return render(request, "detail.html", user, item=item, can_manage=can_manage)


@app.get("/teacher", include_in_schema=False)
def teacher(request: Request, session: Db, user: Viewer):
    if user is None:
        return login_redirect()
    auth.publisher(user)
    items = session.scalars(
        select(Material).where(Material.author_id == user.id)
        .options(selectinload(Material.subject)).order_by(Material.id.desc())
    ).all()
    return render(request, "teacher.html", user, items=items, nav="teacher")


@app.get("/teacher/editor", include_in_schema=False)
def editor(request: Request, session: Db, user: Viewer, publication_id: int | None = None):
    if user is None:
        return login_redirect()
    auth.publisher(user)
    item = None
    if publication_id is not None:
        item = publications.load_visible(session, user, publication_id)
        if user.role != "admin" and user.id != item.author_id:
            raise HTTPException(403, "Өңдеу құқығы жоқ.")
        if item.state not in {"draft", "returned"}:
            return RedirectResponse(f"/publication/{publication_id}", status_code=303)
    students = session.scalars(
        select(User).where(User.role == "student").options(selectinload(User.group)).order_by(User.full_name)
    ).all()
    return render(
        request, "editor.html", user, item=item, nav="teacher",
        subjects=reference_items(session, Subject), groups=reference_items(session, StudyGroup),
        students=students,
    )


@app.get("/admin", include_in_schema=False)
def admin(request: Request, session: Db, user: Viewer, tab: str = "queue"):
    if user is None:
        return login_redirect()
    auth.administrator(user)
    if tab not in {"queue", "published", "users", "settings"}:
        raise HTTPException(404, "Бөлім табылмады.")
    context = {}
    if tab in {"queue", "published"}:
        condition = Material.submitted_at.is_not(None) if tab == "queue" else Material.status == "published"
        context["items"] = session.scalars(
            select(Material).where(condition)
            .options(selectinload(Material.subject), selectinload(Material.author))
            .order_by(Material.id.desc())
        ).all()
    if tab == "users":
        context["users"] = session.scalars(select(User).options(selectinload(User.group)).order_by(User.full_name)).all()
    if tab in {"users", "settings"}:
        context["groups"] = reference_items(session, StudyGroup)
    if tab == "settings":
        context["subjects"] = reference_items(session, Subject)
    return render(request, "admin.html", user, nav="admin", tab=tab, **context)
