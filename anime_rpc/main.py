import asyncio
import errno
import signal
import sys
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import suppress
from pathlib import Path
from queue import Empty as QueueEmptyError
from typing import Any

import aiohttp
from aiohttp.web_app import Application

from anime_rpc.asyncio_helper import Bail, wait
from anime_rpc.cli import CLI_ARGS, print_cli_args
from anime_rpc.config import Config, parse_rpc_config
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
from anime_rpc.states import State, get_states_logger, validate_state
from anime_rpc.timer import Timer
from anime_rpc.trackers.base_tracker import BaseTracker, delete_tracker_token
from anime_rpc.ux import get_logger, init_logging
from anime_rpc.webserver import get_app, start_app

# fetch vars every 1 second
POLLING_INTERVAL = 1.0
REQUEST_TIMEOUT = 10.0

_LOGGER = get_logger("main")


async def poll_player(
    poller: BasePoller,
    event: asyncio.Event,
    queue: asyncio.Queue[State],
    session: aiohttp.ClientSession,
    file_watcher_manager: FileWatcherManager,
    app: Application | None,
) -> None:
    config: Config | None = None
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

            if current["active"] != new_active or current["filedir"] != new_filedir_str:
                current["active"] = new_active
                current["filedir"] = new_filedir_str

                for cq in app["sse_clients"]:
                    cq.put_nowait(app["pollers"])

        # user switches folder
        if filedir != new_filedir:
            _ = subscription and file_watcher_manager.unsubscribe(subscription)
            filedir = new_filedir
            config = None
            subscription = (
                file_watcher_manager.subscribe(filedir / ".rpc", parser=parse_rpc_config)
                if filedir
                else None
            )

        # drain the queue and get the latest change
        with suppress(QueueEmptyError):
            config = subscription and subscription.consume()

        if (
            config
            and filedir
            and not config.get("match")
            and (match := generate_regex_pattern(filedir))
        ):
            config["match"] = match

        if vars_ and config:
            state = poller.get_state(vars_, config)

        if app:
            current = app["pollers"][poller.origin()]
            new_active = bool(vars_)
            new_filedir_str = str(new_filedir) if new_filedir else None
            new_episode = poller.last_raw_episode if (vars_ and config) else None

            if (
                current["active"] != new_active
                or current["filedir"] != new_filedir_str
                or current["episode"] != new_episode
            ):
                current["active"] = new_active
                current["filedir"] = new_filedir_str
                current["episode"] = new_episode

                for cq in app["sse_clients"]:
                    cq.put_nowait(app["pollers"])

        await queue.put(state)

        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(event.wait(), timeout=POLLING_INTERVAL)


async def drain_queue(
    event: asyncio.Event,
    queue: asyncio.Queue[State],
    queue_getter: Callable[[], Awaitable[State]],
    last_origin: str,
    last_state: State,
) -> tuple[State | None, str]:
    try:
        first_state = await wait(queue_getter(), event)
    except TimeoutError:
        first_state = State({**last_state, "origin": last_origin})

    batch: list[State] = [first_state]
    while not queue.empty():
        batch.append(queue.get_nowait())

    origin = last_origin
    state = None

    for s in batch:
        s_origin = s.get("origin", "")
        if not s_origin:
            continue

        is_empty = len(s) <= 1

        if not is_empty and not origin:
            origin = s_origin

        # since multiple pollers can be used, one of them may return empty states,
        # which will interrupt an "active" poller, i.e., clear its presence.
        # ensure that exactly only one origin can occupy the rich presence at a time.
        if s_origin == origin:
            state = s
            # if last_state is empty
            # it's given up control
            if is_empty:
                origin = ""

    return state, origin


async def consumer_loop(
    event: asyncio.Event,
    queue: asyncio.Queue[State],
    metadata_providers: dict[str, BaseMetadataProvider],
    discord: Discord,
    tracker: BaseTracker | None,
) -> None:
    presence = Presence(discord)
    timer = Timer()

    # internal states
    last_state = State()
    last_origin: str = ""
    flags = UpdateFlag(0)
    tracker_tasks: set[asyncio.Task[None]] = set()

    def _queue_get_with_timeout() -> Coroutine[Any, Any, State]:
        return asyncio.wait_for(queue.get(), timeout=1)

    states_logger = get_states_logger(verbose=CLI_ARGS.verbose)
    queue_get = _queue_get_with_timeout if CLI_ARGS.periodic_forced_updates else queue.get

    try:
        while not event.is_set():
            state, last_origin = await drain_queue(event, queue, queue_get, last_origin, last_state)

            if state is None:
                continue

            states_logger.send(state)

            url = state.get("url", "")
            for provider in metadata_providers.values():
                # the naming may be unclear but this checks if the provider can
                # handle the url
                if not provider.extract_id(url):
                    continue

                if CLI_ARGS.fetch_episode_titles:
                    state = await wait(provider.update_episode_title_in(state), event)

                state = await wait(provider.update_missing_metadata_in(state), event)
                break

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
                consumer_loop(event, queue, metadata_providers, discord, tracker),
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
