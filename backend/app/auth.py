import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher, exceptions
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.concurrency import run_in_threadpool

from app.core import Settings, digest, now
from app.db import Session, User
from app.graph import Model

COOKIE = "flowforge_session"
CSRF = "flowforge_csrf"
TTL = timedelta(hours=12)
HASHER = PasswordHasher()
router = APIRouter(prefix="/auth", tags=["authentication"])


@dataclass(frozen=True)
class Identity:
    user: User
    session: Session


class Login(Model):
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class Account(Model):
    email: str


def sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.db
    return factory


def settings(request: Request) -> Settings:
    config: Settings = request.app.state.settings
    return config


def check_origin(request: Request) -> None:
    if request.headers.get("origin") != settings(request).origin:
        raise HTTPException(403, "Invalid origin")


async def identity(request: Request) -> Identity:
    cookie = request.cookies.get(COOKIE, "")
    if not cookie or len(cookie) > 100:
        raise HTTPException(401, "Sign in required")
    async with sessions(request)() as db:
        session = await db.get(Session, digest(cookie))
        if session is None or session.expires_at <= now():
            raise HTTPException(401, "Sign in required")
        user = await db.get_one(User, session.user_id)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        check_origin(request)
        csrf = request.headers.get("x-csrf-token", "")
        if not csrf or not secrets.compare_digest(digest(csrf), session.csrf_hash):
            raise HTTPException(403, "Invalid CSRF token")
    return Identity(user, session)


CurrentUser = Annotated[Identity, Depends(identity)]


@router.post("/login")
async def login(body: Login, request: Request, response: Response) -> Account:
    check_origin(request)
    async with sessions(request)() as db:
        user = await db.scalar(select(User).where(User.email == body.email.strip().lower()))
    password_hash = user.password_hash if user else request.app.state.dummy_hash
    try:
        async with request.app.state.login_slots:
            await run_in_threadpool(HASHER.verify, password_hash, body.password)
    except exceptions.VerificationError:
        raise HTTPException(401, "Invalid credentials") from None
    if user is None:
        raise HTTPException(401, "Invalid credentials")

    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    async with sessions(request).begin() as db:
        old = request.cookies.get(COOKIE, "")
        if old and (previous := await db.get(Session, digest(old))):
            await db.delete(previous)
        db.add(
            Session(
                id=digest(token), user_id=user.id, csrf_hash=digest(csrf), expires_at=now() + TTL
            )
        )
    for key, value in ((COOKIE, token), (CSRF, csrf)):
        response.set_cookie(
            key,
            value,
            httponly=key == COOKIE,
            secure=settings(request).secure_cookie,
            samesite="strict",
            max_age=int(TTL.total_seconds()),
        )
    return Account(email=user.email)


@router.post("/logout", status_code=204)
async def logout(request: Request, current: CurrentUser) -> Response:
    async with sessions(request).begin() as db:
        live = await db.get(Session, current.session.id)
        if live:
            await db.delete(live)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE)
    response.delete_cookie(CSRF)
    return response


@router.get("/me")
async def me(current: CurrentUser) -> Account:
    return Account(email=current.user.email)
