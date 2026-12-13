from __future__ import annotations

import re
from abc import ABC, abstractmethod
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, cast

from pymediainfo import MediaInfo

from anime_rpc.config import validate_config
from anime_rpc.states import State, WatchingState

if TYPE_CHECKING:
    import aiohttp

    from anime_rpc.config import Config


EP_TEMPLATE = ("%ep%", r"(?P<ep>\d+(?:\.\d+)?)")
EP_TITLE_TEMPLATE = ("%title%", r"(?P<title>.+)")
EP_NORMALIZER = re.compile(r"^0+(?=\d)")


class Vars(TypedDict):
    file: str
    filedir: str
    state: WatchingState
    position: int
    duration: int


class BasePoller(ABC):
    default_port = None

    def __init__(self, port: int | None = None) -> None:
        self.port = port if port is not None else self.default_port
        self._last_parsed_media_info: tuple[Path, str] = (Path("/"), "")
        self.last_raw_episode: str | None = None

    @staticmethod
    def _apply_episode_offset(episode: str, offset: int) -> str:
        if not offset or episode == "Movie":
            return episode
        if episode.isdigit():
            return str(int(episode) + offset)
        try:
            shifted = float(episode) + offset
            return str(int(shifted)) if shifted.is_integer() else f"{shifted:g}"
        except ValueError:
            return episode

    @classmethod
    @abstractmethod
    def origin(cls) -> str: ...

    @abstractmethod
    async def get_vars(self, client: aiohttp.ClientSession) -> Vars | None: ...

    @property
    @abstractmethod
    def display_name(self) -> str: ...

    def parse_media_info(self, file: str, filedir: str) -> str:
        path = Path(filedir) / file
        if self._last_parsed_media_info[0] == path:
            return self._last_parsed_media_info[1]

        title = ""

        # sometimes "file" and "filedir" are out of sync when fetching from MPC
        # so we may get the old file name with the new filedir, or vice versa
        # in that case, suppress FileNotFoundError
        with suppress(FileNotFoundError):
            metadata = MediaInfo.parse(Path(filedir) / file)
            if metadata.general_tracks:
                title = cast(str, metadata.general_tracks[0].title or "").strip()

        self._last_parsed_media_info = (path, title)
        return title

    def get_ep_title(
        self,
        pattern: str,
        file: str,
        filedir: str,
    ) -> tuple[str, str | None] | None:
        if pattern.lower() == "movie":
            return "Movie", None

        pattern = pattern.replace(*EP_TEMPLATE, 1).replace(*EP_TITLE_TEMPLATE, 1)
        candidates: list[str] = [self.parse_media_info(file, filedir), file]

        for f in candidates:
            if not f:
                continue
            if match := re.search(pattern, f):
                break
        else:
            return None

        groups = match.groupdict()
        ep = groups["ep"]
        title = groups.get("title")
        return EP_NORMALIZER.sub("", ep), title.strip() if title else None

    def get_empty_state(self) -> State:
        return State(origin=self.origin())

    def get_state(self, vars_: Vars, config: Config) -> State:
        state: State = self.get_empty_state()
        self.last_raw_episode = None

        if validate_config(config):
            return state

        state["rewatching"] = config["rewatching"]
        state["position"] = vars_["position"]
        state["duration"] = vars_["duration"]
        state["display_name"] = self.display_name
        maybe_ep_title = self.get_ep_title(
            config["match"],
            vars_["file"],
            vars_["filedir"],
        )

        # if nothing matches, return an empty state as to clear the activity
        if not maybe_ep_title:
            return self.get_empty_state()

        raw_episode, ep_title = maybe_ep_title
        self.last_raw_episode = raw_episode
        state["episode"] = self._apply_episode_offset(raw_episode, config["episode_offset"])

        # the title of the episode is optional
        if ep_title:
            state["episode_title"] = ep_title

        # title and image_url may be scraped later
        if title := config.get("title"):
            state["title"] = title

        if image_url := config.get("image_url"):
            state["image_url"] = image_url

        # url, state, and application_id have default values
        # which are set during config parsing, this won't raise KeyError
        state["url"] = config["url"]
        state["watching_state"] = vars_["state"]
        state["disable_tracking"] = config["disable_tracking"]
        state["application_id"] = config["application_id"]
        return state

    @staticmethod
    def get_pollers() -> dict[str, type[BasePoller]]:
        return {s.origin(): s for s in BasePoller.__subclasses__()}
