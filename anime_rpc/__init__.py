__version__: str

try:
    # _version.py is dynamically generated during build time
    from anime_rpc._version import (
        __version__ as __version__,
    )
except ImportError:
    __version__ = "0.0.0+unknown"

__author__ = "norinorin"
