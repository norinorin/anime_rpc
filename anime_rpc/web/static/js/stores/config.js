import { applyEpisodeOffset } from "../utils.js";

export function registerConfigStore(Alpine) {
  Alpine.store("config", {
    title: "",
    url: "",
    image_url: "",
    rewatching: false,
    disable_tracking: false,
    episode_offset: 0,

    history: [],
    redoHistory: [],
    saveStatus: "idle", // 'idle' | 'saved' | 'failed'
    lastSavedDir: null,

    _snapshot() {
      return {
        title: this.title,
        url: this.url,
        image_url: this.image_url,
        rewatching: this.rewatching,
        disable_tracking: this.disable_tracking,
        episode_offset: this.episode_offset,
      };
    },

    _restore(snap) {
      if (!snap) return;
      this.title = snap.title ?? "";
      this.url = snap.url ?? "";
      this.image_url = snap.image_url ?? "";
      this.rewatching = Boolean(snap.rewatching);
      this.disable_tracking = Boolean(snap.disable_tracking);
      this.episode_offset = Number(snap.episode_offset) || 0;
    },

    get isRewatchingManaged() {
      const tracker = Alpine.store("tracker");
      return (
        tracker.enabled
        && !this.disable_tracking
        && tracker.rewatching !== null
      );
    },

    get effectiveRewatching() {
      return this.isRewatchingManaged
        ? Boolean(Alpine.store("tracker").rewatching)
        : Boolean(this.rewatching);
    },

    get parsedEpisodeOffset() {
      const n = Number.parseInt(this.episode_offset, 10);
      return Number.isNaN(n) ? 0 : n;
    },

    get episodeTranslationPreview() {
      const offset = this.parsedEpisodeOffset;
      const rawEp = Alpine.store("daemon").activePoller?.episode;

      if (rawEp) {
        if (rawEp === "Movie") {
          return {
            text: "Movie (offset ignored)",
            isExample: false,
            invalid: false,
          };
        }
        if (offset === 0) {
          return {
            text: `Current: Ep ${rawEp}`,
            isExample: false,
            invalid: false,
          };
        }
        const translated = applyEpisodeOffset(rawEp, offset);
        const translatedNum = Number(translated);
        return {
          from: `Ep ${rawEp}`,
          to: `Ep ${translated}`,
          isExample: false,
          invalid: !Number.isNaN(translatedNum) && translatedNum <= 0,
        };
      }

      if (offset === 0) return null;

      const sampleBase = offset < 0 ? 1 - offset : 1;
      return {
        from: `Ep ${sampleBase}`,
        to: `Ep ${sampleBase + offset}`,
        isExample: true,
        invalid: false,
      };
    },

    get saveTargetDir() {
      return Alpine.store("daemon").activePoller?.filedir || null;
    },

    pushHistory() {
      this.history.push(this._snapshot());
      if (this.history.length > 20) this.history.shift();
      this.redoHistory = [];
    },

    undo() {
      if (this.history.length > 0) {
        this.redoHistory.push(this._snapshot());
        this._restore(this.history.pop());
        Alpine.store("search").query = this.title || Alpine.store("daemon").titlePlaceholder;
      }
    },

    redo() {
      if (this.redoHistory.length > 0) {
        this.history.push(this._snapshot());
        this._restore(this.redoHistory.pop());
        Alpine.store("search").query = this.title || Alpine.store("daemon").titlePlaceholder;
      }
    },

    stepEpisodeOffset(delta) {
      this.episode_offset = this.parsedEpisodeOffset + delta;
    },

    async loadRpcConfig(filedir) {
      this.pushHistory();
      try {
        const res = await fetch(`/rpc?dir=${encodeURIComponent(filedir)}`);
        if (!res.ok) return;
        const loaded = await res.json();
        this.title = loaded.title || "";
        this.url = loaded.url || "";
        this.image_url = loaded.image_url || "";
        this.rewatching = Boolean(loaded.rewatching);
        this.disable_tracking = Boolean(loaded.disable_tracking);
        this.episode_offset = Number(loaded.episode_offset) || 0;
        Alpine.store("search").query = this.title || Alpine.store("daemon").titlePlaceholder;
      } catch (e) {
        console.error("Failed to load RPC config:", e);
      }
    },

    async saveConfig(targetDir = null) {
      const dir = targetDir || Alpine.store("daemon").activePoller?.filedir;
      if (!dir) return;

      try {
        const res = await fetch("/rpc", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            dir,
            title: this.title,
            url: this.url,
            image_url: this.image_url,
            rewatching: this.rewatching,
            disable_tracking: this.disable_tracking,
            episode_offset: this.parsedEpisodeOffset,
          }),
        });

        if (res.ok) {
          this.lastSavedDir = dir;
          this.saveStatus = "saved";
        } else {
          const err = await res.json().catch(() => ({}));
          console.error("Failed to save RPC config:", res.status, dir, err);
          this.saveStatus = "failed";
        }
      } catch (e) {
        console.error("Failed to save RPC config:", e);
        this.saveStatus = "failed";
      }

      setTimeout(() => {
        this.saveStatus = "idle";
      }, 2000);
    },

    async saveConfigAs() {
      try {
        const res = await fetch("/browse", { method: "POST" });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          console.error("Failed to open folder dialogue:", res.status, err);
          this.saveStatus = "failed";
          setTimeout(() => {
            this.saveStatus = "idle";
          }, 2000);
          return;
        }
        const { dir } = await res.json();
        if (dir) await this.saveConfig(dir);
      } catch (e) {
        console.error("Failed to open folder dialogue:", e);
      }
    },

    savePrimary(shiftHeld = false) {
      const canSaveAs = Alpine.store("ui").canSaveAs;
      if (this.saveTargetDir && (!shiftHeld || !canSaveAs)) {
        return this.saveConfig();
      }
      if (canSaveAs) return this.saveConfigAs();
    },

    clearForm() {
      this.title = "";
      this.url = "";
      this.image_url = "";
      this.rewatching = false;
      this.disable_tracking = false;
      this.episode_offset = 0;

      const daemon = Alpine.store("daemon");
      daemon.activeFiledir = null;
      daemon.titlePlaceholder = "";
    },
  });
}
