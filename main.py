import httpx
import redis
import models
import os 
from fastapi import FastAPI, HTTPException, Depends, BackgroundTasks, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, AnyHttpUrl
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from database import engine, SessionLocal
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from user_agents import parse

# 1. Initialize Database Tables
models.Base.metadata.create_all(bind=engine)

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")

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

def cache_get(short_code: str):
    if redis_client:
        try:
            return redis_client.get(short_code)
        except redis.RedisError as e:
            print(f"Cache read failed: {e}")
    return None

def cache_set(short_code: str, url: str):
    if redis_client:
        try:
            redis_client.set(short_code, url, ex=3600)
        except redis.RedisError as e:
            print(f"Cache write failed: {e}")

# --- BACKGROUND TASK FOR ANALYTICS ---
def add_clicks(short_code: str, names: dict):
    rows = [{"short_code": short_code, "kind": kind, "name": name, "clicks": 1} for kind, name in names.items()]
    query = insert(models.ClickStat).values(rows)
    query = query.on_conflict_do_update(
        index_elements=["short_code", "kind", "name"],
        set_={"clicks": models.ClickStat.clicks + 1},
    )
    with SessionLocal() as db:
        db.execute(query)
        db.commit()

def track_click_metadata(short_code: str, ip: str, user_agent: str):
    ua = parse(user_agent)
    device = "Mobile" if ua.is_mobile else "Tablet" if ua.is_tablet else "Desktop"
    add_clicks(short_code, {"total": "all", "devices": device})

    # Always call ipinfo - never skip based on IP range, because hosts use private addresses internally
    try:
        data = httpx.get(f"https://ipinfo.io/{ip}/json", timeout=5).json()
        country = data.get("country", "Unknown")
        state = data.get("region", "Unknown State")
    except Exception:
        country, state = "Other", "Other"

    add_clicks(short_code, {"countries": country, "states": state})

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class URLRequest(BaseModel):
    target_url: AnyHttpUrl

@app.get("/")
async def read_index():
    return FileResponse('static/index.html')

@app.post("/shorten")
def shorten(request: Request, payload: URLRequest, db: Session = Depends(get_db)):
    new_url = models.URLModel(original_url=str(payload.target_url), short_code=None)
    db.add(new_url)
    db.commit()
    db.refresh(new_url)

    try:
        ENCODER_BASE_URL = os.getenv("ENCODER_URL", "http://encoder:18080/encode/")
        response = httpx.get(f"{ENCODER_BASE_URL}{new_url.id}")
        response.raise_for_status()
        short_code = response.text.strip()
    except Exception as e:
        db.delete(new_url)
        db.commit()
        raise HTTPException(status_code=500, detail=f"C++ Engine unreachable: {e}")

    new_url.short_code = short_code
    db.commit()

    cache_set(short_code, str(payload.target_url))

    host_header = request.headers.get("host", "localhost:8000")
    protocol = "https" if "localhost" not in host_header else "http"

    return {"short_url": f"{protocol}://{host_header}/{short_code}", "id": new_url.id}

@app.get("/stats/{short_code}")
def get_stats(short_code: str, db: Session = Depends(get_db)):
    stats = {"total": {}, "countries": {}, "states": {}, "devices": {}}
    for row in db.query(models.ClickStat).filter(models.ClickStat.short_code == short_code):
        stats[row.kind][row.name] = row.clicks

    return {
        "short_code": short_code,
        "total_clicks": stats["total"].get("all", 0),
        "analytics": {
            "countries": stats["countries"],
            "states": stats["states"],
            "devices": stats["devices"]
        }
    }

@app.get("/{short_code}")
def redirect(short_code: str, request: Request, background_tasks: BackgroundTasks):
    cached_url = cache_get(short_code)

    if not cached_url:
        # Release the connection before the click is recorded, which needs its own
        with SessionLocal() as db:
            db_url = db.query(models.URLModel).filter(models.URLModel.short_code == short_code).first()
        if not db_url:
            raise HTTPException(status_code=404, detail="Short link not found")
        cached_url = db_url.original_url
        cache_set(short_code, cached_url)

    # Get the real client IP from the X-Forwarded-For header set by the host's proxy
    forwarded_for = request.headers.get("X-Forwarded-For")
    user_ip = forwarded_for.split(",")[0].strip() if forwarded_for else request.client.host

    user_agent = request.headers.get("user-agent", "")
    background_tasks.add_task(track_click_metadata, short_code, user_ip, user_agent)

    return RedirectResponse(url=cached_url, status_code=302)
