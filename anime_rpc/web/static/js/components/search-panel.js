export function registerSearchPanel(Alpine) {
  Alpine.data("searchPanel", () => ({
    init() {
      Alpine.store("ui").searchInputEl = this.$refs.searchInput;

      this.$watch("$store.search.hoveredIndex", (idx) => {
        if (idx !== null) {
          this.$nextTick(() => {
            document
              .getElementById(`result-${idx}`)
              ?.scrollIntoView({ block: "nearest" });
          });
        }
      });
    },
  }));
}
