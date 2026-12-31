"""Guest and account sessions. Guests get a cookie, so their links survive a refresh."""
import base64
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, Response
from sqlalchemy.orm import Session

import models

COOKIE = "shortly_session"
SESSION_DAYS = 180
EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}")
LIMITS_ON = os.getenv("RATE_LIMITS", "on") != "off"  # Turn off for load tests

# Each scrypt hash uses 16 MB, so only two run at once on a small server
_hash_slots = threading.Semaphore(2)
_attempts = defaultdict(deque)
_attempts_lock = threading.Lock()

def _scrypt(password: str, salt: bytes) -> bytes:
    with _hash_slots:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return ".".join(base64.b64encode(part).decode() for part in (salt, _scrypt(password, salt)))

_NO_ACCOUNT = hash_password(secrets.token_hex())

def check_password(password: str, stored: str | None) -> bool:
    # Hash even when the account does not exist, so the response time does not reveal it
    salt, expected = (base64.b64decode(part) for part in (stored or _NO_ACCOUNT).split("."))
    return hmac.compare_digest(_scrypt(password, salt), expected) and stored is not None

def limit(key: str, most: int, seconds: int):
    """Allow at most `most` calls for this key in the given number of seconds."""
    if not LIMITS_ON:
        return
    now = time.monotonic()
    with _attempts_lock:
        if len(_attempts) > 10000:
            for old in [k for k, v in _attempts.items() if not v or v[-1] < now - 3600]:
                del _attempts[old]
        calls = _attempts[key]
        while calls and calls[0] < now - seconds:
            calls.popleft()
        if len(calls) >= most:
            raise HTTPException(429, "Too many tries. Wait a few minutes, then try again.")
        calls.append(now)

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

def current_owner(request: Request, db: Session) -> models.Owner | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    return (
        db.query(models.Owner)
        .join(models.LoginSession, models.LoginSession.owner_id == models.Owner.id)
        .filter(models.LoginSession.token_hash == _token_hash(token), models.LoginSession.expires_at > datetime.now(timezone.utc))
        .first()
    )

def start_session(request: Request, response: Response, db: Session, owner: models.Owner):
    """Give the browser a new session and end the one it had."""
    end_session(request, db)
    token = secrets.token_urlsafe(32)
    db.add(models.LoginSession(token_hash=_token_hash(token), owner_id=owner.id, expires_at=datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)))
    db.commit()
    host = request.headers.get("host", "").split(":")[0]
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=host not in ("localhost", "127.0.0.1"))

def end_session(request: Request, db: Session):
    token = request.cookies.get(COOKIE)
    if token:
        db.query(models.LoginSession).filter(models.LoginSession.token_hash == _token_hash(token)).delete()

def clean_login(email: str, password: str) -> str:
    email = email.strip().lower()
    if len(email) > 254 or not EMAIL.fullmatch(email):
        raise HTTPException(422, "Enter an email address like name@example.com.")
    if not 8 <= len(password) <= 128:
        raise HTTPException(422, "Use a password of 8 to 128 characters.")
    return email
