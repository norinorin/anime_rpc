export function registerConfigPanel(Alpine) {
  Alpine.data("configPanel", () => ({
    pollerDropdownOpen: true,
    imageError: false,

    init() {
      Alpine.store("ui").titleInputEl = this.$refs.titleInput;

      this.$watch("$store.config.image_url", () => {
        this.imageError = false;
      });
    },

    selectPoller(id) {
      this.pollerDropdownOpen = false;
      Alpine.store("daemon").selectPoller(id);
    },
  }));
}
