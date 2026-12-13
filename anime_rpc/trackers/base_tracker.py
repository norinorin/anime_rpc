from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any, ClassVar

import aiohttp
import keyring
from keyring.errors import PasswordDeleteError

from anime_rpc import __name__ as SERVICE_NAME
from anime_rpc.states import State, WatchingState

_LOGGER = logging.getLogger("tracker")


class TrackerMode(StrEnum):
    ANILIST = "anilist"
    MYANIMELIST = "myanimelist"


def _keyring_account(mode: TrackerMode) -> str:
    return f"{mode.value}_token"


def save_tracker_token(mode: TrackerMode, token: str) -> None:
    keyring.set_password(SERVICE_NAME, _keyring_account(mode), token.strip())


def get_tracker_token(mode: TrackerMode) -> str | None:
    env_var = f"{mode.value.upper()}_TOKEN"
    return keyring.get_password(SERVICE_NAME, _keyring_account(mode)) or os.getenv(env_var)


def delete_tracker_token(mode: TrackerMode) -> bool:
    try:
        keyring.delete_password(SERVICE_NAME, _keyring_account(mode))
        return True
    except PasswordDeleteError:
        return False


class BaseTracker(ABC):
    mode: ClassVar[TrackerMode]
    registry: ClassVar[dict[TrackerMode, type[BaseTracker]]] = {}

    def __init__(self, session: aiohttp.ClientSession) -> None:
        from anime_rpc.cli import CLI_ARGS

        self.session = session
        self.threshold: float = CLI_ARGS.tracker_threshold / 100.0
        self._token: str | None = get_tracker_token(self.mode)
        self._disabled: bool = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if hasattr(cls, "mode"):
            BaseTracker.registry[cls.mode] = cls

    @classmethod
    @abstractmethod
    def login(cls) -> None: ...

    @abstractmethod
    async def _sync_episode(self, state: State, episode: int) -> None: ...

    @property
    def enabled(self) -> bool:
        return bool(self._token) and not self._disabled

    @staticmethod
    def _parse_episode_number(raw_episode: str) -> int | None:
        if raw_episode == "Movie":
            return 1
        # Skip fractional specials (e.g. "12.5") so main episode counts aren't skewed
        if raw_episode.isdigit():
            return int(raw_episode)
        return None

    async def update(self, state: State) -> None:
        if not self.enabled or state.get("disable_tracking"):
            return

        if state.get("watching_state") != WatchingState.PLAYING:
            return

        if not state.get("url"):
            return

        position = state.get("position", 0)
        duration = state.get("duration", 0)
        if duration <= 0 or position < 0 or (position / duration) < self.threshold:
            return

        ep_num = self._parse_episode_number(str(state.get("episode", "")))
        if ep_num is None:
            return

        await self._sync_episode(state, ep_num)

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
