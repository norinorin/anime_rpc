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
    savedSnapshot: null,
    loadedFiledir: null,
    externalChangeDir: null,
    reloadedNotice: false,
    _reloadNoticeTimer: null,
    _inFlightSave: null, // { dir, snapshot }
    _loadingDir: null,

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

    _normaliseSnapshot(snap) {
      const offset = Number.parseInt(snap.episode_offset, 10);
      return {
        title: (snap.title ?? "").trim(),
        url: (snap.url ?? "").trim(),
        image_url: (snap.image_url ?? "").trim(),
        rewatching: Boolean(snap.rewatching),
        disable_tracking: Boolean(snap.disable_tracking),
        episode_offset: Number.isNaN(offset) ? 0 : offset,
      };
    },

    _snapshotsEqual(a, b) {
      const na = this._normaliseSnapshot(a);
      const nb = this._normaliseSnapshot(b);
      return Object.keys(na).every((k) => na[k] === nb[k]);
    },

    _isSnapshotEmpty(snap) {
      return this._snapshotsEqual(snap, {});
    },

    get isDirty() {
      return !this._snapshotsEqual(this._snapshot(), this.savedSnapshot ?? {});
    },

    _applyLoaded(loaded) {
      this.title = loaded.title || "";
      this.url = loaded.url || "";
      this.image_url = loaded.image_url || "";
      this.rewatching = Boolean(loaded.rewatching);
      this.disable_tracking = Boolean(loaded.disable_tracking);
      this.episode_offset = Number(loaded.episode_offset) || 0;
      this.markSaved();
      Alpine.store("search").query = this.title || Alpine.store("daemon").titlePlaceholder;
    },

    _flashReloaded() {
      if (this._reloadNoticeTimer) clearTimeout(this._reloadNoticeTimer);
      this.reloadedNotice = true;
      this._reloadNoticeTimer = setTimeout(() => {
        this.reloadedNotice = false;
        this._reloadNoticeTimer = null;
      }, 2000);
    },

    async _fetchRpcConfig(filedir) {
      const res = await fetch(`/rpc?dir=${encodeURIComponent(filedir)}`);
      if (res.ok) return await res.json();
      if (res.status === 404) {
        const err = await res.json().catch(() => null);
        if (err?.error === "Not found") return {};
      }
      return null;
    },

    async loadRpcConfig(filedir) {
      if (this.externalChangeDir !== filedir) {
        this.externalChangeDir = null;
      }
      this.loadedFiledir = filedir;
      this._loadingDir = filedir;
      try {
        const loaded = await this._fetchRpcConfig(filedir);
        if (!loaded || filedir !== this.loadedFiledir) return;
        this.externalChangeDir = null;
        this._applyLoaded(loaded);
      } catch (e) {
        console.error("Failed to load RPC config:", e);
      } finally {
        if (this._loadingDir === filedir) this._loadingDir = null;
      }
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
      return this.loadedFiledir || Alpine.store("daemon").activePoller?.filedir || null;
    },

    pushHistory(snap = this._snapshot()) {
      const norm = this._normaliseSnapshot(snap);
      const prev = this.history.at(-1);
      if (prev && this._snapshotsEqual(prev, norm)) return;
      this.history.push(norm);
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

    async saveConfig(targetDir = null) {
      const dir = targetDir || this.saveTargetDir;
      if (!dir) return false;

      let ok = false;
      const sent = this._normaliseSnapshot(this._snapshot());
      this._inFlightSave = { dir, snapshot: sent };

      try {
        const res = await fetch("/rpc", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ dir, ...sent }),
        });

        if (res.ok) {
          this.lastSavedDir = dir;
          this.loadedFiledir = dir;
          this.savedSnapshot = sent;
          this.externalChangeDir = null;
          this.saveStatus = "saved";
          ok = true;
          Alpine.store("daemon").resolvePendingSave(dir);
        } else {
          const err = await res.json().catch(() => ({}));
          console.error("Failed to save RPC config:", res.status, dir, err);
          this.saveStatus = "failed";
        }
      } catch (e) {
        console.error("Failed to save RPC config:", e);
        this.saveStatus = "failed";
      } finally {
        this._inFlightSave = null;
      }

      setTimeout(() => {
        this.saveStatus = "idle";
      }, 2000);
      return ok;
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

    markSaved(snap = this._snapshot()) {
      this.savedSnapshot = this._normaliseSnapshot(snap);
    },

    clearForm() {
      this.title = "";
      this.url = "";
      this.image_url = "";
      this.rewatching = false;
      this.disable_tracking = false;
      this.episode_offset = 0;
      this.markSaved();

      this.loadedFiledir = null;
      this.externalChangeDir = null;

      const daemon = Alpine.store("daemon");
      daemon.activeFiledir = null;
      daemon.titlePlaceholder = "";
    },

    async handleExternalChange(filedir) {
      if (!filedir || filedir !== this.loadedFiledir || this._loadingDir === filedir) {
        return;
      }

      let loaded;
      try {
        loaded = await this._fetchRpcConfig(filedir);
      } catch (e) {
        console.error("Failed to check updated RPC config:", e);
        return;
      }

      if (!loaded || filedir !== this.loadedFiledir) return;

      const remote = this._normaliseSnapshot(loaded);

      // ignore SSE echoes of our own in-flight save.
      if (
        this._inFlightSave?.dir === filedir
        && this._snapshotsEqual(this._inFlightSave.snapshot, remote)
      ) {
        return;
      }

      // already matches the baseline (e.g. self-save completed or initial switch echo).
      if (this._snapshotsEqual(this.savedSnapshot ?? {}, remote)) {
        this.externalChangeDir = null;
        return;
      }

      // form already matches disk (e.g. identical manual edit)
      if (this._snapshotsEqual(this._snapshot(), remote)) {
        this.savedSnapshot = remote;
        this.externalChangeDir = null;
        return;
      }

      if (!this.isDirty) {
        this.pushHistory();
        this._applyLoaded(loaded);
        this.externalChangeDir = null;
        this._flashReloaded();
        return;
      }

      this.externalChangeDir = filedir;
    },

    async reloadExternalChange() {
      const dir = this.externalChangeDir || this.loadedFiledir;
      if (!dir) return;
      this.pushHistory();
      await this.loadRpcConfig(dir);
    },

    dismissExternalChange() {
      this.externalChangeDir = null;
    },
  });
}
