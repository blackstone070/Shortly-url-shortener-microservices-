"""Records each visit to a short link and summarises them for the link's owner."""
import hashlib
import hmac
import ipaddress
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, text
from sqlalchemy.orm import Session
from user_agents import parse

import models
from database import DATABASE_URL, SessionLocal

IP_DAYS = 90
IPAPI_KEY = os.getenv("IPAPI_KEY", "").strip()  # Optional ipapi.is key, which adds VPN detection
VISITOR_KEY = hashlib.sha256(("visitor" + DATABASE_URL).encode()).digest()

BOTS = re.compile(r"bot|crawl|spider|preview|facebookexternalhit|whatsapp/|headless|curl|wget|python|go-http|okhttp|axios|java/|monitor", re.I)
DATA_CENTRES = re.compile(r"amazon|aws|google (llc|cloud)|microsoft|digitalocean|linode|akamai|hetzner|ovh|vultr|choopa|contabo|oracle|alibaba|tencent|cloudflare|m247|datacamp|leaseweb|hosting|data ?cent|server", re.I)
SOURCES = [
    (r"(^|\.)(facebook\.com|fb\.me)$", "Facebook"), (r"(^|\.)instagram\.com$", "Instagram"),
    (r"(^|\.)(linkedin\.com|lnkd\.in)$|com\.linkedin", "LinkedIn"), (r"^t\.co$|(^|\.)(twitter|x)\.com$", "X"),
    (r"whatsapp|^wa\.me$", "WhatsApp"), (r"(^|\.)youtube\.com$", "YouTube"), (r"(^|\.)reddit\.com$", "Reddit"),
    (r"^mail\.google\.|com\.google\.android\.gm$", "Gmail"), (r"(^|\.)google\.[a-z.]+$|googlequicksearchbox", "Google"),
    (r"(^|\.)bing\.com$", "Bing"), (r"(^|\.)github\.(com|io)$", "GitHub"), (r"^t\.me$|telegram", "Telegram"),
]
IN_APP = [("Instagram", "Instagram"), ("FBAN", "Facebook"), ("FBAV", "Facebook"), ("LinkedInApp", "LinkedIn"), ("Twitter", "X")]

def client_ip(request) -> str | None:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    for value in (forwarded, request.client.host if request.client else ""):
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            continue
    return None

def traffic_source(referrer: str, user_agent: str, own_host: str) -> str | None:
    try:
        host = (urlparse(referrer).hostname or "").removeprefix("www.")
    except ValueError:
        host = ""
    if host and host != own_host.split(":")[0]:
        return next((name for pattern, name in SOURCES if re.search(pattern, host)), host[:100])
    return next((name for mark, name in IN_APP if mark in user_agent), None)

def read_visit(short_code: str, request) -> dict:
    agent = request.headers.get("user-agent", "")[:500]
    ua = parse(agent)
    ip = client_ip(request)
    query = request.query_params
    campaign = " / ".join(query[k][:60] for k in ("utm_source", "utm_medium", "utm_campaign") if query.get(k))
    language = request.headers.get("accept-language", "").split(",")[0].split(";")[0].strip()
    return {
        "short_code": short_code,
        "ip": ip,
        "visitor": hmac.new(VISITOR_KEY, f"{ip}|{agent}".encode(), hashlib.sha256).hexdigest()[:32],
        "is_bot": ua.is_bot or not agent or bool(BOTS.search(agent)),
        "source": traffic_source(request.headers.get("referer", ""), agent, request.headers.get("host", "")),
        "campaign": campaign or None,
        "browser": ua.browser.family,
        "os": ua.os.family,
        "device": "Mobile" if ua.is_mobile else "Tablet" if ua.is_tablet else "Desktop",
        "language": language if re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*", language) else None,
    }

PLACE = ("country", "region", "city", "timezone", "network", "network_type")

def look_up(ip: str) -> dict:
    if IPAPI_KEY:
        reply = httpx.get("https://api.ipapi.is/", params={"q": ip}, headers={"Authorization": f"Bearer {IPAPI_KEY}"}, timeout=5)
        if reply.status_code == 200:
            data = reply.json()
            place, company = data.get("location") or {}, data.get("company") or {}
            kind = ("VPN or proxy" if data.get("is_vpn") or data.get("is_proxy") or data.get("is_tor")
                    else "Data centre" if data.get("is_datacenter") else "Mobile network" if data.get("is_mobile")
                    else {"isp": "Internet provider", "business": "Company", "education": "Education", "government": "Government"}.get(company.get("type"), "Other"))
            return dict(zip(PLACE, (place.get("country_code"), place.get("state"), place.get("city"), place.get("timezone"), company.get("name") or (data.get("asn") or {}).get("org"), kind)))
    reply = httpx.get(f"https://ipinfo.io/{ip}/json", timeout=5)
    reply.raise_for_status()
    data = reply.json()
    network = re.sub(r"^AS\d+\s+", "", data.get("org") or "") or None
    kind = network and ("Data centre" if DATA_CENTRES.search(network) else "Internet provider or company")
    return dict(zip(PLACE, (data.get("country"), data.get("region"), data.get("city"), data.get("timezone"), network, kind)))

