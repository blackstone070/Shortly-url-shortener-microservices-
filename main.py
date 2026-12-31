import os
from urllib.parse import urlparse

import httpx
import redis
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AnyHttpUrl, BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import auth
import models
import visits
from database import SessionLocal, engine

# 1. Create the tables, and add the owner column to a database from before accounts existed
models.Base.metadata.create_all(bind=engine, tables=[t for n, t in models.Base.metadata.tables.items() if n != "urls"])
with engine.begin() as connection:
    connection.execute(text("ALTER TABLE IF EXISTS urls ADD COLUMN IF NOT EXISTS owner_id INTEGER"))
models.Base.metadata.create_all(bind=engine)
with SessionLocal() as startup:
    startup.execute(text("CREATE INDEX IF NOT EXISTS ix_urls_owner_id ON urls (owner_id)"))
    visits.forget_old_ips(startup)
    startup.commit()

app = FastAPI(title="Short.ly")
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path in ("/", "/privacy") or request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache"  # Check for a new version on every visit
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; img-src 'self' data:; base-uri 'none'; form-action 'self'")
    return response

# 2. Connect to Redis - supports both a hosted service (REDIS_URL) and Docker (REDIS_HOST)
REDIS_URL = os.getenv("REDIS_URL", "").strip()
if ".upstash.io" in REDIS_URL:
    # Upstash only accepts encrypted connections, which use rediss://
    REDIS_URL = REDIS_URL.replace("redis://", "rediss://", 1)

# Redis is only a cache. If it is unavailable, links are read from PostgreSQL instead.
try:
    if REDIS_URL:
        redis_client = redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=5, socket_timeout=5)
    else:
        redis_client = redis.Redis(host=os.getenv("REDIS_HOST", "redis"), port=int(os.getenv("REDIS_PORT", 6379)), decode_responses=True)
    redis_client.ping()
    print("Redis connected successfully")
except (redis.RedisError, ValueError) as e:
    print(f"Redis is unavailable, so the cache is off: {e}")
    redis_client = None

def cache(action: str, *args, **options):
    if redis_client:
        try:
            return getattr(redis_client, action)(*args, **options)
        except redis.RedisError as e:
            print(f"Cache {action} failed: {e}")
    return None

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class URLRequest(BaseModel):
    target_url: AnyHttpUrl

class LoginRequest(BaseModel):
    email: str
    password: str

# 3. Pages
@app.get("/")
def home():
    return FileResponse("static/index.html")

@app.get("/privacy")
def privacy():
    return FileResponse("static/privacy.html")

# 4. Accounts
def account(owner: models.Owner | None) -> dict:
    return {"email": owner.email if owner else None}

@app.get("/api/me")
def me(request: Request, db: Session = Depends(get_db)):
    return account(auth.current_owner(request, db))

@app.post("/api/signup")
def signup(request: Request, response: Response, login: LoginRequest, db: Session = Depends(get_db)):
    auth.limit(f"signup {visits.client_ip(request)}", 10, 3600)
    email = auth.clean_login(login.email, login.password)
    owner = auth.current_owner(request, db)
    if owner and owner.email:
        raise HTTPException(409, "You are already logged in.")
    if not owner:
        owner = models.Owner()
        db.add(owner)
    # A guest becomes the account, so the links they already made stay with them
    owner.email, owner.password_hash = email, auth.hash_password(login.password)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An account with this email already exists. Log in instead.")
    auth.start_session(request, response, db, owner)
    return account(owner)

@app.post("/api/login")
def login(request: Request, response: Response, login: LoginRequest, db: Session = Depends(get_db)):
    email = login.email.strip().lower()[:254]
    auth.limit(f"login {visits.client_ip(request)}", 30, 900)
    auth.limit(f"login {email}", 10, 900)
    owner = db.query(models.Owner).filter(models.Owner.email == email).first()
    if not auth.check_password(login.password[:128], owner.password_hash if owner else None):
        raise HTTPException(401, "The email or password is wrong.")
    guest = auth.current_owner(request, db)
    auth.start_session(request, response, db, owner)
    if guest and not guest.email:
        # Move the links made in this browser into the account
        db.query(models.URLModel).filter(models.URLModel.owner_id == guest.id).update({"owner_id": owner.id})
        db.query(models.LoginSession).filter(models.LoginSession.owner_id == guest.id).delete()
        db.delete(guest)
        db.commit()
    return account(owner)

