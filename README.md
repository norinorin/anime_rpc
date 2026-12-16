<h1 align="center">
  Anime RPC
  <a href="LICENSE"><img alt="license" src="https://img.shields.io/badge/License-MIT-yellow.svg" /></a>
  <a><img alt="latest commit" src="https://img.shields.io/github/last-commit/norinorin/anime_rpc/main" /></a>
  <a><img alt="python version" src="https://img.shields.io/badge/python->=3.10-blue.svg" /></a>
</h1>

<p align="center">
  A Discord Rich Presence integration that shows what anime (or really, anything) you are watching.
</p>

<p align="center">
  <img alt="ui showcase" src="assets/docs/grid.png" width="75%"/>
</p>

## Features

- **Discord Rich Presence without running Discord**\
  Show what you’re watching without needing the Discord client open via OAuth2.

- **Automatic anime episode tracking & metadata scraping**\
  Sync episodes, as well as scrape anime details and episode info from MyAnimeList/AniList with caching.

- **Dynamic activity name**\
  The activity status adapts to what you’re watching, showing the anime title instead of a generic label on the member list (see [#14](https://github.com/norinorin/anime_rpc/pull/14)).

- **Userscripts for power users**\
  Easily write your own custom scripts to support any streaming service (see [examples](/userscripts/services/)).

## Installation

<details>

<summary>Using uv</summary>

Make sure [uv](https://docs.astral.sh/uv/getting-started/installation/#pypi) is installed, then run:

```sh
# Install it
uv tool install https://github.com/norinorin/anime_rpc.git

# Run it
anime_rpc -h

# Or if it's not in PATH
uv tool run anime_rpc -h
```

</details>

<details>

<summary>Using Nix Flakes + Home Manager</summary>

1. Add `anime_rpc.url = "github:norinorin/anime_rpc"` to your inputs.
2. Import the home module `inputs.anime_rpc.homeModules.anime_rpc`.
3. Enable the service:

```nix
# home.nix
programs.anime_rpc = {
  enable = true;
  ui.enable = true;
  settings = {
    webserver = {
      enable = true;
      # bind to a specific interface; defaults to localhost (127.0.0.1) when unset
      host = "192.168.1.100";
    };
    tracker = {
      mode = "anilist";
      threshold = 80;
    };
    pollers = {
      # this requires an overlay to patch the simple-mpv-webui script
      # `nixpkgs.overlays = [inputs.anime_rpc.overlays.default];`
      mpvWebui = {
        enable = true;
        port = 14567; # omit this if you use the default port
      };
      mpc.enable = true;
    };
    fetchEpisodeTitles = true;
  };
};
```

</details>

## Local Playback Configuration (Downloaded Episodes)

**anime_rpc** looks for a configuration file named `.rpc` (short for Rich Presence Config—not to be confused with Remote Procedure Call, or even Rich Presence Client :p) in the anime folder you're watching. If no such file is found, the folder is ignored.

There are two ways to set the metadata:

<details>

<summary>1. Automatically via WebUI (recommended)</summary>

To use the WebUI, run `anime_rpc` with the `--enable-webserver` flag, and head to `http://127.0.0.1:56727`.

</details>

<details>

<summary>2. Automatically via scraper</summary>

To use the scraper, you only need to set the `url` key to the respective MAL/AniList page. This will automatically get the title, image URL, and episode titles (if run using `--fetch-episode-titles`) for the presence.

Example:

```env
# /home/<user>/Videos/One Piece/.rpc
url=https://myanimelist.net/anime/21/One_Piece
```

</details>

<details>

<summary>3. Manually</summary>

Refer to [the example config](example.rpc) to get started.

</details>

##### See the table below for more information:

| Key               | Default Value                                                                                                            | Editable on WebUI | Description                                                                                                                                                          |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------ | :---------------: | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| title\*           | Scraped from the respective provider if `url` is a supported metadata provider URL                                       |        Yes        | Title of the anime, used in the Rich Presence.                                                                                                                       |
| match\*           | Auto-generated if folder has more than one video file or `url` belongs to a movie entry on a supported metadata provider |        No         | Regex pattern used to extract episode metadata from filenames. Must include a named group `ep` that matches numbers, or use `movie` for movies.                      |
| image_url?        | AniList logo, or scraped from the respective provider if `url` is a supported metadata provider URL                      |        Yes        | Image shown in Rich Presence.                                                                                                                                        |
| url?              | `""`                                                                                                                     |        Yes        | Set to a supported metadata provider URL to enable scraping for metadata and episode titles (see [Metadata Providers](#2-metadata-providers)).                       |
| rewatching?       | `0`                                                                                                                      |        Yes        | Set to `1` if you're rewatching the anime. This value is managed automatically if you have tracker enabled.                                                          |
| application_id?   | `1088900742523392133` (anime)                                                                                            |        No         | Discord application ID. To display "Watching a stream" instead for non-anime use, use `stream`. Otherwise, you can create your own app and use its `application_id`. |
| disable_tracking? | `0`                                                                                                                      |        Yes        | Tracking is enabled by default when logged in via --tracker-login; set to `1` to disable tracking for a specific folder.                                             |
| episode_offset?   | `0`                                                                                                                      |        Yes        | Shift episode number, e.g., a value of `-12` will shift EP 13 -> 1 in Season 2.                                                                                      |

\* If one of these is missing, the folder is ignored.

? Optional.

## Supported Platforms

### 1. Pollers

| Platform | CLI Flag                    | Description                                                                                                    |
| -------- | --------------------------- | -------------------------------------------------------------------------------------------------------------- |
| mpv      | `--poller mpv-webui[:port]` | Polls mpv via [simple-mpv-webui](https://github.com/open-dynaMIX/simple-mpv-webui). Port defaults to **8080**. |
| mpc      | `--poller mpc[:port]`       | Polls MPC via its web interface. Port defaults to **13579**.                                                   |
| ...      | ...                         | ...                                                                                                            |

### 2. Metadata Providers

Setting `url` in `.rpc` to an anime's page on one of these supported platforms enables automatic metadata scraping and episode tracking:

| Provider    | Metadata | Tracking<sup>a</sup> | Episode Title Fetching<sup>b</sup> | Note                                                       |
| ----------- | :------: | :------------------: | :--------------------------------: | ---------------------------------------------------------- |
| MyAnimeList |   Yes    |          No          |                Yes                 | -                                                          |
| AniList     |   Yes    |         Yes          |              Partial               | Episode title fetching is delegated to MAL when available. |
| ...         |   ...    |         ...          |                ...                 | ...                                                        |

<sup>a</sup> For automatic episode tracking, use `--tracker-login` first with the corresponding `--tracker-mode`, e.g., `anime_rpc --tracker-login --tracker-mode anilist`.

<sup>b</sup> For automatic episode title fetching, use `--fetch-episode-titles`.

### 3. Userscripts (Web Streaming)

Userscripts (read more on them [here](https://github.com/OpenUserJs/OpenUserJS.org/wiki/Userscript-beginners-HOWTO) if you've never heard of them) require a two-step installation: (1) the [core engine](https://raw.githubusercontent.com/norinorin/anime_rpc/refs/heads/main/userscripts/core.user.js), and then (2) the scraper for each website you want to use:

| Website  | Installation Link                                                                                                                                                                                                                                                                            | Description                                                                                                                                                                                                                                                                                                                      |
| -------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| YouTube  | [Install scraper](https://raw.githubusercontent.com/norinorin/anime_rpc/refs/heads/main/userscripts/services/youtube.user.js)                                                                                                                                                                | Supported channels: [@MuseAsia](https://www.youtube.com/@MuseAsia) and [@MuseIndonesia](https://www.youtube.com/@MuseIndonesia).<br><br>Caution: It may not work properly due to their inconsistent formatting. We have no reliable way of knowing whether the video is an actual anime or just commentary, PV, highlights, etc. |
| BiliBili | [Install scraper](https://raw.githubusercontent.com/norinorin/anime_rpc/refs/heads/main/userscripts/services/bilibili.user.js)                                                                                                                                                               | -                                                                                                                                                                                                                                                                                                                                |
| AniWatch | [Install scraper](https://raw.githubusercontent.com/norinorin/anime_rpc/refs/heads/main/userscripts/services/aniwatch/aniwatch.user.js)<br>[Install iframe helper](https://raw.githubusercontent.com/norinorin/anime_rpc/refs/heads/main/userscripts/services/aniwatch/iframehelper.user.js) | Both scraper and iframe helper userscripts need to be installed.                                                                                                                                                                                                                                                                 |
| ...      | ...                                                                                                                                                                                                                                                                                          | ...                                                                                                                                                                                                                                                                                                                              |

## License

MIT
