import asyncio
import errno
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import suppress
from pathlib import Path
from queue import Empty as QueueEmptyError
from typing import Any, Literal, cast

import aiohttp
from aiohttp.web_app import Application

from anime_rpc.asyncio_helper import Bail, wait
from anime_rpc.cli import CLI_ARGS, print_cli_args
from anime_rpc.config import Config, config_version, parse_rpc_config
from anime_rpc.file_watcher import FileWatcherManager, Subscription
from anime_rpc.io import flush_writes
from anime_rpc.matcher import generate_regex_pattern
from anime_rpc.metadata_providers import (
    AniListMetadataProvider,
    BaseMetadataProvider,
    MALMetadataProvider,
)
from anime_rpc.pollers import BasePoller
from anime_rpc.presence import Presence, UpdateFlag
from anime_rpc.social_sdk import Discord
from anime_rpc.states import (
    State,
    WatchingState,
    get_states_logger,
    normalise_speed,
    validate_state,
)
from anime_rpc.timer import Timer
from anime_rpc.trackers.base_tracker import BaseTracker, delete_tracker_token
from anime_rpc.ux import get_logger, init_logging
from anime_rpc.webserver import NowPlayingPayload, OriginSnapshot, get_app, start_app

# fetch vars every 1 second
POLLING_INTERVAL = 1.0
REQUEST_TIMEOUT = 10.0

_LOGGER = get_logger("main")

_SnapshotCompareKey = Literal[
    "active",
    "watching_state",
    "title",
    "episode",
    "episode_title",
    "image_url",
    "url",
    "disable_tracking",
]
_SNAPSHOT_COMPARE_KEYS: tuple[_SnapshotCompareKey, ...] = (
    "active",
    "watching_state",
    "title",
    "episode",
    "episode_title",
    "image_url",
    "url",
    "disable_tracking",
)
BroadcastRecord = dict[str, OriginSnapshot]


async def poll_player(
    poller: BasePoller,
    event: asyncio.Event,
    queue: asyncio.Queue[State],
    session: aiohttp.ClientSession,
    file_watcher_manager: FileWatcherManager,
    app: Application | None,
) -> None:
    cfg: Config | None = None
    cfg_ver: str | None = None
    filedir: Path | None = None
    subscription: Subscription[Config] | None = None

    while not event.is_set():
        state: State = poller.get_empty_state()
        try:
            vars_ = await wait(poller.get_vars(session), event)
        except Bail:
            break
        except Exception as e:
            # sometimes aiohttp throws a timeout error
            # not sure what the cause is, but we're catching
            # everything here to prevent the poller from crashing.

            # probable cause: mpc zombie process preventing active mpc
            # windows from binding to the port.
            _LOGGER.exception("Error while polling %s: %s", poller.display_name, e)

            # assume the player is dead
            # clear presence now
            await queue.put(state)
            continue

        new_filedir = (vars_ and (fd := vars_.get("filedir")) and Path(fd)) or None

        if app:
            current = app["pollers"][poller.origin()]
            new_active = bool(vars_)
            new_filedir_str = str(new_filedir) if new_filedir else None
            filedir_changed = current["filedir"] != new_filedir_str

            if current["active"] != new_active or filedir_changed:
                if filedir_changed:
                    current["config_version"] = None
                current["active"] = new_active
                current["filedir"] = new_filedir_str

                for cq in app["sse_clients"]:
                    cq.put_nowait(app["pollers"])

        # user switches folder
        if filedir != new_filedir:
            _ = subscription and file_watcher_manager.unsubscribe(subscription)
            filedir = new_filedir
            cfg = None
            cfg_ver = None
            subscription = (
                file_watcher_manager.subscribe(filedir / ".rpc", parser=parse_rpc_config)
                if filedir
                else None
            )

        # drain the queue and get the latest change
        with suppress(QueueEmptyError):
            cfg = subscription and subscription.consume()
            cfg_ver = config_version(cfg)

        if cfg and filedir and not cfg.get("match") and (match := generate_regex_pattern(filedir)):
            cfg["match"] = match

        if vars_ and cfg:
            state = poller.get_state(vars_, cfg)

        if app:
            current = app["pollers"][poller.origin()]
            new_active = bool(vars_)
            new_filedir_str = str(new_filedir) if new_filedir else None
            new_episode = poller.last_raw_episode if (vars_ and cfg) else None

            if (
                current["active"] != new_active
                or current["filedir"] != new_filedir_str
                or current["episode"] != new_episode
                or current.get("config_version") != cfg_ver
            ):
                current["active"] = new_active
                current["filedir"] = new_filedir_str
                current["episode"] = new_episode
                current["config_version"] = cfg_ver

                for cq in app["sse_clients"]:
                    cq.put_nowait(app["pollers"])

        await queue.put(state)

        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(event.wait(), timeout=POLLING_INTERVAL)


