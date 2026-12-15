import { cleanDirName } from "../utils.js";

export function registerUiStore(Alpine) {
  Alpine.store("ui", {
    view: "config", // 'config' | 'search'
    isDesktop: window.innerWidth >= 768,
    now: Date.now(),
    searchInputEl: null,
    titleInputEl: null,

    init() {
      setInterval(() => {
        this.now = Date.now();
      }, 30_000);

      window.addEventListener("resize", () => {
        this.isDesktop = window.innerWidth >= 768;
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
        search.query =
          currentTitle ||
          (daemon.activeFiledir ? cleanDirName(daemon.activeFiledir) : "");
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
