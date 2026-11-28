import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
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
    token = credentials(user)
    response.set_cookie(
        COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
        samesite="strict", secure=request.url.scheme == "https",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer"}


@router.post("/logout", status_code=204)
def logout(request: Request, _user: Account):
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, samesite="strict", secure=request.url.scheme == "https", httponly=True)
    return response
