from __future__ import annotations

import getpass
import os
from http import HTTPStatus
from time import time
from typing import Any, ClassVar, TypedDict

import aiohttp

from anime_rpc.metadata_providers import AniListMetadataProvider, MALMetadataProvider
from anime_rpc.trackers.base_tracker import (
    BaseTracker,
    HistoryEntry,
    ListStatus,
    MediaEntry,
    TrackerMode,
    save_tracker_token,
)
from anime_rpc.ux import get_logger

_LOGGER = get_logger("tracker.anilist")
DEFAULT_ANILIST_CLIENT_ID = 60004


class ActivityPage(TypedDict):
    activities: list[ListActivity]


class ListActivity(TypedDict):
    id: int
    progress: str | None
    createdAt: int


class AniListTracker(BaseTracker):
    mode: ClassVar[TrackerMode] = TrackerMode.ANILIST
    API_URL = AniListMetadataProvider.API_URL

    def __init__(self, session: aiohttp.ClientSession) -> None:
        super().__init__(session)
        self._viewer: tuple[str, int] | None = None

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

    async def _get_viewer_id(self) -> int | None:
        if not self._token:
            return None
        if self._viewer is not None and self._viewer[0] == self._token:
            return self._viewer[1]

        _LOGGER.api("Fetching AniList viewer ID")
        query = "query { Viewer { id } }"
        data = await self._graphql(query, {})
        viewer = (data or {}).get("Viewer")
        if viewer and "id" in viewer:
            viewer_id = int(viewer["id"])
            self._viewer = (self._token, viewer_id)
            return viewer_id
        return None

    async def _cleanup_activities(self, target: HistoryEntry) -> None:
        try:
            user_id = await self._get_viewer_id()
            if user_id is None:
                return

            _LOGGER.api("Fetching recent AniList activities for %s", target["title"])
            query = """
            query ($userId: Int!, $mediaId: Int!) {
                Page(perPage: 5) {
                    activities(userId: $userId, mediaId: $mediaId, type: ANIME_LIST, sort: ID_DESC) {
                        ... on ListActivity {
                            id
                            progress
                            createdAt
                        }
                    }
                }
            }
            """
            data: dict[str, ActivityPage] | None = await self._graphql(
                query,
                {"userId": user_id, "mediaId": target["media_id"]},
            )
            activities = ((data or {}).get("Page") or {}).get("activities") or []

            now_sec = int(time())
            sync_sec = target["timestamp"] // 1000
            prev_ep = str(target["prev_progress"])
            new_ep = str(target["new_progress"])

            deleted_rollback = False
            deleted_forward = False
            delete_query = """
            mutation ($id: Int!) {
                DeleteActivity(id: $id) {
                    deleted
                }
            }
            """

            ids_to_delete: set[int] = set()

            for act in activities:
                act_id = act.get("id")
                created_at = act.get("createdAt")
                progress = act.get("progress")
                if not act_id or not created_at:
                    continue

                if (
                    not deleted_rollback
                    and abs(now_sec - created_at) <= 15
                    and progress in (prev_ep, None)
                ):
                    ids_to_delete.add(act_id)
                    deleted_rollback = True
                    continue

                if not deleted_forward and abs(sync_sec - created_at) <= 30:
                    # progress has been merged, ignore
                    if progress is not None and "-" in progress:
                        continue

                    if progress != new_ep and not (
                        progress is None and target["new_status"] == ListStatus.COMPLETED
                    ):
                        continue

                    ids_to_delete.add(act_id)
                    deleted_forward = True

            if not ids_to_delete:
                return

            ordered_ids = sorted(ids_to_delete)
            params = ", ".join(f"$id{i}: Int!" for i in range(len(ordered_ids)))
            fields = "\n".join(
                f"d{i}: DeleteActivity(id: $id{i}) {{ deleted }}" for i in range(len(ordered_ids))
            )
            delete_query = f"mutation ({params}) {{\n{fields}\n}}"
            variables = {f"id{i}": id_ for i, id_ in enumerate(ordered_ids)}

            _LOGGER.api(
                "Deleting stray AniList activities: %s",
                ", ".join(map(str, ordered_ids)),
            )
            await self._graphql(delete_query, variables)
        except Exception:
            _LOGGER.debug(
                "Failed to clean up AniList activity feed for media %d.",
                target["media_id"],
                exc_info=True,
            )

    async def undo(self, entry_id: str) -> tuple[bool, str]:
        target = next((h for h in self._history if h["id"] == entry_id), None)
        ok, message = await super().undo(entry_id)
        if ok and target is not None:
            await self._cleanup_activities(target)
        return ok, message
