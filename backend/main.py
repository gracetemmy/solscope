"""SOLSCOPE API.  uvicorn backend.main:app --reload --port 8000"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes import router
from backend.api.routes_ui import router as ui_router
from backend.api.routes_sol import router as sol_router
from backend.database.session import init_db

app = FastAPI(title="SOLSCOPE API", version="0.1",
              description="Solana token intelligence & liquidity sustainability analytics (CoinGecko on-chain data)")
# No CORS headers: the site and API share an origin (Vite proxies /api in development), so other websites
# cannot spend this server's CoinGecko quota from a visitor's browser.
app.include_router(router)
app.include_router(ui_router)
app.include_router(sol_router)
init_db()

# Serve the built frontend (frontend/dist) when present, so one process runs the whole app.
DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


def dist_file(path: str) -> Path:
    """The requested built file, or index.html. Never resolves outside frontend/dist (blocks ..%2f traversal)."""
    index = DIST / "index.html"
    try:
        f = (DIST / path).resolve()
        return f if f.is_relative_to(DIST.resolve()) and f.is_file() else index
    except (OSError, ValueError):  # e.g. null bytes, invalid names
        return index


if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        return FileResponse(dist_file(path))
