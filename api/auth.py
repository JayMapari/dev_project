"""Email and password accounts. No password reset or social providers."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from database import db

COOKIE = "folio_session"
SESSION_DAYS = 14
PASSWORD_MIN = 8
PASSWORD_MAX = 128
NAME_MAX = 80
PBKDF2_ROUNDS = 210_000
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

router = APIRouter(prefix="/auth")


class LoginBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX)


class RegisterBody(BaseModel):
    full_name: str = Field(min_length=1, max_length=NAME_MAX)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX)


def public_user(row: dict) -> dict[str, str]:
    return {"user_id": row["user_id"], "full_name": row["full_name"], "email": row["email"]}


def normalize_email(value: str) -> str:
    return value.strip().lower()


def normalize_name(value: str) -> str:
    return " ".join(value.split())


def password_issues(password: str) -> list[str]:
    issues: list[str] = []
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        issues.append(f"Password must be {PASSWORD_MIN}–{PASSWORD_MAX} characters.")
    if not re.search(r"[A-Za-z]", password):
        issues.append("Password must include a letter.")
    if not re.search(r"\d", password):
        issues.append("Password must include a number.")
    return issues


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), PBKDF2_ROUNDS).hex()
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, rounds, salt, digest = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        check = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(check, digest)
    except ValueError:
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def attach_session(response: Response, user_id: str) -> None:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
    db.create_auth_session(token_hash(token), user_id, expires.isoformat())
    response.set_cookie(
        COOKIE, token, max_age=SESSION_DAYS * 24 * 3600, httponly=True,
        samesite="lax", path="/",
    )


def current_user(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    return db.get_user_by_token(token_hash(token))


def require_user(request: Request) -> dict[str, str]:
    """Require a live browser session for private application APIs."""
    user = current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return public_user(user)


@router.post("/register")
def register(body: RegisterBody, response: Response) -> dict[str, str]:
    name = normalize_name(body.full_name)
    email = normalize_email(body.email)
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Enter your full name.")
    if not EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    issues = password_issues(body.password)
    if issues:
        raise HTTPException(status_code=422, detail=issues[0])
    user = db.create_user(str(uuid.uuid4()), name, email, hash_password(body.password))
    if user is None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    attach_session(response, user["user_id"])
    return public_user(user)


@router.post("/login")
def login(body: LoginBody, response: Response) -> dict[str, str]:
    email = normalize_email(body.email)
    user = db.get_user_by_email(email) if EMAIL_RE.fullmatch(email) else None
    if user is None or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    attach_session(response, user["user_id"])
    return public_user(user)


@router.get("/me")
def me(request: Request) -> dict[str, str]:
    user = current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return public_user(user)


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, str]:
    token = request.cookies.get(COOKIE)
    if token:
        db.delete_auth_session(token_hash(token))
    response.delete_cookie(COOKIE, path="/")
    return {"status": "signed_out"}