def _is_inactive_state(state: State) -> bool:
    return len(state) <= 1 or state.get("watching_state") == WatchingState.STOPPED


def _build_origin_snapshot(
    state: State,
    raw_state: State,
    *,
    active_origin: str,
    local_origins: set[str],
    now_ms: int,
    speed: float | None,
) -> OriginSnapshot:
    origin = state.get("origin", "")
    watching = state.get("watching_state", WatchingState.NOT_AVAILABLE)
    return OriginSnapshot(
        origin=origin,
        display_name=state.get("display_name") or origin,
        is_local=origin in local_origins,
        active=origin == active_origin,
        watching_state=int(watching),
        title=state.get("title", ""),
        episode=str(state.get("episode", "")),
        episode_title=state.get("episode_title"),
        position=int(state.get("position", 0)),
        duration=int(state.get("duration", 0)),
        image_url=state.get("image_url", ""),
        url=state.get("url", ""),
        rewatching=bool(state.get("rewatching", False)),
        disable_tracking=bool(state.get("disable_tracking", False)),
        updated_at=now_ms,
        speed=normalise_speed(speed),
        raw={k: (int(v) if isinstance(v, WatchingState) else v) for k, v in raw_state.items()},
    )


def _should_emit_now_playing(
    last_broadcast: BroadcastRecord | None,
    curr_snapshots: dict[str, OriginSnapshot],
    flags: UpdateFlag,
) -> bool:
    if last_broadcast is None or bool(flags & UpdateFlag.SEEKING):
        _LOGGER.debug(
            "NP emit: init=%s seeking=%s", last_broadcast is None, bool(flags & UpdateFlag.SEEKING)
        )
        return True

    if tuple(curr_snapshots) != tuple(last_broadcast):
        _LOGGER.debug(
            "NP emit: origins changed %s -> %s",
            tuple(last_broadcast),
            tuple(curr_snapshots),
        )
        return True

    for orig, snap in curr_snapshots.items():
        prev = last_broadcast[orig]
        changes = [
            f"{k}={prev[k]!r}->{snap[k]!r}" for k in _SNAPSHOT_COMPARE_KEYS if snap[k] != prev[k]
        ]
        if abs(snap["speed"] - prev["speed"]) >= 0.05:
            changes.append(f"speed={prev['speed']}->{snap['speed']}")

        if changes:
            _LOGGER.debug("NP emit [%s]: changed (%s)", orig, ", ".join(changes))
            return True

        if snap["watching_state"] == WatchingState.PLAYING:
            elapsed_ms = max(0, snap["updated_at"] - prev["updated_at"])
            expected_pos = prev["position"] + elapsed_ms * prev["speed"]
            if abs(snap["position"] - expected_pos) > 1_500:
                _LOGGER.debug(
                    "NP emit [%s]: drift pos=%d expected=%.0f raw=%s upd_dt=%d speed=%s",
                    orig,
                    snap["position"],
                    expected_pos,
                    snap["raw"].get("position"),
                    elapsed_ms,
                    snap["speed"],
                )
                return True

    return False


async def _publish_now_playing(
    app: Application | None,
    active_state: State | None,
    active_origin: str,
    last_broadcast: BroadcastRecord | None,
    metadata_providers: dict[str, BaseMetadataProvider],
    event: asyncio.Event,
    *,
    flags: UpdateFlag | None = None,
) -> BroadcastRecord | None:
    if not app:
        return last_broadcast

    now_ms = int(time.time() * 1000)
    origin_states: dict[str, State] = app["origin_states"]
    local_origins = set(app["pollers"].keys())
    flags = flags or UpdateFlag(0)

    snapshots: list[OriginSnapshot] = []
    for orig, raw in origin_states.items():
        if orig == active_origin and active_state:
            enriched = active_state
        else:
            enriched = await _enrich_state(State(raw), metadata_providers, event)

        snapshots.append(
            _build_origin_snapshot(
                enriched,
                raw,
                active_origin=active_origin,
                local_origins=local_origins,
                now_ms=app["origin_updated_at"][orig],
                speed=raw.get("speed"),
            )
        )

    snapshots.sort(key=lambda item: (not item["active"], item["origin"]))

    active_snapshot = next((s for s in snapshots if s["active"]), None)
    curr_snapshots = {s["origin"]: s for s in snapshots}

    if not _should_emit_now_playing(last_broadcast, curr_snapshots, flags):
        return last_broadcast

    payload = NowPlayingPayload(active=active_snapshot, origins=snapshots, server_time=now_ms)
    app["now_playing"] = payload
    for cq in app["now_playing_clients"]:
        cq.put_nowait(payload)

    return curr_snapshots


