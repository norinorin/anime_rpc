from pathlib import Path

from platformdirs import user_cache_dir

from anime_rpc import __author__, __name__

__all__: tuple[str, ...] = ("BASE_CACHE_DIR", "METADATA_CACHE_DIR")

BASE_CACHE_DIR = Path(user_cache_dir(__name__, __author__))
METADATA_CACHE_DIR = BASE_CACHE_DIR / "metadata"
METADATA_CACHE_DIR.mkdir(parents=True, exist_ok=True)
METADATA_CACHE_TTL_MS = 7 * 24 * 60 * 60 * 1000  # 7 days
TRACKER_CACHE_DIR = BASE_CACHE_DIR / "tracker"
TRACKER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