@app.post("/api/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    auth.end_session(request, db)
    db.commit()
    response.delete_cookie(auth.COOKIE)
    return account(None)

# 5. Links
def base_url(request: Request) -> str:
    host = request.headers.get("host", "localhost:8000")
    return f"{'http' if host.split(':')[0] in ('localhost', '127.0.0.1') else 'https'}://{host}"

def own_link(request: Request, db: Session, short_code: str) -> models.URLModel:
    owner = auth.current_owner(request, db)
    link = owner and db.query(models.URLModel).filter(
        models.URLModel.short_code == short_code, models.URLModel.owner_id == owner.id).first()
    if not link:
        raise HTTPException(404, "This link is not in your list.")
    return link

@app.post("/shorten")
def shorten(request: Request, response: Response, payload: URLRequest, db: Session = Depends(get_db)):
    auth.limit(f"shorten {visits.client_ip(request)}", 30, 60)
    target = str(payload.target_url)
    if len(target) > 4000:
        raise HTTPException(422, "This link is too long. The limit is 4,000 characters.")
    if urlparse(target).netloc == request.headers.get("host"):
        raise HTTPException(422, "This is already a Short.ly link.")

    owner = auth.current_owner(request, db)
    if not owner:
        owner = models.Owner()
        db.add(owner)
        db.commit()
        auth.start_session(request, response, db, owner)

    link = models.URLModel(original_url=target, owner_id=owner.id)
    db.add(link)
    db.commit()
    try:
        encoder = os.getenv("ENCODER_URL", "http://encoder:18080/encode/")
        reply = httpx.get(f"{encoder}{link.id}")
        reply.raise_for_status()
        link.short_code = reply.text.strip()
    except httpx.HTTPError as e:
        print(f"C++ encoder unreachable: {e}")
        db.delete(link)
        db.commit()
        raise HTTPException(500, "The link could not be created. Try again in a minute.")
    db.commit()
    cache("set", link.short_code, target, ex=3600)
    return {"short_url": f"{base_url(request)}/{link.short_code}", "id": link.id, "code": link.short_code}

@app.get("/api/links")
def list_links(request: Request, db: Session = Depends(get_db)):
    owner = auth.current_owner(request, db)
    if not owner:
        return []
    links = db.query(models.URLModel).filter(
        models.URLModel.owner_id == owner.id, models.URLModel.short_code.isnot(None)).order_by(models.URLModel.id.desc()).limit(200).all()
    counts = visits.totals(db, [link.short_code for link in links])
    return [{"code": link.short_code, "short_url": f"{base_url(request)}/{link.short_code}", "target": link.original_url,
             "created": f"{link.created_at.isoformat()}Z", **counts.get(link.short_code, {"clicks": 0, "visitors": 0})} for link in links]

@app.delete("/api/links/{short_code}")
def delete_link(short_code: str, request: Request, db: Session = Depends(get_db)):
    link = own_link(request, db, short_code)
    db.query(models.Visit).filter(models.Visit.short_code == short_code).delete()
    db.delete(link)
    db.commit()
    cache("delete", short_code)
    return {"deleted": short_code}

@app.get("/stats/{short_code}")
def get_stats(short_code: str, request: Request, days: int = 30, offset: int = 0, db: Session = Depends(get_db)):
    link = own_link(request, db, short_code)
    days, offset = min(max(days, 1), 365), min(max(offset, -720), 840)
    return {"code": short_code, "short_url": f"{base_url(request)}/{short_code}", "target": link.original_url,
            "created": f"{link.created_at.isoformat()}Z", **visits.summary(db, short_code, days, offset)}

@app.get("/{short_code}")
def redirect(short_code: str, request: Request, background_tasks: BackgroundTasks):
    target = cache("get", short_code)
    if not target:
        # Release the connection before the visit is recorded, which needs its own
        with SessionLocal() as db:
            link = db.query(models.URLModel).filter(models.URLModel.short_code == short_code).first()
        if not link:
            return FileResponse("static/index.html", status_code=404)  # The page explains that the link is gone
        target = link.original_url
        cache("set", short_code, target, ex=3600)
    background_tasks.add_task(visits.record_visit, visits.read_visit(short_code, request))
    return RedirectResponse(url=target, status_code=302, headers={"Cache-Control": "no-store"})
