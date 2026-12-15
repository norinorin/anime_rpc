import { formatProvider } from "../utils.js";

export function registerSearchStore(Alpine) {
  Alpine.store("search", {
    query: "",
    provider: "myanimelist", // 'myanimelist' | 'anilist'
    results: [],
    hoveredIndex: null,
    hasSearched: false,

    get emptyMessage() {
      if (Alpine.store("daemon").sseState !== "connected") {
        return "Daemon is offline";
      }
      const provider = formatProvider(this.provider);
      return this.hasSearched
        ? `No results found on ${provider}`
        : `Search ${provider} to auto-fill metadata`;
    },

    async executeSearch() {
      this.hoveredIndex = null;

      if (!this.query) return;

      try {
        const res = await fetch(
          `/search?q=${encodeURIComponent(this.query)}&provider=${this.provider}`,
        );
        if (res.ok) {
          this.results = await res.json();
          this.hoveredIndex = null;
          this.hasSearched = true;
        }
      } catch (e) {
        console.error("Search failed:", e);
      }
    },

    selectResult(result) {
      const config = Alpine.store("config");
      const ui = Alpine.store("ui");

      config.pushHistory();
      config.title = result.title;
      config.url = result.url;
      config.image_url = result.image_url;

      if (!ui.isDesktop) {
        ui.switchView("config");
      }
    },

    toggleProvider() {
      this.provider =
        this.provider === "myanimelist" ? "anilist" : "myanimelist";
      if (this.query) this.executeSearch();
    },
  });
}
