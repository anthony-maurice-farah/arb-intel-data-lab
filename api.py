"""Local API for running the isolated, synthetic Arb Intel lab scenarios."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from arb_lab.scenarios import build_catalog, run_scenario, scenario_ids

WEB = Path(__file__).resolve().parent / "web"
STATIC_ASSETS = {
    "styles.css": "text/css",
    "app.js": "text/javascript",
    "favicon.svg": "image/svg+xml",
}
app = FastAPI(title="Arb Intel Data Lab", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def browser_headers(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
    )
    return response


@app.get("/", response_class=HTMLResponse)
def index():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    marker = '<meta name="execution-mode" content="recorded">'
    if html.count(marker) != 1:
        raise RuntimeError("The execution mode marker is missing or ambiguous")
    return HTMLResponse(html.replace(marker, '<meta name="execution-mode" content="live">'))


@app.get("/api/catalog")
def catalog():
    data = build_catalog()
    data["mode"] = "live"
    data["provenance"]["execution"] = "Each run executes Python against isolated temporary SQLite storage."
    # The browser requests a new run explicitly. Do not ship recorded results in live mode.
    data["scenarios"] = [
        {key: scenario[key] for key in ("id", "label", "summary", "lesson", "principle")}
        for scenario in data["scenarios"]
    ]
    return data


@app.post("/api/replays/{scenario_id}")
def replay(scenario_id: str):
    if scenario_id not in scenario_ids():
        raise HTTPException(status_code=404, detail="Unknown scenario")
    return run_scenario(scenario_id)


@app.get("/{asset_path:path}")
def asset(asset_path: str):
    if asset_path not in STATIC_ASSETS:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(WEB / asset_path, media_type=STATIC_ASSETS[asset_path])
