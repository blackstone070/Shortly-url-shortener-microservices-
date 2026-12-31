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
- Click counts by country, region and device, stored in PostgreSQL in the background after the redirect
- A web page for creating links and viewing statistics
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

`render.yaml` and `Dockerfile.render` run the FastAPI app and the C++ encoder together as one free Render web service. Set `DATABASE_URL` to a PostgreSQL link (Neon) and `REDIS_URL` to a Redis link (Upstash).

## API

| Endpoint | Purpose |
|---|---|
| `POST /shorten` | Create a link from `{"target_url": "https://..."}` |
| `GET /{short_code}` | Redirect |
| `GET /stats/{short_code}` | Click statistics |

Visitor IP addresses are sent to ipinfo.io to look up their location.
