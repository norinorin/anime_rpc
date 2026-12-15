import Alpine from "../vendor/alpine.esm.js";
import { registerUtilsMagic } from "./utils.js";
import { registerUiStore } from "./stores/ui.js";
import { registerDaemonStore } from "./stores/daemon.js";
import { registerConfigStore } from "./stores/config.js";
import { registerSearchStore } from "./stores/search.js";
import { registerTrackerStore } from "./stores/tracker.js";
import { registerConfigPanel } from "./components/config-panel.js";
import { registerSearchPanel } from "./components/search-panel.js";
import { bindKeyboardShortcuts } from "./shortcuts.js";

registerUtilsMagic(Alpine);
registerUiStore(Alpine);
registerDaemonStore(Alpine);
registerConfigStore(Alpine);
registerSearchStore(Alpine);
registerTrackerStore(Alpine);
registerConfigPanel(Alpine);
registerSearchPanel(Alpine);

window.Alpine = Alpine;
Alpine.start();

Alpine.store("ui").init();
Alpine.store("daemon").connectSse();
bindKeyboardShortcuts(Alpine);
