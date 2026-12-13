from __future__ import annotations

import getpass
import logging
import os
from http import HTTPStatus
from typing import Any, TypedDict

import aiohttp

from anime_rpc.metadata_providers import AniListMetadataProvider, MALMetadataProvider
from anime_rpc.states import State
from anime_rpc.trackers.base_tracker import BaseTracker, TrackerMode, save_tracker_token

_LOGGER = logging.getLogger("tracker.anilist")
DEFAULT_ANILIST_CLIENT_ID = 60004


class _MediaListEntry(TypedDict):
    id: int
    status: str
    progress: int
    repeat: int


class _MediaInfo(TypedDict):
    id: int
    episodes: int | None
    mediaListEntry: _MediaListEntry | None


class AniListTracker(BaseTracker):
    mode = TrackerMode.ANILIST
    API_URL = AniListMetadataProvider.API_URL

    @classmethod
    def _oauth_url(cls) -> str:
        client_id = os.getenv("ANILIST_CLIENT_ID", DEFAULT_ANILIST_CLIENT_ID)
        return (
            f"https://anilist.co/api/v2/oauth/authorize?client_id={client_id}&response_type=token"
        )

    def __init__(self, session: aiohttp.ClientSession) -> None:
        super().__init__(session)
        self._mal_to_al_cache: dict[int, int] = {}
        self._processed: set[tuple[int, int]] = set()
        self._in_flight: set[tuple[int, int]] = set()

    @classmethod
    def login(cls) -> None:
        print(
            "1. Open this URL in your browser and authorize AniList:\n"
            f"   {cls._oauth_url()}\n"
            "2. Paste the access token below."
        )
        token = getpass.getpass("AniList Access Token: ").strip()
        if not token:
            _LOGGER.error("No token provided; aborting.")
            return

        save_tracker_token(cls.mode, token)
        _LOGGER.info("AniList token saved to keyring.")

    async def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any] | None:
        if not self._token:
            return None

        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        async with self.session.post(
            self.API_URL,
            json={"query": query, "variables": variables},
            headers=headers,
        ) as resp:
            if resp.status == HTTPStatus.UNAUTHORIZED:
                _LOGGER.error(
                    "AniList token is invalid or expired. "
                    "Run `anime_rpc --tracker-login` to re-authenticate."
                )
                self._disabled = True
                return None

            if resp.status != HTTPStatus.OK:
                _LOGGER.warning("AniList GraphQL failed with HTTP %d", resp.status)
                return None

            payload: dict[str, Any] = await resp.json()
            if errors := payload.get("errors"):
                _LOGGER.warning("AniList GraphQL returned errors: %s", errors)
                return None

            return payload.get("data")

    async def _fetch_media_entry(self, url: str) -> _MediaInfo | None:
        mal_id_str = None
        if al_id_str := AniListMetadataProvider.extract_id(url):
            var_name, var_val = "id", int(al_id_str)
        elif mal_id_str := MALMetadataProvider.extract_id(url):
            mal_id = int(mal_id_str)
            if cached_al_id := self._mal_to_al_cache.get(mal_id):
                var_name, var_val = "id", cached_al_id
            else:
                var_name, var_val = "idMal", mal_id
        else:
            return None

        query = f"""
        query (${var_name}: Int) {{
            Media({var_name}: ${var_name}, type: ANIME) {{
                id
                episodes
                mediaListEntry {{
                    id
                    status
                    progress
                    repeat
                }}
            }}
        }}
        """
        data = await self._graphql(query, {var_name: var_val})
        media: _MediaInfo | None = data.get("Media") if data else None
        if media and mal_id_str:
            self._mal_to_al_cache[int(mal_id_str)] = media["id"]
        return media

    async def _save_progress(
        self,
        media_id: int,
        progress: int,
        status: str,
        repeat: int | None = None,
    ) -> bool:
        query = """
        mutation ($mediaId: Int, $progress: Int, $status: MediaListStatus, $repeat: Int) {
            SaveMediaListEntry(
                mediaId: $mediaId
                progress: $progress
                status: $status
                repeat: $repeat
            ) {
                id
                status
                progress
            }
        }
        """
        variables: dict[str, Any] = {
            "mediaId": media_id,
            "progress": progress,
            "status": status,
        }
        if repeat is not None:
            variables["repeat"] = repeat

        data = await self._graphql(query, variables)
        return bool(data and data.get("SaveMediaListEntry"))

    async def _sync_episode(self, state: State, episode: int) -> None:
        url = state.get("url", "")
        known_al_id: int | None = None
        if al_id_str := AniListMetadataProvider.extract_id(url):
            known_al_id = int(al_id_str)
        elif mal_id_str := MALMetadataProvider.extract_id(url):
            known_al_id = self._mal_to_al_cache.get(int(mal_id_str))

        key = (known_al_id, episode) if known_al_id is not None else None
        if key is not None:
            if key in self._processed or key in self._in_flight:
                return
            self._in_flight.add(key)

        try:
            media = await self._fetch_media_entry(url)
            if not media:
                return

            media_id = media["id"]
            resolved_key = (media_id, episode)
            if resolved_key in self._processed:
                return

            entry = media.get("mediaListEntry")
            remote_progress = entry["progress"] if entry else 0
            remote_status = entry["status"] if entry else None
            remote_repeat = entry["repeat"] if entry else 0
            total_episodes = media.get("episodes")
            is_rewatching = bool(state.get("rewatching"))

            if episode <= remote_progress:
                _LOGGER.debug(
                    "AniList progress for media %d is already %d (>= %d), skipping.",
                    media_id,
                    remote_progress,
                    episode,
                )
                self._processed.add(resolved_key)
                return

            next_repeat: int | None = None
            if total_episodes and episode >= total_episodes:
                next_status = "COMPLETED"
                if remote_status == "REPEATING" or is_rewatching:
                    next_repeat = remote_repeat + 1
            elif is_rewatching or remote_status == "REPEATING":
                next_status = "REPEATING"
            else:
                next_status = "CURRENT"

            if await self._save_progress(media_id, episode, next_status, next_repeat):
                _LOGGER.info(
                    "Updated AniList: %s -> Ep %d (%s)",
                    state.get("title", media_id),
                    episode,
                    next_status,
                )
                self._processed.add(resolved_key)
        finally:
            if key is not None:
                self._in_flight.discard(key)
