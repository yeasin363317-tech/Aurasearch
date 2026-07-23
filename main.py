"""
main.py
--------
AuraSearch -- FastAPI backend entry point.

Run with:
    python main.py

Then open http://127.0.0.1:8000 in your browser.

Everything auto-initializes on first run: the SQLite database file is
created, default settings are seeded, and the static frontend is served
from /static. No manual setup steps required.
"""

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import adblock
import database
from crawler import crawl_url

# ---------------------------------------------------------------------------
# Optional Redis cache with graceful in-memory dict fallback
# ---------------------------------------------------------------------------

class _DictCache:
    """Minimal in-memory cache used when Redis isn't available."""

    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    def get(self, key: str):
        return self._store.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:  # noqa: ARG002
        self._store[key] = value


def _make_cache():
    """Try to connect to a local Redis instance; fall back to a dict cache."""
    try:
        import redis

        client = redis.Redis(host="localhost", port=6379, socket_connect_timeout=0.3,
                              decode_responses=True)
        client.ping()
        print("[cache] Connected to Redis.")
        return client
    except Exception:
        print("[cache] Redis not available -- using in-memory dict cache instead.")
        return _DictCache()


cache = _make_cache()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize the database once on startup."""
    database.init_db()
    print(f"[db] Ready at {database.DB_PATH}")
    yield


app = FastAPI(title="AuraSearch", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Request/response models
# ---------------------------------------------------------------------------

class BlockDomainRequest(BaseModel):
    domain: str


class SettingsRequest(BaseModel):
    adult_filter: bool | None = None
    adblock: bool | None = None


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------

@app.get("/search")
async def search(q: str = Query(..., min_length=1, description="Search query")):
    """Search the local index for pages matching `q`.

    Also logs the query into search history.
    """
    cache_key = f"search:{q.lower()}"
    cached = cache.get(cache_key)
    if cached:
        import json
        results = json.loads(cached)
    else:
        results = database.search_pages(q)
        import json
        try:
            cache.set(cache_key, json.dumps(results), ex=300)
        except TypeError:
            cache.set(cache_key, json.dumps(results))

    database.log_query(q)
    return {"query": q, "count": len(results), "results": results}


@app.get("/crawl")
async def crawl(url: str = Query(..., description="Absolute URL to crawl and index"),
                 render_js: bool = Query(False, description="Force JS rendering via Playwright")):
    """Crawl a single URL, index it if allowed, and return the outcome."""
    adult_on = database.get_setting("adult_filter", "1") == "1"
    adblock_on = database.get_setting("adblock", "1") == "1"

    result = await crawl_url(url, render_js=render_js, adult_filter_on=adult_on,
                              adblock_on=adblock_on)

    if result.blocked:
        return {
            "url": url, "ok": False, "blocked": True,
            "reason": result.blocked_reason,
            "message": f"Blocked by filter: {result.blocked_reason}",
        }

    if not result.ok:
        raise HTTPException(status_code=502, detail=result.error or "Failed to crawl URL")

    database.upsert_page(result.url, result.title, result.text)
    return {
        "url": result.url, "ok": True, "title": result.title,
        "chars_indexed": len(result.text),
    }


@app.post("/block/add")
async def block_add(payload: BlockDomainRequest):
    """Add a domain to the user's manual block list."""
    domain = payload.domain.strip().lower()
    if not domain:
        raise HTTPException(status_code=400, detail="domain cannot be empty")
    database.add_blocked_domain(domain)
    return {"ok": True, "domain": domain}


@app.delete("/block/remove")
async def block_remove(domain: str = Query(...)):
    """Remove a domain from the user's manual block list."""
    database.remove_blocked_domain(domain)
    return {"ok": True, "domain": domain}


@app.get("/block/list")
async def block_list():
    """Return the user's manual block list plus counts of the built-in lists."""
    return {
        "user_blocked": database.get_blocked_domains(),
        "ad_domains_count": len(adblock.AD_DOMAINS),
    }


@app.get("/history")
async def history(limit: int = Query(50, ge=1, le=500)):
    """Return recent search history, newest first."""
    return {"history": database.get_history(limit)}


@app.delete("/history")
async def history_clear():
    """Clear all search history."""
    database.clear_history()
    return {"ok": True}


@app.get("/settings")
async def get_settings():
    """Return current filter toggle states."""
    return {
        "adult_filter": database.get_setting("adult_filter", "1") == "1",
        "adblock": database.get_setting("adblock", "1") == "1",
    }


@app.post("/settings")
async def update_settings(payload: SettingsRequest):
    """Update filter toggle states. Only provided fields are changed."""
    if payload.adult_filter is not None:
        database.set_setting("adult_filter", "1" if payload.adult_filter else "0")
    if payload.adblock is not None:
        database.set_setting("adblock", "1" if payload.adblock else "0")
    return await get_settings()


@app.get("/stats")
async def stats():
    """Small helper endpoint the frontend uses to show the indexed page count."""
    return {"pages_indexed": database.page_count()}


# ---------------------------------------------------------------------------
# Frontend static files
# ---------------------------------------------------------------------------

app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def root():
    """Serve the single-page frontend."""
    return FileResponse("static/index.html")


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=False)
