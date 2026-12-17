import { formatDuration } from "../utils.js";

const LINGER_MS = 4000;
const COLLAPSE_ANIM_MS = 320;

export function registerNowPlayingStore(Alpine) {
  Alpine.store("nowPlaying", {
    active: null,
    origins: [],
    visible: false,
    ending: false,
    switcherOpen: false,
    clearingOrigin: null,
    switchingOrigin: null,

    _tickNow: performance.now(),
    _lingerTimer: null,
    _hideTimer: null,
    _rafId: null,

    tintRgb: null,
    _lastSampledUrl: "",

    _eventSource: null,
    _reconnectTimer: null,
    _reconnectAttempt: 1,

    get isPlaying() {
      return Boolean(this.active && !this.ending && this.active.watching_state === 2);
    },

    get isPaused() {
      return Boolean(this.active && !this.ending && this.active.watching_state === 1);
    },

    get subtitleText() {
      if (!this.active) return "";
      const base = this.active.episode === "Movie" ? "Movie" : `Episode ${this.active.episode}`;
      return this.active.episode_title ? `${base} • ${this.active.episode_title}` : base;
    },

    get progressPercent() {
      return this.itemProgressPercent(this.active);
    },

    get elapsedLabel() {
      return formatDuration(this.itemPosition(this.active));
    },

    get durationLabel() {
      return this.active?.duration > 0 ? formatDuration(this.active.duration) : "--:--";
    },

    get cardStyle() {
      return this.tintRgb ? `--np-seed: rgb(${this.tintRgb});` : "";
    },

    get hasAnyPlaying() {
      return this.origins.some((o) => o.watching_state === 2);
    },

    connect() {
      if (this._reconnectTimer) {
        clearTimeout(this._reconnectTimer);
        this._reconnectTimer = null;
      }
      if (this._eventSource) {
        this._eventSource.close();
      }

      const es = new EventSource("/now-playing/events");
      es.onopen = () => {
        this._reconnectAttempt = 1;
      };

      es.onmessage = (e) => {
        try {
          this.applySnapshot(JSON.parse(e.data));
        } catch (err) {
          console.error("Failed to parse Now Playing payload:", err);
        }
      };

      es.onerror = () => {
        es.close();
        this.applySnapshot({ active: null, origins: [] });
        const backoffMs = Math.min(Math.pow(2, this._reconnectAttempt) * 1000, 30_000);
        this._reconnectAttempt++;
        this._reconnectTimer = setTimeout(() => this.connect(), backoffMs);
      };

      this._eventSource = es;
    },

    applySnapshot(payload) {
      const now = performance.now();
      this._tickNow = now;
      const serverTime = Number(payload?.server_time) || 0;
      const prevByOrigin = new Map(this.origins.map((o) => [o.origin, o]));

      this.origins = Array.isArray(payload?.origins)
        ? payload.origins.map((o) => {
          const prev = prevByOrigin.get(o.origin);
          const isUnchangedPoll = prev
            && prev.updated_at === o.updated_at
            && prev.position === o.position
            && prev.watching_state === o.watching_state
            && prev.speed === o.speed;

          if (isUnchangedPoll) {
            return { ...o, _syncedAt: prev._syncedAt };
          }

          const ageMs = o.watching_state === 2 && serverTime > 0 && o.updated_at > 0
            ? Math.max(0, serverTime - o.updated_at)
            : 0;
          const nextSyncedAt = now - ageMs;

          if (
            prev
            && prev._syncedAt != null
            && prev.watching_state === 2
            && o.watching_state === 2
            && prev.speed === o.speed
          ) {
            const predicted = this._computePosition(
              Number(prev.position) || 0,
              prev._syncedAt,
              prev.speed,
              prev.duration,
              now,
            );
            const incoming = this._computePosition(
              Number(o.position) || 0,
              nextSyncedAt,
              o.speed,
              o.duration,
              now,
            );
            if (Math.abs(incoming - predicted) < 1500) {
              return { ...o, position: prev.position, _syncedAt: prev._syncedAt };
            }
          }

          return { ...o, _syncedAt: nextSyncedAt };
        })
        : [];
      const nextActive = payload?.active || null;

      if (nextActive) {
        this._clearLifecycleTimers();
        this.ending = false;
        this.visible = true;
        this.active = this.origins.find((o) => o.origin === nextActive.origin) || nextActive;

        if (this.hasAnyPlaying) {
          this._startTicker();
        } else {
          this._stopTicker();
        }

        if ((nextActive.image_url || "") !== this._lastSampledUrl) {
          this.sampleArtworkColour(nextActive.image_url || "");
        }
        return;
      }

      if (this.visible && this.active && !this.ending) {
        this.active = {
          ...this.active,
          position: this.itemPosition(this.active),
        };
        this.ending = true;
        this._lingerTimer = setTimeout(() => {
          this.visible = false;
          this._hideTimer = setTimeout(() => {
            this.active = null;
            this.ending = false;
          }, COLLAPSE_ANIM_MS);
        }, LINGER_MS);
      }

      this._stopTicker();
    },

    _clearLifecycleTimers() {
      if (this._lingerTimer) {
        clearTimeout(this._lingerTimer);
        this._lingerTimer = null;
      }
      if (this._hideTimer) {
        clearTimeout(this._hideTimer);
        this._hideTimer = null;
      }
    },

    _computePosition(basePosition, syncedAt, speed, duration, now) {
      const parsed = typeof speed === "number" ? speed : Number.parseFloat(speed);
      const rate = Number.isFinite(parsed) && parsed > 0 ? parsed : 1;
      const elapsed = Math.max(0, now - syncedAt) * rate;
      const next = basePosition + elapsed;
      return duration > 0 ? Math.min(next, duration) : next;
    },

    _startTicker() {
      if (this._rafId !== null) return;

      const step = (now) => {
        if (!this.hasAnyPlaying) {
          this._rafId = null;
          return;
        }

        this._tickNow = now;
        this._rafId = requestAnimationFrame(step);
      };

      this._rafId = requestAnimationFrame(step);
    },

    _stopTicker() {
      if (this._rafId !== null) {
        cancelAnimationFrame(this._rafId);
        this._rafId = null;
      }
    },

    sampleArtworkColour(url) {
      this._lastSampledUrl = url;
      if (!url) {
        this.tintRgb = null;
        return;
      }

      const img = new Image();
      img.crossOrigin = "anonymous";
      img.decoding = "async";

      img.onload = () => {
        if (this._lastSampledUrl !== url) return;
        try {
          const size = 16;
          const canvas = document.createElement("canvas");
          canvas.width = size;
          canvas.height = size;
          const ctx = canvas.getContext("2d", { willReadFrequently: true });
          if (!ctx) {
            this.tintRgb = null;
            return;
          }

          ctx.drawImage(img, 0, 0, size, size);
          const { data } = ctx.getImageData(0, 0, size, size);

          let rSum = 0;
          let gSum = 0;
          let bSum = 0;
          let weightSum = 0;

          for (let i = 0; i < data.length; i += 4) {
            const alpha = data[i + 3];
            if (alpha < 128) continue;

            const r = data[i];
            const g = data[i + 1];
            const b = data[i + 2];
            const max = Math.max(r, g, b);
            const min = Math.min(r, g, b);
            const lum = (max + min) / 510;
            const sat = max === 0 ? 0 : (max - min) / max;

            // Prefer mid-tone saturated pixels over pure black/white borders
            const midToneBias = 1 - Math.abs(lum - 0.52);
            const weight = 0.15 + sat * 1.8 * Math.max(0.2, midToneBias);

            rSum += r * weight;
            gSum += g * weight;
            bSum += b * weight;
            weightSum += weight;
          }

          if (weightSum <= 0) {
            this.tintRgb = null;
            return;
          }

          const r = Math.round(rSum / weightSum);
          const g = Math.round(gSum / weightSum);
          const b = Math.round(bSum / weightSum);
          this.tintRgb = `${r}, ${g}, ${b}`;
        } catch {
          // CORS tainted canvas: fall back to CSS color-mix(in oklch, ...) theme tint
          this.tintRgb = null;
        }
      };

      img.onerror = () => {
        if (this._lastSampledUrl === url) {
          this.tintRgb = null;
        }
      };

      img.src = url;
    },

    async clearOrigin(origin = null) {
      const target = origin || this.active?.origin;
      if (!target || this.clearingOrigin) return;

      this.clearingOrigin = target;
      try {
        await fetch("/now-playing/clear", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ origin: target }),
        });
      } catch (err) {
        console.error("Failed to clear origin presence:", err);
      } finally {
        this.clearingOrigin = null;
      }
    },

    async selectOrigin(origin) {
      if (!origin || this.switchingOrigin) return;

      this.switchingOrigin = origin;
      try {
        const res = await fetch("/now-playing/select", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ origin }),
        });
        if (res.ok) {
          this.switcherOpen = false;
        }
      } catch (err) {
        console.error("Failed to switch active origin:", err);
      } finally {
        this.switchingOrigin = null;
      }
    },

    get hasStack() {
      return this.origins.length > 1;
    },

    itemPosition(item) {
      if (!item) return 0;
      const base = Number(item.position) || 0;
      if (this.ending || item.watching_state !== 2 || item._syncedAt == null) return base;
      return this._computePosition(
        base,
        item._syncedAt,
        item.speed,
        item.duration,
        this._tickNow,
      );
    },

    itemProgressPercent(item) {
      const dur = item?.duration || 0;
      if (dur <= 0) return 0;
      return Math.min(100, Math.max(0, (this.itemPosition(item) / dur) * 100));
    },
  });
}
