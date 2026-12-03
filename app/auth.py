import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated, Literal

import bcrypt
import jwt
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import DATA_DIR, get_session
from app.models import User
from app.schemas import Registration


router = APIRouter(prefix="/api/auth", tags=["Аутентификация"])
Db = Annotated[Session, Depends(get_session)]
oauth = OAuth2PasswordBearer(tokenUrl="/api/auth/token", auto_error=False)
COOKIE = "portal_session"
SESSION_SECONDS = 8 * 60 * 60
DEMO_ACCESS_FILE = DATA_DIR / "demo-access.txt"
DemoRole = Literal["student", "teacher", "admin"]


def demo_available(request: Request) -> bool:
    loopback = {"127.0.0.1", "::1", "localhost"}
    return (
        os.environ.get("PORTAL_LOCAL_DEMO", "1") == "1"
        and request.url.hostname in loopback
        and request.client is not None
        and request.client.host in loopback
        and DEMO_ACCESS_FILE.is_file()
    )


@lru_cache(maxsize=1)
def secret_key() -> str:
    configured = os.environ.get("PORTAL_SECRET")
    if configured:
        return configured
    path = DATA_DIR / "session.key"
    try:
        with path.open("x", encoding="ascii") as file:
            file.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    return path.read_text(encoding="ascii")


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def credentials(user: User) -> str:
    return jwt.encode(
        {
            "sub": str(user.id),
            "exp": datetime.now(timezone.utc) + timedelta(seconds=SESSION_SECONDS),
            "csrf": secrets.token_urlsafe(24),
        },
        secret_key(),
        algorithm="HS256",
    )


def set_session(request: Request, response: Response, user: User) -> str:
    token = credentials(user)
    response.set_cookie(
        COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
        samesite="strict", secure=request.url.scheme == "https",
    )
    response.headers["Cache-Control"] = "no-store"
    return token


def require_same_origin(request: Request):
    origin = request.headers.get("origin")
    expected = f"{request.url.scheme}://{request.url.netloc}"
    if origin and origin != expected:
        raise HTTPException(403, "Сұрау басқа сайттан жіберілді.")


def identify(request: Request, session: Db, bearer: Annotated[str | None, Depends(oauth)]):
    token = bearer or request.cookies.get(COOKIE)
    if not token:
        return None
    try:
        claims = jwt.decode(token, secret_key(), algorithms=["HS256"], options={"require": ["sub", "exp", "csrf"]})
        user_id = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return None
    request.state.csrf = claims["csrf"]
    if not bearer and request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_same_origin(request)
        if not secrets.compare_digest(request.headers.get("x-csrf-token", "").encode(), claims["csrf"].encode()):
            raise HTTPException(403, "Сеанс аяқталды. Бетті жаңартып, әрекетті қайталаңыз.")
    return session.get(User, user_id)


Viewer = Annotated[User | None, Depends(identify)]


def signed_in(user: Viewer) -> User:
    if user is None:
        raise HTTPException(401, "Алдымен жүйеге кіріңіз.", headers={"WWW-Authenticate": "Bearer"})
    return user


def publisher(user: Annotated[User, Depends(signed_in)]) -> User:
    if user.role not in {"teacher", "admin"}:
        raise HTTPException(403, "Бұл әрекет оқытушыға немесе әкімшіге қолжетімді.")
    return user


def administrator(user: Annotated[User, Depends(signed_in)]) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Бұл әрекет әкімшіге қолжетімді.")
    return user


Account = Annotated[User, Depends(signed_in)]
Publisher = Annotated[User, Depends(publisher)]
Admin = Annotated[User, Depends(administrator)]


@router.post("/register", status_code=201)
def register(data: Registration, request: Request, session: Db):
    require_same_origin(request)
    user = User(full_name=data.full_name, email=str(data.email).casefold(), password_hash=hash_password(data.password))
    session.add(user)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Бұл электрондық пошта тіркелген.") from None
    return {"id": user.id}


@router.post("/token")
def login(
    request: Request, response: Response, session: Db,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
):
    require_same_origin(request)
    user = session.scalar(select(User).where(User.email == form.username.strip().casefold()))
    password = form.password.encode()
    if user is None or len(password) > 72 or not bcrypt.checkpw(password, user.password_hash.encode()):
        raise HTTPException(401, "Электрондық пошта немесе құпиясөз қате.")
    token = set_session(request, response, user)
    return {"access_token": token, "token_type": "bearer"}


@router.post("/demo", include_in_schema=False)
def demo_login(request: Request, session: Db, role: Annotated[DemoRole, Form()]):
    if not demo_available(request):
        raise HTTPException(404, "Демо режимі қолжетімсіз.")
    if not request.headers.get("origin"):
        raise HTTPException(403, "Демо режиміне порталдың кіру бетінен өтіңіз.")
    require_same_origin(request)
    email = f"{role}@oqu.test"
    prefix = f"{role}: {email} / "
    user = session.scalar(select(User).where(User.email == email, User.role == role))
    try:
        password = next(
            line[len(prefix):]
            for line in DEMO_ACCESS_FILE.read_text(encoding="utf-8").splitlines()
            if line.startswith(prefix)
        ).encode()
    except (OSError, UnicodeError, StopIteration):
        raise HTTPException(404, "Демо тіркелгісі табылмады.") from None
    if user is None or not 0 < len(password) <= 72 or not bcrypt.checkpw(password, user.password_hash.encode()):
        raise HTTPException(404, "Демо тіркелгісі табылмады.")
    response = RedirectResponse("/admin" if role == "admin" else "/", status_code=303)
    set_session(request, response, user)
    return response


@router.post("/logout", status_code=204)
def logout(request: Request, _user: Account):
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, samesite="strict", secure=request.url.scheme == "https", httponly=True)
    return response
