from __future__ import annotations

import importlib.resources
import mimetypes
import re
from pathlib import Path

from anime_rpc import __name__ as _PKG_NAME

_INCLUDE_RE = re.compile(r"<!--\s*@include\s+([^\s>]+?)\s*-->")
STATIC_MIME_TYPES: dict[str, str] = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}

for _ext, _mime in STATIC_MIME_TYPES.items():
    mimetypes.add_type(_mime.split(";")[0], _ext)


def get_static_path() -> Path:
    try:
        return Path(str(importlib.resources.files(_PKG_NAME))) / "web" / "static"
    except Exception:
        return Path(__file__).resolve().parent / "static"


def render_html(
    entry_rel_path: str = "index.html",
    static_dir: Path | None = None,
) -> str:
    root_dir = (static_dir or get_static_path()).resolve()

    def _resolve_and_render(rel_path: str, seen: frozenset[Path]) -> str:
        target = (root_dir / rel_path).resolve()
        if not target.is_relative_to(root_dir):
            raise ValueError(f"Path traversal blocked in @include: {rel_path!r}")
        if target in seen:
            raise ValueError(f"Circular @include detected: {target}")
        if not target.is_file():
            raise FileNotFoundError(f"Included partial not found: {rel_path!r}")

        next_seen = seen | {target}
        content = target.read_text(encoding="utf-8")

        def _replace(match: re.Match[str]) -> str:
            return _resolve_and_render(match.group(1), next_seen)

        return _INCLUDE_RE.sub(_replace, content)

    return _resolve_and_render(entry_rel_path, frozenset())
