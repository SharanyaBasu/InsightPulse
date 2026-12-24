"""Serve the production build and API on one origin."""
from pathlib import Path
from collections import defaultdict, deque
from time import monotonic

from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import app

DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"
ROUTES = ("/", "/scenario", "/performance", "/sectors", "/signals", "/cross-asset", "/macro")
WINDOW = 60
REQUESTS = defaultdict(deque)


@app.middleware("http")
async def limit_requests(request, call_next):
    """Bound inference and read requests per client in the single web worker."""
    path = request.url.path.rstrip("/")
    if path.startswith("/api/") and path != "/api/health":
        inference = path == "/api/scenario/run"
        now = monotonic()
        if len(REQUESTS) >= 4096:
            for key, queue in list(REQUESTS.items()):
                if not queue or queue[-1] <= now - WINDOW:
                    del REQUESTS[key]
        key = (request.client.host if request.client else "unknown", inference)
        if key not in REQUESTS and len(REQUESTS) >= 4096:
            return JSONResponse({"detail":"Server busy"},503)
        timestamps = REQUESTS[key]
        while timestamps and timestamps[0] <= now - WINDOW:
            timestamps.popleft()
        if len(timestamps) >= (15 if inference else 120):
            return JSONResponse({"detail":"Too many requests. Please retry in a minute."},429,
                                headers={"Retry-After":"60"})
        timestamps.append(now)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def index():
    """Serve only known client routes, keeping missing API routes as 404."""
    return FileResponse(DIST / "index.html", headers={"Cache-Control":"no-cache"})


for route in ROUTES:
    app.add_api_route(route, index, methods=["GET"], include_in_schema=False)
app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")
