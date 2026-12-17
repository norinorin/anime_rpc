import argparse
import shlex

from anime_rpc import __name__, __version__
from anime_rpc.pollers import BasePoller
from anime_rpc.trackers.base_tracker import TrackerMode, get_tracker_token
from anime_rpc.ux import get_logger

_LOGGER = get_logger("cli")
_MINIMUM_INTERVAL = 5


class CLIArgs(argparse.Namespace):
    host: str
    port: int
    clear_on_pause: bool
    enable_webserver: bool
    pollers: list[BasePoller]
    fetch_episode_titles: bool
    scale_timestamps: bool
    interval: int
    periodic_forced_updates: bool
    use_oauth2: bool
    verbose: bool
    tracker_mode: TrackerMode
    tracker_threshold: float
    tracker_login: bool
    tracker_logout: bool


_parser = argparse.ArgumentParser(
    __name__,
    description="Discord anime integration (rich presence)",
    formatter_class=lambda prog: argparse.HelpFormatter(prog, max_help_position=40),
)
_parser.add_argument(
    "-v",
    "--version",
    action="version",
    version=f"%(prog)s {__version__}",
    help="show program's version number and exit",
)
_parser.add_argument(
    "--host",
    type=str,
    default="127.0.0.1",
    help="host to bind to if webserver is enabled",
)
_parser.add_argument(
    "--port",
    type=int,
    default=56727,
    help="port to bind to if webserver is enabled",
)
_parser.add_argument(
    "--clear-on-pause",
    action="store_true",
    help="clear rich presence on media pause",
)
_parser.add_argument(
    "--enable-webserver",
    action="store_true",
    help="enable webserver (userscript and UI editor integration)",
    default=False,
)
_parser.add_argument(
    "--use-oauth2",
    action="store_true",
    help="enable authentication (OAuth2) so you do not need to have a Discord client running",
    default=False,
)
POLLERS = BasePoller.get_pollers()


def parse_poller(s: str) -> BasePoller | None:
    part = s.strip()
    split = part.split(":")
    name = split[0]
    port = (len(split) > 1 and split[1].isdigit() and int(split[1])) or None

    if name not in POLLERS:
        raise argparse.ArgumentTypeError(
            f"unknown poller '{name}'. Options: {', '.join(POLLERS.keys())}"
        )

    return POLLERS[name](port=port)


_parser.add_argument(
    "--poller",
    action="append",
    dest="pollers",
    metavar="POLLER",
    help=(
        "poller to use; can be specified multiple times "
        "(e.g., --poller mpv:14567 --poller mpc); "
        f"options: {', '.join(POLLERS.keys())}"
    ),
    default=[],
    type=parse_poller,
)
_parser.add_argument(
    "--fetch-episode-titles",
    action="store_true",
    help=(
        "automatically fetch episode titles from MyAnimeList "
        "if ep_title is not present/captured by the match expression; "
        "requires `url` to be set to the corresponding MyAnimeList URL"
    ),
    default=False,
)
_parser.add_argument(
    "--no-scale-timestamps",
    dest="scale_timestamps",
    action="store_false",
    default=True,
    help=(
        "keep Discord start/end timestamps at actual media time and "
        "resynchronise periodically when playback speed is not 1x"
    ),
)
_parser.add_argument(
    "-i",
    "--interval",
    type=int,
    help="specify the interval in seconds for periodic updates; "
    "defaults to 0, meaning updates occur only on play/stop events; "
    "setting an interval ensures periodic updates in addition to play/stop events, "
    "useful if you want to always override Spotify activity "
    "if both are running at the same time",
    default=0,
)
_parser.add_argument(
    "--verbose",
    "-V",
    action="store_true",
    help="enable verbose logging",
    default=False,
)


def _parse_threshold(value: str) -> float:
    try:
        num = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid threshold: {value!r}") from exc
    if not (1 <= num <= 100):
        raise argparse.ArgumentTypeError("threshold must be between 1 and 100")
    return num


_parser.add_argument(
    "--tracker-mode",
    type=TrackerMode,
    choices=list(TrackerMode),
    default=TrackerMode.ANILIST,
    help="anime list tracker to use (default: anilist)",
)
_parser.add_argument(
    "--tracker-threshold",
    type=_parse_threshold,
    default=80.0,
    metavar="PERCENT",
    help="percentage of episode duration watched before bumping progress (1-100, default: 80)",
)
_parser.add_argument(
    "--tracker-login",
    action="store_true",
    help="authenticate and store token in the system keyring for --tracker-mode, then exit",
)
_parser.add_argument(
    "--tracker-logout",
    action="store_true",
    help="remove stored keyring token for --tracker-mode, then exit",
)
CLI_ARGS, _unknown_args = _parser.parse_known_args(namespace=CLIArgs)
CLI_ARGS.periodic_forced_updates = CLI_ARGS.interval >= _MINIMUM_INTERVAL


def print_cli_args() -> None:
    _LOGGER.info("Starting anime_rpc ver: %s", __version__)
    _LOGGER.info("Using OAuth2: %s", CLI_ARGS.use_oauth2)
    _LOGGER.info("Clear presence on pause: %s", CLI_ARGS.clear_on_pause)
    _LOGGER.info(
        "Pollers used: %s",
        ", ".join(
            f"{p.origin()}{(':' + str(p.port)) * (p.port is not None)}" for p in CLI_ARGS.pollers
        )
        or "none",
    )
    _LOGGER.info(
        "Webserver: %s",
        (CLI_ARGS.enable_webserver and "enabled") or "disabled",
    )
    _LOGGER.info("Fetch missing episode titles: %s", CLI_ARGS.fetch_episode_titles)
    _LOGGER.info("Scale timestamps: %s", CLI_ARGS.scale_timestamps)
    _LOGGER.info("Update interval: %ds", CLI_ARGS.interval)
    _LOGGER.info("Verbose logging: %s", CLI_ARGS.verbose)

    if get_tracker_token(CLI_ARGS.tracker_mode):
        _LOGGER.info("Tracker mode: %s", CLI_ARGS.tracker_mode.value)
        _LOGGER.info("Tracker threshold: %g%%", CLI_ARGS.tracker_threshold)

    if 0 < CLI_ARGS.interval < _MINIMUM_INTERVAL:
        _LOGGER.warning("Interval is set too low (<%d), ignoring...", _MINIMUM_INTERVAL)

    if _unknown_args:
        _LOGGER.warning("Unknown arguments: %s", shlex.join(_unknown_args))
