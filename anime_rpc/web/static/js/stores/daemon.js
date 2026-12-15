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
          const prevFiledir = this.activePollerId
            ? this.pollers[this.activePollerId]?.filedir
            : null;
          const payload = JSON.parse(e.data);
          this.pollers = payload;

          if (
            this.activePollerId &&
            !this.pollers[this.activePollerId]?.active
          ) {
            this.activePollerId = null;
            Alpine.store("config").clearForm();
          }

          if (!this.activePollerId) {
            const activeEntry = Object.entries(this.pollers).find(
              ([_, p]) => p.active,
            );
            if (activeEntry) {
              this.selectPoller(activeEntry[0]);
            }
          } else if (
            prevFiledir !== this.pollers[this.activePollerId]?.filedir
          ) {
            this.selectPoller(this.activePollerId);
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

    selectPoller(id) {
      this.activePollerId = id;
      const p = this.pollers[id];
      if (!p) return;

      const config = Alpine.store("config");
      const search = Alpine.store("search");

      if (this.activeFiledir !== p.filedir) {
        config.clearForm();
        this.activeFiledir = p.filedir;
        this.titlePlaceholder = p.filedir ? cleanDirName(p.filedir) : "";
        search.query = this.titlePlaceholder;
      }

      if (p.active && p.filedir) {
        config.loadRpcConfig(p.filedir);
      }
    },
  });
}
