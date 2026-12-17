from typing import TypedDict

from anime_rpc.pollers.base_poller import BasePoller as BasePoller
from anime_rpc.pollers.base_poller import Vars as Vars
from anime_rpc.pollers.mpc_poller import MPCPoller as MPCPoller
from anime_rpc.pollers.mpv_poller import MPVIPCPoller as MPVIPCPoller
from anime_rpc.pollers.mpv_poller import MPVWebUIPoller as MPVWebUIPoller


class PollerStatus(TypedDict):
    active: bool
    filedir: str | None
    display_name: str
    episode: str | None
    config_version: str | None
