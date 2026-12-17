from __future__ import annotations

import hashlib
import json
from io import TextIOWrapper
from typing import TypedDict

from anime_rpc.ux import get_logger

_LOGGER = get_logger("config")


class Config(TypedDict):
    # fmt: off
    # REQUIRED SETTINGS unless url is set to MAL
    title: str
    image_url: str

    # OPTIONAL SETTINGS
    url: str                # defaults to ""
    rewatching: bool        # defaults to False
    episode_offset: int     # defaults to 0
    disable_tracking: bool  # defaults to False
    application_id: int     # defaults to DEFAULT_APPLICATION_ID
    match: str              # will attempt to generate a regex pattern if not set


def _parse_bool(value: str | int | None) -> bool:
    if value is None:
        return False

    if isinstance(value, int):
        return bool(value)

    if value.lower().strip() == "true":
        return True

    if value.isdigit():
        return bool(int(value))

    return False


def _parse_int(value: str | int | None, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, int):
        return value
    try:
        return int(value.strip())
    except ValueError:
        _LOGGER.warning("Invalid integer %r in .rpc, defaulting to %d", value, default)
        return default


def parse_rpc_config(handle: TextIOWrapper) -> Config:
    config: Config = {}  # type: ignore[reportGeneralTypeIssues]
    valid_keys = {*Config.__annotations__.keys()}

    for line in handle:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if stripped.count("=") == 0:
            _LOGGER.warning("Ignoring line with invalid syntax %r in .rpc", stripped)
            continue

        _LOGGER.debug("Parsing line %s", stripped)
        key, value = stripped.split("=", maxsplit=1)

        if key not in valid_keys:
            _LOGGER.warning("Ignoring invalid key %r with value %r in .rpc", key, value)
            continue

        config[key] = value.strip()

    # optional settings
    config.setdefault("url", "")
    config["rewatching"] = bool(_parse_bool(config.get("rewatching")))
    config["disable_tracking"] = bool(_parse_bool(config.get("disable_tracking")))
    config["episode_offset"] = _parse_int(config.get("episode_offset"), 0)
    config["application_id"] = config.get("application_id", "default")
    return config


def normalise_editable_config(config: Config) -> dict[str, str | bool | int]:
    return {
        "title": (config.get("title") or "").strip(),
        "url": (config.get("url") or "").strip(),
        "image_url": (config.get("image_url") or "").strip(),
        "rewatching": bool(config.get("rewatching")),
        "disable_tracking": bool(config.get("disable_tracking")),
        "episode_offset": _parse_int(config.get("episode_offset"), 0),
    }


def config_version(config: Config | None) -> str | None:
    if not config:
        return None
    payload = normalise_editable_config(config)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.blake2b(raw, digest_size=8).hexdigest()
