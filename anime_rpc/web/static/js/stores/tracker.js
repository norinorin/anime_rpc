export function registerTrackerStore(Alpine) {
  Alpine.store("tracker", {
    enabled: false,
    mode: null,
    history: [],
    rewatching: null,
    trackerEs: null,
    error: "",
    historyOpen: true,
    undoingId: null,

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
        console.error("Failed to initialize tracker status:", e);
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
  });
}
