import { cleanDirName } from "../utils.js";

const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "::1", "[::1]"]);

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
  });
}
