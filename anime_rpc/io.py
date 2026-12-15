from __future__ import annotations

import asyncio
import os
import tempfile
import threading
from enum import Enum, auto
from pathlib import Path

_THREAD_LOCKS: dict[Path, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()
_ASYNC_LOCKS: dict[Path, asyncio.Lock] = {}
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


class WriteMode(Enum):
    WRITE = auto()
    APPEND = auto()


def _normalise_path(path: Path) -> Path:
    return Path(os.path.abspath(path))


def _get_thread_lock(key: Path) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[key] = lock
        return lock


def _get_async_lock(key: Path) -> asyncio.Lock:
    lock = _ASYNC_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _ASYNC_LOCKS[key] = lock
    return lock


def write_text(
    path: Path,
    content: str,
    mode: WriteMode = WriteMode.WRITE,
    encoding: str = "utf-8",
) -> None:
    key = _normalise_path(path)
    with _get_thread_lock(key):
        if mode is WriteMode.APPEND and key.exists():
            existing = key.read_text(encoding=encoding)
            if existing and not existing.endswith("\n"):
                existing += "\n"
            content = existing + content

        key.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=key.parent, prefix=f".{key.name}.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding=encoding) as f:
                f.write(content)
            tmp_path.replace(key)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise


async def awrite_text(
    path: Path,
    content: str,
    mode: WriteMode = WriteMode.WRITE,
    encoding: str = "utf-8",
) -> None:
    key = _normalise_path(path)
    async with _get_async_lock(key):
        await asyncio.to_thread(write_text, key, content, mode, encoding)


def background_write_text(
    path: Path,
    content: str,
    mode: WriteMode = WriteMode.WRITE,
    encoding: str = "utf-8",
) -> None:
    try:
        task = asyncio.create_task(awrite_text(path, content, mode, encoding))
    except RuntimeError:
        write_text(path, content, mode, encoding)
        return

    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


async def flush_writes() -> None:
    if _BACKGROUND_TASKS:
        await asyncio.gather(*_BACKGROUND_TASKS, return_exceptions=True)