def record_visit(visit: dict):
    with SessionLocal() as db:
        row = models.Visit(**visit)
        db.add(row)
        db.commit()
        visit_id, ip = row.id, row.ip
        if row.is_bot or not ip or not ipaddress.ip_address(ip).is_global:
            return
        # Reuse a recent answer for the same address, which saves on lookups
        known = db.query(models.Visit).filter(
            models.Visit.ip == ip, models.Visit.country.isnot(None),
            models.Visit.visited_at > datetime.now(timezone.utc) - timedelta(days=7)).first()
        place = {name: getattr(known, name) for name in PLACE} if known else None
    if not place:
        try:
            place = look_up(ip)
        except (httpx.HTTPError, ValueError) as e:
            print(f"IP lookup failed: {type(e).__name__}")
            return
    with SessionLocal() as db:
        db.query(models.Visit).filter(models.Visit.id == visit_id).update(place)
        db.commit()

def forget_old_ips(db: Session):
    db.query(models.Visit).filter(
        models.Visit.ip.isnot(None), models.Visit.visited_at < datetime.now(timezone.utc) - timedelta(days=IP_DAYS)).update({"ip": None})

def hide_ip(ip: str | None) -> str | None:
    """Show owners only the first half of an address."""
    if not ip:
        return None
    return ":".join(ip.split(":")[:2]) + ":…" if ":" in ip else ".".join(ip.split(".")[:2]) + ".x.x"

def totals(db: Session, codes: list[str]) -> dict:
    rows = db.query(models.Visit.short_code, func.count(), func.count(func.distinct(models.Visit.visitor))).filter(
        models.Visit.short_code.in_(codes), models.Visit.is_bot.is_(False)).group_by(models.Visit.short_code)
    return {code: {"clicks": clicks, "visitors": visitors} for code, clicks, visitors in rows}

def summary(db: Session, short_code: str, days: int, offset: int) -> dict:
    """Offset is the viewer's distance from UTC in minutes, so days and hours are in their own time."""
    v = models.Visit
    today = (datetime.now(timezone.utc) + timedelta(minutes=offset)).date()
    first = today - timedelta(days=days - 1)
    since = datetime(first.year, first.month, first.day, tzinfo=timezone.utc) - timedelta(minutes=offset)
    in_range = [v.short_code == short_code, v.visited_at >= since]
    people = in_range + [v.is_bot.is_(False)]
    local = func.timezone("UTC", v.visited_at) + text(f"interval '{int(offset)} minutes'")

    per_visitor = db.query(func.count().label("n")).filter(*people).group_by(v.visitor).subquery()
    clicks, visitors, repeat = db.query(
        func.coalesce(func.sum(per_visitor.c.n), 0), func.count(), func.count().filter(per_visitor.c.n > 1)).one()
    day, hour = func.date(local), func.extract("hour", local)
    by_day = dict(db.query(day, func.count()).filter(*people).group_by(day).all())
    by_hour = {int(h): n for h, n in db.query(hour, func.count()).filter(*people).group_by(hour)}

    groups = {}
    for name in ("country", "region", "timezone", "network", "network_type", "source", "campaign", "browser", "os", "device", "language"):
        column = getattr(v, name)
        rows = db.query(column, func.count()).filter(*people).group_by(column).order_by(func.count().desc(), column).limit(8)
        groups[name] = [{"name": value, "clicks": n} for value, n in rows]
    rows = db.query(v.city, v.country, func.count()).filter(*people).group_by(v.city, v.country).order_by(func.count().desc(), v.city).limit(8)
    groups["city"] = [{"name": city, "country": country, "clicks": n} for city, country, n in rows]

    recent = db.query(v).filter(*people).order_by(v.visited_at.desc()).limit(15)
    return {
        "clicks": int(clicks), "visitors": visitors, "repeat": repeat,
        "bots": db.query(func.count()).filter(*in_range, v.is_bot.is_(True)).scalar(),
        "days": [{"date": str(d), "clicks": by_day.get(d, 0)} for d in (first + timedelta(days=i) for i in range(days))],
        "hours": [by_hour.get(h, 0) for h in range(24)],
        "groups": groups,
        "recent": [{"time": r.visited_at.isoformat(), "ip": hide_ip(r.ip), **{k: getattr(r, k) for k in
                   ("city", "country", "network", "network_type", "source", "browser", "os", "device")}} for r in recent],
    }
