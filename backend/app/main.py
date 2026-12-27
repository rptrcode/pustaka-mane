from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import REPO_ROOT, AppConfig, load_config
from .db import Database
from .markdown_scanner import scan_library
from .routes import books, system


def create_app(config: AppConfig | None = None) -> FastAPI:
    cfg = config or load_config()
    db = Database(cfg.db_path)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        cfg.data_path.mkdir(parents=True, exist_ok=True)
        cfg.upload_path.mkdir(parents=True, exist_ok=True)
        if cfg.scanner.scan_on_startup:
            scan_library(cfg, db)
        yield

    app = FastAPI(
        title="Pustaka Mane",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.config = cfg
    app.state.db = db

    if cfg.server.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.server.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    app.include_router(system.router)
    app.include_router(books.router)

    dist_dir = REPO_ROOT / "frontend" / "dist"
    if dist_dir.is_dir():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist_dir / full_path).resolve()
            if full_path and candidate.is_file() and str(candidate).startswith(str(dist_dir.resolve())):
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")

    return app


app = create_app()
