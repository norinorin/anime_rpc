export function registerConfigPanel(Alpine) {
  Alpine.data("configPanel", () => ({
    pollerDropdownOpen: true,
    imageError: false,
    shiftHeld: false,

    init() {
      Alpine.store("ui").titleInputEl = this.$refs.titleInput;

      this.$watch("$store.config.image_url", () => {
        this.imageError = false;
      });

      const onKey = (e) => { this.shiftHeld = e.shiftKey; };
      window.addEventListener("keydown", onKey);
      window.addEventListener("keyup", onKey);
      window.addEventListener("blur", () => { this.shiftHeld = false; });
    },

    selectPoller(id) {
      this.pollerDropdownOpen = false;
      Alpine.store("daemon").selectPoller(id);
    },
  }));
}
