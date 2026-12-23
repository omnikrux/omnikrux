from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

# The page must be asked for again each time: its chunk names change with every version.
FRESH = {"Cache-Control": "no-cache"}


def mount_spa(app: FastAPI, static_dir: Path) -> None:
    """Serve the built SPA. Register last so it never shadows /api/* routes."""
    root = static_dir.resolve()
    index = root / "index.html"

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        if "\0" in path:  # resolve() raises on a NUL byte
            return FileResponse(index, headers=FRESH)
        candidate = (root / path).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate, headers=FRESH if candidate == index else None)
        # A missing chunk is a 404, not the page: after an upgrade an old page asks for files that are gone.
        if path.startswith("assets/"):
            raise HTTPException(status_code=404, detail="Not Found")
        return FileResponse(index, headers=FRESH)
