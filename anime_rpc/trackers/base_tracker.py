from __future__ import annotations

import asyncio
import json
import os
from abc import ABC, abstractmethod
from contextlib import suppress
from enum import StrEnum
from pathlib import Path
from time import monotonic, time
from typing import Any, ClassVar, TypedDict
from uuid import uuid4

import aiohttp
import keyring
from keyring.errors import PasswordDeleteError

from anime_rpc import __name__ as SERVICE_NAME
from anime_rpc.cache import TRACKER_CACHE_DIR
from anime_rpc.io import background_write_text, write_text
from anime_rpc.states import State, WatchingState
from anime_rpc.ux import get_logger

_LOGGER = get_logger("tracker")
MAX_HISTORY_ENTRIES = 50
NEGATIVE_LOOKUP_TTL = 120.0  # seconds
REFRESH_COOLDOWN = 15.0  # seconds


class TrackerMode(StrEnum):
    ANILIST = "anilist"
    MYANIMELIST = "myanimelist"


class ListStatus(StrEnum):
    CURRENT = "CURRENT"
    COMPLETED = "COMPLETED"
    PAUSED = "PAUSED"
    DROPPED = "DROPPED"
    PLANNING = "PLANNING"
    REPEATING = "REPEATING"


class MediaEntry(TypedDict):
    media_id: int
    entry_id: int | None
    total_episodes: int | None
    in_list: bool
    status: ListStatus | None
    progress: int
    repeat: int


class HistoryEntry(TypedDict):
    id: str
    media_id: int
    title: str
    url: str
    was_in_list: bool
    prev_progress: int
    new_progress: int
    prev_status: ListStatus | None
    new_status: ListStatus
    prev_repeat: int
    new_repeat: int
    timestamp: int  # epoch ms
    undone: bool


class TrackerStatus(TypedDict):
    enabled: bool
    mode: str | None
    history: list[HistoryEntry]
    rewatching: bool | None
    activeMediaId: int | None


def _keyring_account(mode: TrackerMode) -> str:
    return f"{mode.value}_token"


def save_tracker_token(mode: TrackerMode, token: str) -> None:
    keyring.set_password(SERVICE_NAME, _keyring_account(mode), token.strip())
    _touch_token_stamp(mode)


def get_tracker_token(mode: TrackerMode) -> str | None:
    env_var = f"{mode.value.upper()}_TOKEN"
    return os.getenv(env_var) or keyring.get_password(SERVICE_NAME, _keyring_account(mode))


def delete_tracker_token(mode: TrackerMode) -> bool:
    try:
        keyring.delete_password(SERVICE_NAME, _keyring_account(mode))
        _touch_token_stamp(mode)
        return True
    except PasswordDeleteError:
        return False


def _token_stamp_path(mode: TrackerMode) -> Path:
    return TRACKER_CACHE_DIR / f"{mode.value}.stamp"


def _touch_token_stamp(mode: TrackerMode) -> None:
    # blocking; only used on --tracker-login and --tracker-logout
    # with no asyncio event loop
    write_text(_token_stamp_path(mode), str(time()))


def _read_stamp_mtime(mode: TrackerMode) -> float | None:
    try:
        return _token_stamp_path(mode).stat().st_mtime
    except OSError:
        return None