async def _enrich_state(
    state: State,
    metadata_providers: dict[str, BaseMetadataProvider],
    event: asyncio.Event,
) -> State:
    url = state.get("url", "")
    for provider in metadata_providers.values():
        if not provider.extract_id(url):
            continue

        if CLI_ARGS.fetch_episode_titles:
            state = await wait(provider.update_episode_title_in(state), event)

        state = await wait(provider.update_missing_metadata_in(state), event)
        break

    return state


async def drain_queue(
    event: asyncio.Event,
    queue: asyncio.Queue[State],
    queue_getter: Callable[[], Awaitable[State]],
    last_origin: str,
    last_state: State,
    app: Application | None = None,
) -> tuple[State | None, str, bool]:
    try:
        first_state = await wait(queue_getter(), event)
    except TimeoutError:
        return (
            State({**last_state, "origin": last_origin}) if last_origin else None,
            last_origin,
            True,
        )

    batch: list[State] = [first_state]
    while not queue.empty():
        batch.append(queue.get_nowait())

    now_ms = int(time.time() * 1000)
    origin: str = last_origin
    state: State | None = None

    for s in batch:
        s_origin = s.get("origin", "")
        if not s_origin:
            continue

        is_empty = _is_inactive_state(s)

        if is_empty:
            if app:
                app["origin_states"].pop(s_origin, None)
                app["origin_updated_at"].pop(s_origin, None)

            if s_origin == origin:
                origin = ""
                if app and app["origin_states"]:
                    # promote the next waiting origin immediately
                    next_origin = next(iter(app["origin_states"]))
                    origin = next_origin
                    state = State(app["origin_states"][next_origin])
                else:
                    state = State(origin=s_origin)
            continue

        if app:
            is_preferred = app.get("preferred_origin") == s_origin
            is_requeued_select = is_preferred and app["origin_states"].get(s_origin) == s
            if not is_requeued_select or s_origin not in app["origin_updated_at"]:
                app["origin_updated_at"][s_origin] = now_ms
            app["origin_states"][s_origin] = State(s)

            if is_preferred:
                origin = s_origin
                app["preferred_origin"] = None

        if not origin:
            origin = s_origin

        if s_origin == origin:
            state = s

    return state, cast(str, origin), False


async def consumer_loop(
    event: asyncio.Event,
    queue: asyncio.Queue[State],
    metadata_providers: dict[str, BaseMetadataProvider],
    discord: Discord,
    tracker: BaseTracker | None,
    app: Application | None = None,
) -> None:
    presence = Presence(discord)
    timer = Timer()

    # internal states
    last_state = State()
    last_origin: str = ""
    flags = UpdateFlag(0)
    tracker_tasks: set[asyncio.Task[None]] = set()
    last_broadcast: BroadcastRecord | None = None

    def _queue_get_with_timeout() -> Coroutine[Any, Any, State]:
        return asyncio.wait_for(queue.get(), timeout=1)

    states_logger = get_states_logger(verbose=CLI_ARGS.verbose)
    queue_get = _queue_get_with_timeout if CLI_ARGS.periodic_forced_updates else queue.get

    try:
        while not event.is_set():
            state, last_origin, timed_out = await drain_queue(
                event, queue, queue_get, last_origin, last_state, app
            )

            if state is not None:
                states_logger.send(state)
                state = await _enrich_state(state, metadata_providers, event)

                if state and not validate_state(state):
                    _LOGGER.debug("Invalid state received: %s", state)
                    _LOGGER.debug("Overriding invalid state with an empty one...")
                    state = State()

                if tracker:
                    task = asyncio.create_task(tracker.update(State(state)))
                    tracker_tasks.add(task)
                    task.add_done_callback(tracker_tasks.discard)

                    if (
                        api_rewatching := await wait(
                            tracker.get_rewatching(
                                state.get("url"),
                                disabled=bool(state.get("disable_tracking")),
                            ),
                            event,
                        )
                    ) is not None:
                        state["rewatching"] = api_rewatching

                flags = timer.tick(state, flags)

                try:
                    last_state = await presence.update(state, last_state, flags=flags)
                except Exception as e:
                    _LOGGER.exception("Failed to update presence: %s", e)
                    event.set()
                    break

            if not timed_out:
                last_broadcast = await _publish_now_playing(
                    app,
                    last_state if last_origin else None,
                    last_origin,
                    last_broadcast,
                    metadata_providers,
                    event,
                    flags=flags,
                )
            flags = UpdateFlag(0)
    finally:
        for task in tracker_tasks:
            task.cancel()
        await asyncio.gather(*tracker_tasks, return_exceptions=True)


