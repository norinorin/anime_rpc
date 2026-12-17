import Alpine from "../vendor/alpine.esm.js";
import { registerConfigPanel } from "./components/config-panel.js";
import { registerSearchPanel } from "./components/search-panel.js";
import { registerUrlField } from "./components/url-field.js";
import { bindKeyboardShortcuts } from "./shortcuts.js";
import { registerConfigStore } from "./stores/config.js";
import { registerDaemonStore } from "./stores/daemon.js";
import { registerNowPlayingStore } from "./stores/now-playing.js";
import { registerSearchStore } from "./stores/search.js";
import { registerTrackerStore } from "./stores/tracker.js";
import { registerUiStore } from "./stores/ui.js";
import { registerUtilsMagic } from "./utils.js";

registerUtilsMagic(Alpine);
registerUiStore(Alpine);
registerDaemonStore(Alpine);
registerConfigStore(Alpine);
registerSearchStore(Alpine);
registerTrackerStore(Alpine);
registerConfigPanel(Alpine);
registerSearchPanel(Alpine);
registerUrlField(Alpine);
registerNowPlayingStore(Alpine);

window.Alpine = Alpine;
Alpine.start();

Alpine.store("ui").init();
Alpine.store("daemon").connectSse();
Alpine.store("nowPlaying").connect();
bindKeyboardShortcuts(Alpine);
