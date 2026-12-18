import { cleanDirName, readStoredNumber, writeStorage } from "../utils.js";

const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "::1", "[::1]"]);

const STORAGE_KEYS = {
  configPaneWidth: "anime_rpc:ui:config_pane_width",
  historyHeightDesktop: "anime_rpc:ui:history_height_desktop",
  historyHeightMobile: "anime_rpc:ui:history_height_mobile",
};

const DEFAULT_CONFIG_PANE_WIDTH = 380;
const MIN_CONFIG_PANE_WIDTH = 340;
const MAX_CONFIG_PANE_WIDTH = 520; // safeguard, tho it probably won't exceed unless the container expands
const MAX_CONFIG_PANE_RATIO = 0.42; // 42% left / 58% right max split
const MIN_SEARCH_PANE_WIDTH = 360;
const MIN_HISTORY_HEIGHT = 72;
const MAX_HISTORY_HEIGHT_DESKTOP = 520;
const MAX_HISTORY_HEIGHT_MOBILE = 480;

export function registerUiStore(Alpine) {
  Alpine.store("ui", {
    view: "config", // 'config' | 'search'
    isDesktop: window.innerWidth >= 768,
    now: Date.now(),
    ctrlHeld: false,
    shiftHeld: false,
    searchInputEl: null,
    titleInputEl: null,
    canSaveAs: LOOPBACK_HOSTS.has(window.location.hostname)
      || window.location.hostname.endsWith(".localhost"),

    configPaneWidth: readStoredNumber(
      STORAGE_KEYS.configPaneWidth,
      MIN_CONFIG_PANE_WIDTH,
      MAX_CONFIG_PANE_WIDTH,
      DEFAULT_CONFIG_PANE_WIDTH,
    ),
    historyHeightDesktop: readStoredNumber(
      STORAGE_KEYS.historyHeightDesktop,
      MIN_HISTORY_HEIGHT,
      MAX_HISTORY_HEIGHT_DESKTOP,
      null,
    ),
    historyHeightMobile: readStoredNumber(
      STORAGE_KEYS.historyHeightMobile,
      MIN_HISTORY_HEIGHT,
      MAX_HISTORY_HEIGHT_MOBILE,
      null,
    ),
    isResizing: null, // 'x' | 'y' | null

    init() {
      setInterval(() => {
        this.now = Date.now();
      }, 30_000);

      window.addEventListener("resize", () => {
        this.isDesktop = window.innerWidth >= 768;
      });

      const syncModifiers = (e) => {
        this.ctrlHeld = e.ctrlKey || e.metaKey;
        this.shiftHeld = e.shiftKey;
      };
      window.addEventListener("keydown", syncModifiers);
      window.addEventListener("keyup", syncModifiers);
      window.addEventListener("blur", () => {
        this.ctrlHeld = false;
        this.shiftHeld = false;
      });
      window.addEventListener("beforeunload", (e) => {
        if (Alpine.store("config").isDirty) {
          e.preventDefault();
        }
      });
    },

    switchView(targetView) {
      const daemon = Alpine.store("daemon");
      const search = Alpine.store("search");

      if (targetView === "search" && daemon.activeFiledir && !search.query) {
        search.query = cleanDirName(daemon.activeFiledir);
      }
      this.view = targetView;

      if (targetView === "search") {
        queueMicrotask(() => {
          this.searchInputEl?.focus();
        });
      }
    },

    focusSearch() {
      const daemon = Alpine.store("daemon");
      const config = Alpine.store("config");
      const search = Alpine.store("search");

      if (!search.query) {
        const currentTitle = this.titleInputEl?.value || config.title;
        search.query = currentTitle
          || (daemon.activeFiledir ? cleanDirName(daemon.activeFiledir) : "");
      }

      if (!this.isDesktop && this.view !== "search") {
        this.switchView("search");
      }

      queueMicrotask(() => {
        this.searchInputEl?.focus();
        this.searchInputEl?.select();
      });
    },

    get layoutStyle() {
      const vars = [
        `--config-pane-w: ${this.configPaneWidth}px`,
        `--config-pane-min-w: ${MIN_CONFIG_PANE_WIDTH}px`,
        `--config-pane-max-w: ${MAX_CONFIG_PANE_WIDTH}px`,
        `--config-pane-max-ratio: ${MAX_CONFIG_PANE_RATIO}`,
        `--search-pane-min-w: ${MIN_SEARCH_PANE_WIDTH}px`,
      ];
      if (this.historyHeightDesktop !== null) {
        vars.push(
          `--history-h-desktop: ${this.historyHeightDesktop}px`,
          "--history-max-h-desktop: 55vh",
        );
      }
      if (this.historyHeightMobile !== null) {
        vars.push(
          `--history-h-mobile: ${this.historyHeightMobile}px`,
          "--history-max-h-mobile: 45dvh",
        );
      }
      return vars.join("; ");
    },

    _startResize(event, { axis, getStart, onMove, onEnd }) {
      if (event.button !== 0 && event.pointerType === "mouse") return;
      event.preventDefault();

      const handle = event.currentTarget;
      const pointerId = event.pointerId;
      const startCoord = axis === "x" ? event.clientX : event.clientY;
      const startSize = getStart();
      let moved = false;

      this.isResizing = axis;
      handle.setPointerCapture?.(pointerId);

      const move = (e) => {
        if (e.pointerId !== pointerId) return;
        moved = true;
        const coord = axis === "x" ? e.clientX : e.clientY;
        onMove(startSize, coord - startCoord);
      };

      const stop = (e) => {
        if (e.pointerId !== pointerId) return;
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", stop);
        handle.removeEventListener("pointercancel", stop);
        handle.releasePointerCapture?.(pointerId);
        this.isResizing = null;
        if (moved) onEnd?.();
      };

      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", stop);
      handle.addEventListener("pointercancel", stop);
    },

    resizeConfigPane(event) {
      const container = event.currentTarget.parentElement;
      const paneEl = event.currentTarget.previousElementSibling;
      if (!container || !paneEl) return;

      const containerWidth = container.getBoundingClientRect().width;
      const max = Math.max(
        MIN_CONFIG_PANE_WIDTH,
        Math.min(
          MAX_CONFIG_PANE_WIDTH,
          Math.floor(containerWidth * MAX_CONFIG_PANE_RATIO),
          containerWidth - MIN_SEARCH_PANE_WIDTH,
        ),
      );

      this._startResize(event, {
        axis: "x",
        getStart: () => paneEl.getBoundingClientRect().width,
        onMove: (startSize, delta) => {
          this.configPaneWidth = Math.round(
            Math.min(max, Math.max(MIN_CONFIG_PANE_WIDTH, startSize + delta)),
          );
        },
        onEnd: () => {
          writeStorage(STORAGE_KEYS.configPaneWidth, this.configPaneWidth);
        },
      });
    },

    resetConfigPane() {
      this.configPaneWidth = DEFAULT_CONFIG_PANE_WIDTH;
      writeStorage(STORAGE_KEYS.configPaneWidth, null);
    },

    resizeHistory(event) {
      const card = event.currentTarget.closest("[data-history-card]");
      const list = card?.querySelector("[data-history-list]");
      const panel = card?.parentElement;
      if (!list || !panel) return;

      const desktop = this.isDesktop;
      const prop = desktop ? "historyHeightDesktop" : "historyHeightMobile";
      const storageKey = desktop
        ? STORAGE_KEYS.historyHeightDesktop
        : STORAGE_KEYS.historyHeightMobile;
      const panelHeight = panel.getBoundingClientRect().height;
      const max = desktop
        ? Math.max(
          MIN_HISTORY_HEIGHT,
          Math.min(
            MAX_HISTORY_HEIGHT_DESKTOP,
            Math.round(window.innerHeight * 0.55),
            panelHeight - 280,
          ),
        )
        : Math.max(
          MIN_HISTORY_HEIGHT,
          Math.min(
            MAX_HISTORY_HEIGHT_MOBILE,
            Math.round(window.innerHeight * 0.45),
            panelHeight - 300,
          ),
        );

      this._startResize(event, {
        axis: "y",
        getStart: () => list.getBoundingClientRect().height,
        onMove: (startSize, delta) => {
          this[prop] = Math.round(
            Math.min(max, Math.max(MIN_HISTORY_HEIGHT, startSize - delta)),
          );
        },
        onEnd: () => {
          writeStorage(storageKey, this[prop]);
        },
      });
    },

    resetHistoryHeight() {
      if (this.isDesktop) {
        this.historyHeightDesktop = null;
        writeStorage(STORAGE_KEYS.historyHeightDesktop, null);
      } else {
        this.historyHeightMobile = null;
        writeStorage(STORAGE_KEYS.historyHeightMobile, null);
      }
    },
  });
}
