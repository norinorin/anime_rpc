export function registerTrackerStore(Alpine) {
  Alpine.store("tracker", {
    enabled: false,
    mode: null,
    history: [],
    rewatching: null,
    activeMediaId: null,
    trackerEs: null,
    error: "",
    historyOpen: Alpine.store("ui").isDesktop,
    undoingId: null,
    refreshing: false,
    refreshCooldownUntil: 0,
    refreshRemaining: 0,
    _refreshTimer: null,

    async initTracker() {
      try {
        const res = await fetch("/tracker/status");
        if (!res.ok) return;
        const data = await res.json();
        this.enabled = data.enabled;
        this.mode = data.mode;
        this.history = data.history || [];
        this.rewatching = data.rewatching ?? null;

        if (this.trackerEs) {
          this.trackerEs.close();
          this.trackerEs = null;
        }

        if (this.enabled) {
          const es = new EventSource("/tracker/events");
          es.onmessage = (e) => {
            Object.assign(this, JSON.parse(e.data));
          };
          this.trackerEs = es;
        }
      } catch (e) {
        console.error("Failed to initialise tracker status:", e);
      }
    },

    canUndo(entry) {
      if (entry.undone) return false;
      const latest = this.history.find(
        (h) => h.media_id === entry.media_id && !h.undone,
      );
      return latest?.id === entry.id;
    },

    async undo(id) {
      if (this.undoingId) return;
      this.error = "";
      this.undoingId = id;
      try {
        const res = await fetch("/tracker/undo", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          this.error = err.error || "Undo failed";
        }
      } catch (e) {
        this.error = "Failed to reach daemon";
      } finally {
        this.undoingId = null;
      }
    },

    _syncRefreshCooldown() {
      this.refreshRemaining = Math.max(
        0,
        Math.ceil((this.refreshCooldownUntil - Date.now()) / 1000),
      );
      if (this.refreshRemaining === 0 && this._refreshTimer !== null) {
        clearInterval(this._refreshTimer);
        this._refreshTimer = null;
      }
    },

    _startRefreshCooldown(seconds) {
      this.refreshCooldownUntil = Date.now() + seconds * 1000;
      this._syncRefreshCooldown();
      if (this.refreshRemaining > 0 && this._refreshTimer === null) {
        this._refreshTimer = setInterval(() => this._syncRefreshCooldown(), 1000);
      }
    },

    async refresh() {
      if (this.refreshing || this.refreshRemaining > 0) return;

      this.refreshing = true;
      this.error = "";
      try {
        const res = await fetch("/tracker/refresh", { method: "POST" });
        const data = await res.json();
        if (data.retry_after > 0) {
          this._startRefreshCooldown(data.retry_after);
        }
        if (!data.ok && data.retry_after === 0) {
          this.error = data.message;
        }
      } catch {
        this.error = "Failed to refresh tracker state.";
      } finally {
        this.refreshing = false;
        if (this.error) {
          this.historyOpen = true;
        }
      }
    },
  });
}
