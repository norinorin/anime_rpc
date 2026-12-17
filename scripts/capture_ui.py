#!/usr/bin/env python3
# type: ignore
import argparse
import json
import mimetypes
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from anime_rpc.web.assets import STATIC_MIME_TYPES, render_html

NOW_MS = int(time.time() * 1000)

FALLBACK_COVER = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def fetch_anilist_covers(media_ids: list[int]) -> dict[int, str]:
    query = """
    query ($ids: [Int]) {
      Page(perPage: 10) {
        media(id_in: $ids, type: ANIME) {
          id
          coverImage { large }
        }
      }
    }
    """
    try:
        req = urllib.request.Request(
            "https://graphql.anilist.co",
            data=json.dumps({"query": query, "variables": {"ids": media_ids}}).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "anime-rpc-screenshot"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            data = json.loads(resp.read().decode())
            return {m["id"]: m["coverImage"]["large"] for m in data["data"]["Page"]["media"]}
    except Exception:
        return {}


def build_mocks():
    covers = fetch_anilist_covers([182255, 154587, 170068])
    frieren_s2 = covers.get(182255, FALLBACK_COVER)
    frieren_s1 = covers.get(154587, FALLBACK_COVER)
    frieren_ona = covers.get(170068, FALLBACK_COVER)

    pollers = {
        "mpv": {
            "display_name": "mpv",
            "active": True,
            "filedir": "/Videos/Anime/Sousou no Frieren 2nd Season",
            "episode": "3",
        },
        "mpc": {
            "display_name": "MPC",
            "active": False,
            "filedir": "",
            "episode": None,
        },
    }

    rpc = {
        "title": "葬送のフリーレン 第2期",
        "url": "https://anilist.co/anime/182255",
        "image_url": frieren_s2,
        "rewatching": False,
        "disable_tracking": False,
        "episode_offset": 0,
    }

    active_np = {
        "origin": "mpv",
        "display_name": pollers["mpv"]["display_name"],
        "is_local": True,
        "active": True,
        "title": rpc["title"],
        "episode": pollers["mpv"]["episode"],
        "episode_title": "Somewhere She'd Like",
        "url": rpc["url"],
        "image_url": frieren_s2,
        "watching_state": 2,
        "position": (8 * 60 + 42) * 1000,
        "duration": 24 * 60 * 1000,
        "speed": 1.0,
        "rewatching": rpc["rewatching"],
        "disable_tracking": rpc["disable_tracking"],
        "updated_at": NOW_MS,
    }

    now_playing = {
        "server_time": NOW_MS,
        "active": active_np,
        "origins": [active_np],
    }

    tracker = {
        "enabled": True,
        "mode": "anilist",
        "rewatching": False,
        "activeMediaId": 182255,
        "history": [
            {
                "id": "evt-4",
                "media_id": 182255,
                "title": "葬送のフリーレン 第2期",
                "url": "https://anilist.co/anime/182255",
                "prev_progress": 2,
                "new_progress": 3,
                "new_status": "CURRENT",
                "timestamp": NOW_MS - 2 * 60 * 1000,
                "undone": False,
            },
            {
                "id": "evt-3",
                "media_id": 182255,
                "title": "葬送のフリーレン 第2期",
                "url": "https://anilist.co/anime/182255",
                "prev_progress": 1,
                "new_progress": 2,
                "new_status": "CURRENT",
                "timestamp": NOW_MS - 26 * 60 * 1000,
                "undone": False,
            },
            {
                "id": "evt-2",
                "media_id": 182255,
                "title": "葬送のフリーレン 第2期",
                "url": "https://anilist.co/anime/182255",
                "prev_progress": 0,
                "new_progress": 1,
                "new_status": "CURRENT",
                "timestamp": NOW_MS - 50 * 60 * 1000,
                "undone": False,
            },
            {
                "id": "evt-1",
                "media_id": 154587,
                "title": "葬送のフリーレン",
                "url": "https://anilist.co/anime/154587",
                "prev_progress": 27,
                "new_progress": 28,
                "new_status": "COMPLETED",
                "timestamp": NOW_MS - 4 * 3600 * 1000,
                "undone": False,
            },
        ],
    }

    search = [
        {
            "id": 182255,
            "title": "Sousou no Frieren 2nd Season",
            "url": "https://anilist.co/anime/182255",
            "image_url": frieren_s2,
            "score": 910,
            "media_format": "TV",
            "year": 2026,
            "status": "RELEASING",
        },
        {
            "id": 154587,
            "title": "Sousou no Frieren",
            "url": "https://anilist.co/anime/154587",
            "image_url": frieren_s1,
            "score": 914,
            "media_format": "TV",
            "year": 2023,
            "status": "FINISHED",
        },
        {
            "id": 170068,
            "title": "Sousou no Frieren: ●● no Mahou",
            "url": "https://anilist.co/anime/170068",
            "image_url": frieren_ona,
            "score": 738,
            "media_format": "ONA",
            "year": 2023,
            "status": "FINISHED",
        },
    ]

    return pollers, rpc, tracker, search, now_playing


def make_handler(html_bytes: bytes, static_dir: Path, mocks: tuple, stop_event: threading.Event):
    pollers, rpc, tracker, search, now_playing = mocks

    class MockHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_sse(self, payload):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                msg = f"data: {json.dumps(payload)}\n\n".encode()
                self.wfile.write(msg)
                self.wfile.flush()
                stop_event.wait(timeout=30)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _send_static(self, rel_path: str):
            target = (static_dir / rel_path).resolve()
            if not target.is_relative_to(static_dir) or not target.is_file():
                self.send_error(404)
                return

            content_type = (
                STATIC_MIME_TYPES.get(target.suffix.lower())
                or mimetypes.guess_type(target.name)[0]
                or "application/octet-stream"
            )
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
            elif path.startswith("/static/"):
                self._send_static(path.removeprefix("/static/"))
            elif path == "/pollers/events":
                self._send_sse(pollers)
            elif path == "/now-playing/events":
                self._send_sse(now_playing)
            elif path == "/tracker/events":
                self._send_sse(tracker)
            elif path == "/tracker/status":
                self._send_json(tracker)
            elif path == "/rpc":
                self._send_json(rpc)
            elif path == "/search":
                self._send_json(search)
            else:
                self.send_error(404)

    return MockHandler


def fit_viewport_to_preview(page, width: int = 1220, initial_height: int = 1240):
    page.set_viewport_size({"width": width, "height": initial_height})
    page.wait_for_function(
        """() => {
            const img = document.querySelector('.rpc-card img');
            return img && img.complete && img.naturalHeight > 0;
        }"""
    )
    delta = page.evaluate(
        """() => {
            const card = document.querySelector('.rpc-card');
            const pollerRow = card.firstElementChild;
            const img = card.querySelector('img');

            const cardRect = card.getBoundingClientRect();
            const pollerRect = pollerRow.getBoundingClientRect();
            const imgRect = img.getBoundingClientRect();

            const topGap = pollerRect.top - cardRect.top;
            const bottomGap = cardRect.bottom - imgRect.bottom;
            return bottomGap - topGap;
        }"""
    )
    exact_height = round(initial_height - (delta / 0.85))
    page.set_viewport_size({"width": width, "height": exact_height})
    return exact_height


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("ui.png"))
    args = parser.parse_args()

    static_dir = args.html.parent.resolve()
    rendered_html = render_html(args.html.name, static_dir=static_dir).encode("utf-8")

    mocks = build_mocks()
    stop_event = threading.Event()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(rendered_html, static_dir, mocks, stop_event)
    )
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(
                viewport={"width": 1220, "height": 1240},
                device_scale_factor=0.9,
            )
            page.on("pageerror", lambda err: print("PAGEERROR:", err))
            page.on(
                "console",
                lambda msg: print("CONSOLE:", msg.type, msg.text) if msg.type == "error" else None,
            )
            page.on(
                "response",
                lambda res: print("404:", res.url) if res.status == 404 else None,
            )

            page.set_default_timeout(3000)
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")

            page.keyboard.press("Alt+p")
            search_input = page.locator("input[placeholder='Search title...']")
            search_input.fill("Frieren")
            search_input.press("Enter")
            page.wait_for_selector("#result-0")
            page.keyboard.press("ArrowDown")

            page.wait_for_load_state("networkidle")
            page.wait_for_selector(".now-playing-collapse.is-open")
            page.wait_for_function(
                """() => {
                    const img = document.querySelector('.now-playing-artwork');
                    return !img || !img.getAttribute('src') || (img.complete && img.naturalHeight > 0);
                }"""
            )
            page.wait_for_timeout(350)

            fitted_h = fit_viewport_to_preview(page, width=1220, initial_height=1420)
            print(f"Fitted viewport: 1220x{fitted_h}")
            page.wait_for_timeout(500)

            page.add_style_tag(
                content="""
                html, body { background: transparent !important; }
                body > div:first-of-type {
                    position: relative !important;
                    border-radius: 20px !important;
                    clip-path: inset(0 round 20px) !important;
                    overflow: hidden !important;
                    border: 1px solid rgba(255, 255, 255, 0.08) !important;
                }
                .marquee-track {
                    display: block;
                    width: 100%;
                    animation: none;
                }
                .rpc-card [class*="max-w-"]:has(.marquee-item) {
                    display: block;
                    flex: 1 1 0%;
                    min-width: 0;
                    width: auto;
                    max-width: none;
                    margin-left: 1rem;
                }
                .marquee-item {
                    width: 100%;
                    overflow: hidden;
                    text-overflow: ellipsis;
                    padding-right: 0;
                }
                .rpc-card [class*="max-w-"] .marquee-item {
                    text-align: right;
                }
                .marquee-duplicate {
                    display: none;
                }
                """
            )
            page.locator("body > div").first.screenshot(path=str(args.out), omit_background=True)
            browser.close()
    finally:
        stop_event.set()
        server.shutdown()


if __name__ == "__main__":
    main()