class BaseTracker(ABC):
    mode: ClassVar[TrackerMode]
    registry: ClassVar[dict[TrackerMode, type[BaseTracker]]] = {}

    def __init__(self, session: aiohttp.ClientSession) -> None:
        from anime_rpc.cli import CLI_ARGS

        self.session = session
        self.threshold: float = CLI_ARGS.tracker_threshold / 100.0
        self._token: str | None = get_tracker_token(self.mode)
        self._last_stamp_mtime: float | None = _read_stamp_mtime(self.mode)
        self._disabled: bool = False
        self._refresh_task: asyncio.Task[None] | None = None

        self._key_to_media_id: dict[str, int] = {}
        self._failed_lookup_until: dict[str, float] = {}
        self._processed: set[tuple[int, int]] = set()
        self._in_flight: set[tuple[str, int]] = set()
        self._undoing: set[str] = set()
        self._history: list[HistoryEntry] = self._load_history()
        self._listeners: list[asyncio.Queue[TrackerStatus | None]] = []

        self._rewatching_cache: dict[int, bool | None] = {}
        self._active_media_id: int | None = None
        self._active_url: str | None = None
        self._active_rewatching: bool | None = None
        self._last_refresh_at: float = 0.0
        self._refreshing: bool = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if hasattr(cls, "mode"):
            BaseTracker.registry[cls.mode] = cls

    @abstractmethod
    def _canonical_key(self, url: str) -> str | None: ...

    @classmethod
    @abstractmethod
    def login(cls) -> None: ...

    @abstractmethod
    async def _get_entry_by_url(self, url: str) -> MediaEntry | None: ...

    @abstractmethod
    async def _get_entry_by_id(self, media_id: int) -> MediaEntry | None: ...

    @abstractmethod
    async def _update_entry(
        self,
        media_id: int,
        progress: int,
        status: ListStatus,
        repeat: int | None = None,
    ) -> bool: ...

    @abstractmethod
    async def _delete_entry(self, entry: MediaEntry) -> bool: ...

    def _is_lookup_backed_off(self, key: str) -> bool:
        expires_at = self._failed_lookup_until.get(key)
        if expires_at is None:
            return False
        if monotonic() < expires_at:
            return True
        self._failed_lookup_until.pop(key, None)
        return False

    async def _refresh_token_async(self, target_mtime: float | None) -> None:
        try:
            token = await asyncio.to_thread(get_tracker_token, self.mode)
        except Exception:
            _LOGGER.debug("Failed to read %s token from keyring.", self.mode.value, exc_info=True)
            return
        finally:
            self._refresh_task = None

        self._last_stamp_mtime = target_mtime
        if token != self._token:
            self._token = token
            self._disabled = False
            if token:
                _LOGGER.info("Loaded new %s token.", self.mode.value)
            else:
                _LOGGER.info("Removed %s token; automatic tracking disabled.", self.mode.value)
            self._broadcast()

    def _maybe_schedule_token_refresh(self) -> None:
        current_mtime = _read_stamp_mtime(self.mode)
        if current_mtime == self._last_stamp_mtime or self._refresh_task is not None:
            return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        self._refresh_task = loop.create_task(self._refresh_token_async(current_mtime))

    @property
    def enabled(self) -> bool:
        self._maybe_schedule_token_refresh()
        # actual new token if any takes effect in the next cycle
        return bool(self._token) and not self._disabled

    @property
    def _history_path(self) -> Path:
        return TRACKER_CACHE_DIR / f"{self.mode.value}_history.json"

    def _load_history(self) -> list[HistoryEntry]:
        if not self._history_path.is_file():
            return []
        try:
            data: list[HistoryEntry] = json.loads(self._history_path.read_text(encoding="utf-8"))
            for entry in data:
                if entry.get("prev_status"):
                    entry["prev_status"] = ListStatus(entry["prev_status"])
                if entry.get("new_status"):
                    entry["new_status"] = ListStatus(entry["new_status"])
            return data
        except Exception:
            _LOGGER.warning("Failed to load %s history, starting fresh.", self.mode.value)
            return []

    def _save_history(self) -> None:
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        background_write_text(
            self._history_path,
            json.dumps(self._history[:MAX_HISTORY_ENTRIES], indent=2),
        )

    def get_history(self) -> list[HistoryEntry]:
        return list(self._history)

    def get_status(self) -> TrackerStatus:
        return TrackerStatus(
            enabled=self.enabled,
            mode=self.mode.value,
            history=self.get_history(),
            rewatching=self._active_rewatching,
            activeMediaId=self._active_media_id,
        )

    def subscribe(self) -> asyncio.Queue[TrackerStatus | None]:
        q: asyncio.Queue[TrackerStatus | None] = asyncio.Queue(maxsize=1)
        self._listeners.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[TrackerStatus | None]) -> None:
        if q in self._listeners:
            self._listeners.remove(q)

    def _broadcast(self) -> None:
        snapshot = self.get_status()
        for q in self._listeners:
            if q.full():
                with suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(snapshot)

    def _record_history(self, entry: HistoryEntry) -> None:
        self._history.insert(0, entry)
        del self._history[MAX_HISTORY_ENTRIES:]
        self._save_history()
        self._broadcast()

    @staticmethod
    def _parse_episode_number(raw_episode: str) -> int | None:
        if raw_episode == "Movie":
            return 1
        if raw_episode.isdigit() and int(raw_episode) > 0:
            return int(raw_episode)
        return None

    async def update(self, state: State) -> None:
        if state.get("disable_tracking"):
            return

        if state.get("watching_state") != WatchingState.PLAYING:
            return

        if not (url := state.get("url", "")):
            return

        if not (key := self._canonical_key(url)):
            return

        if not self.enabled:
            return

        position = state.get("position", 0)
        duration = state.get("duration", 0)
        if duration <= 0 or position < 0:
            return

        ep_num = self._parse_episode_number(str(state.get("episode", "")))
        if ep_num is None:
            return

        known_media_id = self._key_to_media_id.get(key)
        if (position / duration) < self.threshold:
            # allow re-bumping if the user undid an episode and rewound below threshold
            if known_media_id is not None:
                self._processed.discard((known_media_id, ep_num))
            return

        if known_media_id is not None and (known_media_id, ep_num) in self._processed:
            return

        flight_key = (key, ep_num)
        if flight_key in self._in_flight:
            return

        self._in_flight.add(flight_key)
        try:
            await self._sync_episode(state, url, key, ep_num)
        finally:
            self._in_flight.discard(flight_key)

    async def _sync_episode(self, state: State, url: str, key: str, episode: int) -> None:
        _LOGGER.api("Fetching %s entry for %s", self.mode.value, url)
        entry = await self._get_entry_by_url(url)
        if not entry:
            self._failed_lookup_until[key] = monotonic() + NEGATIVE_LOOKUP_TTL
            return

        media_id = entry["media_id"]
        self._key_to_media_id[key] = media_id
        self._failed_lookup_until.pop(key, None)
        processed_key = (media_id, episode)
        if processed_key in self._processed:
            return

        remote_progress = entry["progress"]
        remote_status = entry["status"]
        remote_repeat = entry["repeat"]
        total_episodes = entry["total_episodes"]
        is_rewatching = bool(state.get("rewatching")) or remote_status in (
            ListStatus.REPEATING,
            ListStatus.COMPLETED,
        )

        if episode <= remote_progress and remote_status != ListStatus.COMPLETED:
            _LOGGER.debug(
                "%s progress for media %d is already %d (>= %d), skipping.",
                self.mode.value,
                media_id,
                remote_progress,
                episode,
            )
            self._processed.add(processed_key)
            return

        next_repeat: int | None = None
        if total_episodes and episode >= total_episodes:
            next_status = ListStatus.COMPLETED
            if is_rewatching:
                next_repeat = remote_repeat + 1
        elif is_rewatching:
            next_status = ListStatus.REPEATING
        else:
            next_status = ListStatus.CURRENT

        _LOGGER.api(
            "Updating %s: %s -> Ep %d (%s)...",
            self.mode.value,
            state.get("title", media_id),
            episode,
            next_status.value,
        )
        if await self._update_entry(media_id, episode, next_status, next_repeat):
            self._processed.add(processed_key)
            self._record_history(
                HistoryEntry(
                    id=uuid4().hex,
                    media_id=media_id,
                    title=state.get("title") or f"Media #{media_id}",
                    url=url,
                    was_in_list=entry["in_list"],
                    prev_progress=remote_progress,
                    new_progress=episode,
                    prev_status=remote_status,
                    new_status=next_status,
                    prev_repeat=remote_repeat,
                    new_repeat=next_repeat if next_repeat is not None else remote_repeat,
                    timestamp=int(time() * 1000),
                    undone=False,
                )
            )
            new_rewatching = next_status in (ListStatus.REPEATING, ListStatus.COMPLETED)
            self._set_media_rewatching(media_id, new_rewatching)

    async def undo(self, entry_id: str) -> tuple[bool, str]:
        if not self.enabled:
            return False, "Tracker is not enabled."

        if entry_id in self._undoing:
            return False, "Undo is already in progress."

        self._undoing.add(entry_id)

        try:
            target = next((h for h in self._history if h["id"] == entry_id), None)
            if not target:
                return False, "History entry not found."
            if target["undone"]:
                return False, "Entry has already been undone."

            latest_for_media = next(
                (
                    h
                    for h in self._history
                    if h["media_id"] == target["media_id"] and not h["undone"]
                ),
                None,
            )
            if latest_for_media and latest_for_media["id"] != target["id"]:
                return (
                    False,
                    f"Cannot undo Ep {target['new_progress']}: newer update "
                    f"(Ep {latest_for_media['new_progress']}) exists.",
                )

            _LOGGER.api("Verifying %s entry for %s", self.mode.value, target["title"])
            remote = await self._get_entry_by_id(target["media_id"])
            if not remote or not remote["in_list"]:
                return False, "Entry no longer exists on tracker."

            if remote["progress"] != target["new_progress"]:
                return (
                    False,
                    f"Remote progress is now Ep {remote['progress']} "
                    f"(expected Ep {target['new_progress']}).",
                )

            if not target["was_in_list"]:
                _LOGGER.api(
                    "Deleting %s list entry for %s",
                    self.mode.value,
                    target["title"],
                )
                ok = await self._delete_entry(remote)
            else:
                reverted_status = (
                    ListStatus(target["prev_status"])
                    if target["prev_status"] is not None
                    else ListStatus.CURRENT
                )
                _LOGGER.api(
                    "Reverting %s: %s -> Ep %d (%s)",
                    self.mode.value,
                    target["title"],
                    target["prev_progress"],
                    reverted_status.value,
                )
                ok = await self._update_entry(
                    target["media_id"],
                    target["prev_progress"],
                    reverted_status,
                    target["prev_repeat"],
                )

            if not ok:
                return False, f"Failed to revert progress on {self.mode.value}."

            target["undone"] = True
            if undo_key := self._canonical_key(target["url"]):
                self._key_to_media_id[undo_key] = target["media_id"]
                self._failed_lookup_until.pop(undo_key, None)

            restored_rewatching: bool | None = (
                target["prev_status"] in (ListStatus.REPEATING, ListStatus.COMPLETED)
                if target["was_in_list"] and target["prev_status"] is not None
                else None
            )
            self._set_media_rewatching(target["media_id"], restored_rewatching)
            self._save_history()
            self._broadcast()
            _LOGGER.info(
                "Reverted %s: %s -> Ep %d",
                self.mode.value,
                target["title"],
                target["prev_progress"],
            )
            return True, "Reverted"
        finally:
            self._undoing.discard(entry_id)

    @property
    def active_rewatching(self) -> bool | None:
        return self._active_rewatching

    def _set_active_media(
        self,
        media_id: int | None,
        value: bool | None,
        url: str | None = None,
    ) -> None:
        if url is not None or media_id is None:
            self._active_url = url
        changed = self._active_media_id != media_id or self._active_rewatching != value
        self._active_media_id = media_id
        self._active_rewatching = value
        if changed:
            self._broadcast()

    def _set_media_rewatching(self, media_id: int, value: bool | None) -> None:
        self._rewatching_cache[media_id] = value
        if self._active_media_id == media_id:
            self._set_active_media(media_id, value, self._active_url)

    async def get_rewatching(self, url: str | None, *, disabled: bool = False) -> bool | None:
        if disabled or not url or not self.enabled:
            self._set_active_media(None, None)
            return None

        key = self._canonical_key(url)
        if key is None:
            self._set_active_media(None, None)
            return None

        media_id = self._key_to_media_id.get(key)
        if media_id is not None and media_id in self._rewatching_cache:
            val = self._rewatching_cache[media_id]
            self._set_active_media(media_id, val, url)
            return val

        if self._is_lookup_backed_off(key):
            self._set_active_media(None, None, url)
            return None

        try:
            _LOGGER.api("Checking rewatching state for %s", url)
            entry = (
                await self._get_entry_by_id(media_id)
                if media_id is not None
                else await self._get_entry_by_url(url)
            )
            if not entry:
                self._failed_lookup_until[key] = monotonic() + NEGATIVE_LOOKUP_TTL
                self._set_active_media(None, None, url)
                return None

            media_id = entry["media_id"]
            self._key_to_media_id[key] = media_id
            self._failed_lookup_until.pop(key, None)
            is_rewatching: bool | None = (
                entry["status"] in (ListStatus.REPEATING, ListStatus.COMPLETED)
                if entry["in_list"] and entry["status"] is not None
                else None
            )

            self._set_media_rewatching(media_id, is_rewatching)
            self._set_active_media(media_id, is_rewatching, url)
            return is_rewatching
        except Exception:
            _LOGGER.debug(
                "Failed to resolve rewatching state for %s; falling back to .rpc.",
                url,
                exc_info=True,
            )
            self._failed_lookup_until[key] = monotonic() + NEGATIVE_LOOKUP_TTL
            self._set_active_media(None, None, url)
            return None

    @classmethod
    def create(cls, mode: TrackerMode, session: aiohttp.ClientSession) -> BaseTracker | None:
        tracker_cls = cls.registry.get(mode)
        if tracker_cls is None:
            _LOGGER.warning("Tracker mode %r is not supported yet.", mode.value)
            return None

        tracker = tracker_cls(session)
        if not tracker.enabled:
            _LOGGER.debug("No token found for %s; automatic tracking inactive.", mode.value)
        return tracker

    async def refresh(self) -> tuple[bool, str, int]:
        if not self.enabled:
            return False, "Tracker is not enabled.", 0

        if self._refreshing:
            return False, "Refresh already in progress.", 0

        elapsed = monotonic() - self._last_refresh_at
        if self._last_refresh_at > 0 and elapsed < REFRESH_COOLDOWN:
            remaining = int(REFRESH_COOLDOWN - elapsed) + 1
            return False, f"Please wait {remaining}s before refreshing again.", remaining

        media_id = self._active_media_id
        url = self._active_url
        if media_id is None and not url:
            return False, "No active media to refresh.", 0

        self._refreshing = True
        try:
            if url and (key := self._canonical_key(url)):
                self._failed_lookup_until.pop(key, None)

            _LOGGER.api("Refreshing %s state for %s", self.mode.value, url or f"Media #{media_id}")
            entry = (
                await self._get_entry_by_id(media_id)
                if media_id is not None
                else await self._get_entry_by_url(url or "")
            )
            self._last_refresh_at = monotonic()

            if not entry:
                return False, "Media entry not found on tracker.", int(REFRESH_COOLDOWN)

            resolved_id = entry["media_id"]
            if url and (key := self._canonical_key(url)):
                self._key_to_media_id[key] = resolved_id

            is_rewatching: bool | None = (
                entry["status"] in (ListStatus.REPEATING, ListStatus.COMPLETED)
                if entry["in_list"] and entry["status"] is not None
                else None
            )
            self._set_media_rewatching(resolved_id, is_rewatching)
            self._set_active_media(resolved_id, is_rewatching, url)
            return True, "Refreshed", int(REFRESH_COOLDOWN)
        except Exception:
            _LOGGER.debug("Failed to refresh tracker state.", exc_info=True)
            return False, f"Failed to refresh from {self.mode.value}.", 0
        finally:
            self._refreshing = False

    def close(self) -> None:
        if self._refresh_task is not None:
            self._refresh_task.cancel()
        for q in self._listeners:
            if q.full():
                with suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(None)
