import { openUrl } from "../utils.js";

export function registerUrlField(Alpine) {
  Alpine.data("urlField", (key) => ({
    get value() {
      return Alpine.store("config")[key];
    },

    set value(val) {
      Alpine.store("config")[key] = val;
    },

    get isLinkActive() {
      return Boolean(Alpine.store("ui").ctrlHeld && this.value);
    },

    open() {
      if (this.value) openUrl(this.value);
    },

    handleInputClick(e) {
      if ((e.ctrlKey || e.metaKey) && this.value) {
        e.preventDefault();
        this.open();
      }
    },

    handleMiddleClick() {
      if (this.value) this.open();
    },
  }));
}