async def async_main() -> None:
    discord = Discord()
    queue: asyncio.Queue[State] = asyncio.Queue()
    event = asyncio.Event()
    session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT))
    file_watcher_manager = FileWatcherManager(loop=asyncio.get_running_loop())
    tracker = BaseTracker.create(CLI_ARGS.tracker_mode, session)

    _metadata_providers: list[BaseMetadataProvider] = [
        MALMetadataProvider(session, file_watcher_manager),
        AniListMetadataProvider(session, file_watcher_manager),
    ]
    metadata_providers: dict[str, BaseMetadataProvider] = {}
    for p in _metadata_providers:
        metadata_providers[p.name] = p

    runner, webserver, app = None, None, None
    signal.signal(signal.SIGINT, lambda *_: _sigint_callback(event))  # type: ignore[reportUnknownArgumentType]
    tasks: list[asyncio.Task[Any]] = []

    try:
        if CLI_ARGS.enable_webserver:
            try:
                app = await get_app(queue, metadata_providers, tracker)
                runner, webserver = await start_app(app)
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise

                _LOGGER.error(
                    "Failed to bind to %s:%d. Is something else using the port? "
                    "Proceeding without webserver...",
                    CLI_ARGS.host,
                    CLI_ARGS.port,
                )

        discord.start()
        file_watcher_manager.start()

        tasks.append(
            asyncio.create_task(
                consumer_loop(event, queue, metadata_providers, discord, tracker, app),
                name="consumer",
            )
        )
        tasks.extend(
            [
                asyncio.create_task(
                    poll_player(poller, event, queue, session, file_watcher_manager, app),
                    name=poller.__class__.__name__,
                )
                for poller in CLI_ARGS.pollers
            ]
        )

        _LOGGER.info("Waiting for activity feed updates...")
        _LOGGER.info("Press CTRL+C to exit")

        with suppress(Bail):
            await asyncio.gather(*tasks)
    finally:
        _LOGGER.info("Shutting down...")
        event.set()

        for t in tasks:
            t.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)

        if webserver is not None and runner is not None:
            await runner.shutdown()
            await webserver.stop()
            await runner.cleanup()

        await session.close()
        file_watcher_manager.stop()
        discord.stop()
        await flush_writes()


def _sigint_callback(event: asyncio.Event) -> None:
    _LOGGER.info("Received CTRL+C")
    asyncio.get_running_loop().call_soon_threadsafe(lambda: event.set())


def main() -> None:
    init_logging()

    try:
        if CLI_ARGS.tracker_logout:
            if delete_tracker_token(CLI_ARGS.tracker_mode):
                _LOGGER.info("Removed %s token from keyring.", CLI_ARGS.tracker_mode.value)
            else:
                _LOGGER.info("No %s token found in keyring.", CLI_ARGS.tracker_mode.value)
            return

        if CLI_ARGS.tracker_login:
            tracker_cls = BaseTracker.registry.get(CLI_ARGS.tracker_mode)
            if tracker_cls is None:
                _LOGGER.error("Tracker mode %r is not supported yet.", CLI_ARGS.tracker_mode.value)
                sys.exit(1)
            tracker_cls.login()
            return
    except KeyboardInterrupt:
        print()
        _LOGGER.info("Exitting...")
        return

    print_cli_args()

    if not (CLI_ARGS.pollers or CLI_ARGS.enable_webserver):
        _LOGGER.error(
            "Nothing to run: use --pollers or --enable-webserver. Try --help for usage details."
        )
        sys.exit(1)

    asyncio.run(async_main())
