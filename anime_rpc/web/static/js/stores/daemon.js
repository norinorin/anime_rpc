import { cleanDirName } from "../utils.js";

export function registerDaemonStore(Alpine) {
  Alpine.store("daemon", {
    sseState: "connecting", // 'connecting' | 'connected' | 'disconnected'
    reconnectSeconds: 1,
    reconnectAttempt: 1,
    sseEventSource: null,
    reconnectTimer: null,

    pollers: {},
    activePollerId: null,
    activeFiledir: null,
    titlePlaceholder: "",

    pendingLoad: null,
    _dismissedLoadKey: null,

    _loadKey(id, filedir) {
      return `${id}:${filedir || ""}`;
    },

    get sortedPollers() {
      return Object.entries(this.pollers).sort(
        (a, b) => (b[1].active ? 1 : 0) - (a[1].active ? 1 : 0),
      );
    },

    get activePoller() {
      return this.activePollerId ? this.pollers[this.activePollerId] : null;
    },

    connectSse() {
      if (this.reconnectTimer) {
        clearInterval(this.reconnectTimer);
        this.reconnectTimer = null;
      }
      if (this.sseEventSource) {
        this.sseEventSource.close();
      }
      this.sseState = "connecting";

      this.sseEventSource = new EventSource("/pollers/events");

      this.sseEventSource.onopen = () => {
        this.sseState = "connected";
        this.reconnectAttempt = 1;
        Alpine.store("tracker").initTracker();
      };

      this.sseEventSource.onmessage = (e) => {
        try {
          const prevPoller = this.activePollerId
            ? this.pollers[this.activePollerId]
            : null;
          const prevFiledir = prevPoller?.filedir ?? null;
          const payload = JSON.parse(e.data);
          this.pollers = payload;

          if (
            this.activePollerId
            && !this.pollers[this.activePollerId]?.active
          ) {
            this.activePollerId = null;

            if (!Alpine.store("config").isDirty) {
              Alpine.store("config").clearForm();
            }
          }

          if (!this.activePollerId) {
            const activeEntry = Object.entries(this.pollers).find(
              ([_, p]) => p.active,
            );
            if (activeEntry) {
              this.selectPoller(activeEntry[0], { auto: true });
            }
          } else if (
            prevFiledir !== this.pollers[this.activePollerId]?.filedir
          ) {
            this.selectPoller(this.activePollerId, { auto: true });
          }

          const nextPoller = this.activePollerId
            ? this.pollers[this.activePollerId]
            : null;
          if (
            prevPoller
            && nextPoller
            && prevPoller.config_version !== undefined
            && prevPoller.filedir === nextPoller.filedir
            && nextPoller.filedir === Alpine.store("config").loadedFiledir
            && prevPoller.config_version !== nextPoller.config_version
          ) {
            Alpine.store("config").handleExternalChange(nextPoller.filedir);
          }
        } catch (err) {
          console.error("Failed to parse SSE payload:", err);
        }
      };

      this.sseEventSource.onerror = () => {
        this.sseState = "disconnected";
        this.activePollerId = null;
        this.pollers = {};
        this.sseEventSource.close();
        this.scheduleReconnect();
      };
    },

    scheduleReconnect() {
      if (this.reconnectTimer) {
        clearInterval(this.reconnectTimer);
      }
      const backoff = Math.min(Math.pow(2, this.reconnectAttempt), 60);
      this.reconnectSeconds = backoff;
      this.reconnectAttempt++;

      this.reconnectTimer = setInterval(() => {
        this.reconnectSeconds--;
        if (this.reconnectSeconds <= 0) {
          clearInterval(this.reconnectTimer);
          this.reconnectTimer = null;
          this.connectSse();
        }
      }, 1000);
    },

    _applyPollerLoad(id, p) {
      const config = Alpine.store("config");
      const search = Alpine.store("search");

      this.activePollerId = id;
      this.pendingLoad = null;
      this._dismissedLoadKey = null;

      if (this.activeFiledir !== p.filedir) {
        if (config.isDirty || !config._isSnapshotEmpty(config._snapshot())) {
          config.pushHistory();
        }
        config.clearForm();
        this.activeFiledir = p.filedir;
        this.titlePlaceholder = p.filedir ? cleanDirName(p.filedir) : "";
        search.query = this.titlePlaceholder;
      }

      if (p.active && p.filedir) {
        config.loadRpcConfig(p.filedir);
      }
    },

    attachPendingLoad() {
      if (!this.pendingLoad?.filedir) return;
      const { pollerId, filedir } = this.pendingLoad;
      const p = this.pollers[pollerId];
      if (!p) {
        this.pendingLoad = null;
        return;
      }

      const config = Alpine.store("config");
      this.activePollerId = pollerId;
      this.activeFiledir = filedir;
      this.titlePlaceholder = cleanDirName(filedir);
      config.loadedFiledir = filedir;
      config.handleExternalChange(filedir);
      this.pendingLoad = null;
      this._dismissedLoadKey = null;
    },

    selectPoller(id, { force = false, auto = false } = {}) {
      const p = this.pollers[id];
      if (!p) return;

      const config = Alpine.store("config");
      const currentDir = config.loadedFiledir || this.activeFiledir || null;
      const isSameDir = (p.filedir || null) === currentDir;
      const key = this._loadKey(id, p.filedir);

      if (auto && !force && !isSameDir && key === this._dismissedLoadKey) {
        return;
      }

      if (config.isDirty && !force) {
        if (isSameDir) {
          this.activePollerId = id;
          this.pendingLoad = null;
          this._dismissedLoadKey = null;
        } else {
          this.pendingLoad = { pollerId: id, filedir: p.filedir || null };
          if (!auto) this._dismissedLoadKey = null;
        }
        return;
      }

      // keep an open banner intact after a manual save or undo returns the form
      // to clean, rather than swapping folders out from under the user on the next SSE tick.
      if (
        auto
        && !force
        && this.pendingLoad
        && this._loadKey(this.pendingLoad.pollerId, this.pendingLoad.filedir) === key
      ) {
        return;
      }

      this._applyPollerLoad(id, p);
    },

    dismissPendingLoad() {
      if (this.pendingLoad) {
        this._dismissedLoadKey = this._loadKey(
          this.pendingLoad.pollerId,
          this.pendingLoad.filedir,
        );
      }
      this.pendingLoad = null;
    },

    applyPendingLoad() {
      if (!this.pendingLoad) return;
      const { pollerId, filedir } = this.pendingLoad;
      const p = this.pollers[pollerId];
      if (!p) {
        this.pendingLoad = null;
        return;
      }
      this._applyPollerLoad(pollerId, { ...p, filedir });
    },

    async saveAndLoadPending() {
      if (!this.pendingLoad) return;
      if (await Alpine.store("config").saveConfig()) {
        this.applyPendingLoad();
      }
    },

    resolvePendingSave(filedir) {
      if (!this.pendingLoad || this.pendingLoad.filedir !== filedir) return;
      const { pollerId } = this.pendingLoad;
      this.pendingLoad = null;
      this._dismissedLoadKey = null;
      if (this.pollers[pollerId]?.filedir === filedir) {
        this.activePollerId = pollerId;
        this.activeFiledir = filedir;
        this.titlePlaceholder = filedir ? cleanDirName(filedir) : "";
      }
    },
  });
}
