from __future__ import annotations

import getpass
import logging
import os
from http import HTTPStatus
from typing import Any, ClassVar

import aiohttp

from anime_rpc.metadata_providers import AniListMetadataProvider, MALMetadataProvider
from anime_rpc.trackers.base_tracker import (
    BaseTracker,
    ListStatus,
    MediaEntry,
    TrackerMode,
    save_tracker_token,
)

_LOGGER = logging.getLogger("tracker.anilist")
DEFAULT_ANILIST_CLIENT_ID = 60004


class AniListTracker(BaseTracker):
    mode: ClassVar[TrackerMode] = TrackerMode.ANILIST
    API_URL = AniListMetadataProvider.API_URL

    @classmethod
    def _oauth_url(cls) -> str:
        client_id = os.getenv("ANILIST_CLIENT_ID", DEFAULT_ANILIST_CLIENT_ID)
        return (
            f"https://anilist.co/api/v2/oauth/authorize?client_id={client_id}&response_type=token"
        )

    @classmethod
    def login(cls) -> None:
        print(
            "1. Open this URL in your browser and authorise AniList:\n"
            f"   {cls._oauth_url()}\n"
            "2. Paste the access token below."
        )
        token = getpass.getpass("AniList Access Token: ").strip()
        if not token:
            _LOGGER.error("No token provided; aborting.")
            return

        save_tracker_token(cls.mode, token)
        _LOGGER.info("AniList token saved to keyring.")

    def _canonical_key(self, url: str) -> str | None:
        if al_id := AniListMetadataProvider.extract_id(url):
            return f"anilist:{al_id}"
        if mal_id := MALMetadataProvider.extract_id(url):
            return f"mal:{mal_id}"
        return None

    async def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any] | None:
        if not self._token:
            return None

        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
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
        except (aiohttp.ClientError, TimeoutError) as exc:
            _LOGGER.warning("AniList GraphQL request failed: %s", exc)
            return None

    async def _query_media(self, var_name: str, var_val: int) -> MediaEntry | None:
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
        media = data.get("Media") if data else None
        if not media:
            return None

        raw_entry = media.get("mediaListEntry")
        status: ListStatus | None = None
        if raw_entry and (raw_status := raw_entry.get("status")):
            status = ListStatus(raw_status)

        return MediaEntry(
            media_id=media["id"],
            entry_id=raw_entry["id"] if raw_entry else None,
            total_episodes=media.get("episodes"),
            in_list=raw_entry is not None,
            status=status,
            progress=raw_entry["progress"] if raw_entry else 0,
            repeat=raw_entry["repeat"] if raw_entry else 0,
        )

    async def _get_entry_by_url(self, url: str) -> MediaEntry | None:
        if al_id := AniListMetadataProvider.extract_id(url):
            return await self._query_media("id", int(al_id))
        if mal_id := MALMetadataProvider.extract_id(url):
            return await self._query_media("idMal", int(mal_id))
        return None

    async def _get_entry_by_id(self, media_id: int) -> MediaEntry | None:
        return await self._query_media("id", media_id)

    async def _update_entry(
        self,
        media_id: int,
        progress: int,
        status: ListStatus,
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
            }
        }
        """
        variables: dict[str, Any] = {
            "mediaId": media_id,
            "progress": progress,
            "status": status.value,
        }
        if repeat is not None:
            variables["repeat"] = repeat

        data = await self._graphql(query, variables)
        return bool(data and data.get("SaveMediaListEntry"))

    async def _delete_entry(self, entry: MediaEntry) -> bool:
        if entry["entry_id"] is None:
            return False

        query = """
        mutation ($id: Int) {
            DeleteMediaListEntry(id: $id) {
                deleted
            }
        }
        """
        data = await self._graphql(query, {"id": entry["entry_id"]})
        return bool(data and data.get("DeleteMediaListEntry", {}).get("deleted")) if data else False
