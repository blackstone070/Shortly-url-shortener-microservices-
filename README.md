# Short.ly: URL Shortener

A URL shortener split into small services. A C++ service encodes IDs as Base62, FastAPI handles requests, Redis caches links, and PostgreSQL stores them.

**Live demo:** https://shortly-wp5g.onrender.com (free server, so the first visit can take about a minute)

```mermaid
flowchart LR
    User --> API[FastAPI]
    API -->|encode ID| Encoder[C++ encoder, Crow]
    API -->|cache links| Redis[(Redis)]
    API -->|store links| DB[(PostgreSQL)]
```

## Features

- Redirects are served from Redis for one hour, then fall back to PostgreSQL. The app keeps working if Redis is down
- Links are saved for each browser without login. An optional account opens them on any device
- Each link has private statistics: city, network, traffic source, campaign, browser, system, language, clicks per day and hour, and unique visitors. Bots are left out
- Owners see only part of a visitor's IP address, and full addresses are erased after 90 days
- A Locust load test in `locustfile.py`

## Run it

```bash
git clone https://github.com/blackstone070/Shortly-url-shortener-microservices-.git
cd Shortly-url-shortener-microservices-
cp .env.example .env    # then set a password
docker compose up --build
```

Open http://localhost:8000.

## Deploy

`render.yaml` and `Dockerfile.render` run the FastAPI app and the C++ encoder together as one free Render web service. Set `DATABASE_URL` to a PostgreSQL link (Neon) and `REDIS_URL` to a Redis link (Upstash). `IPAPI_KEY` is optional: a free ipapi.is key adds VPN detection.

## API

| Endpoint | Purpose |
|---|---|
| `POST /shorten` | Create a link from `{"target_url": "https://..."}` |
| `GET /{short_code}` | Redirect |
| `GET /api/links` | Your links |
| `GET /stats/{short_code}` | Statistics, for the link's owner only |
| `DELETE /api/links/{short_code}` | Delete a link and its visits |

Visitor IP addresses are sent to ipinfo.io, or to ipapi.is when a key is set, to look up their location. Requests are limited for each IP address. Set `RATE_LIMITS=off` before running the load test.
