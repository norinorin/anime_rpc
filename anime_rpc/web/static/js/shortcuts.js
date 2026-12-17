import { openUrl } from "./utils.js";

export function bindKeyboardShortcuts(Alpine) {
  window.addEventListener("keydown", (e) => {
    const ui = Alpine.store("ui");
    const config = Alpine.store("config");
    const search = Alpine.store("search");
    const nowPlaying = Alpine.store("nowPlaying");

    const key = e.key.toLowerCase();
    const isCmdOrCtrl = e.metaKey || e.ctrlKey;
    const isInputFocused = document.activeElement === ui.searchInputEl;
    const isEditingInput = document.activeElement?.tagName === "INPUT";

    if (
      (isCmdOrCtrl && (key === "k" || key === "l"))
      || (e.key === "/" && !isEditingInput)
    ) {
      e.preventDefault();
      ui.focusSearch();
      return;
    }

    if (isCmdOrCtrl && key === "o") {
      e.preventDefault();
      const curr = search.hoveredIndex;
      if (curr !== null && search.results[curr]?.url) {
        openUrl(search.results[curr].url);
      } else if (config.url) {
        openUrl(config.url);
      }
      return;
    }

    if (e.altKey && key === "r") {
      e.preventDefault();
      if (!config.isRewatchingManaged) {
        config.rewatching = !config.rewatching;
      }
      return;
    }

    if (e.altKey && key === "t") {
      e.preventDefault();
      config.disable_tracking = !config.disable_tracking;
      return;
    }

    if (e.altKey && key === "p") {
      e.preventDefault();
      search.toggleProvider();
      return;
    }

    if (e.key === "Escape") {
      if (nowPlaying.switcherOpen) {
        e.preventDefault();
        nowPlaying.switcherOpen = false;
        return;
      }
      if (search.hoveredIndex !== null) {
        e.preventDefault();
        search.hoveredIndex = null;
        return;
      }
      if (isInputFocused) {
        ui.searchInputEl?.blur();
        return;
      }
      if (!ui.isDesktop && ui.view === "search") {
        ui.switchView("config");
        return;
      }
      return;
    }

    if (isCmdOrCtrl && key === "s") {
      e.preventDefault();
      const hasActiveDir = Boolean(Alpine.store("daemon").activePoller?.filedir);
      e.shiftKey || !hasActiveDir ? config.saveConfigAs() : config.saveConfig();
      return;
    }

    if (e.altKey && !isCmdOrCtrl) {
      if (e.code === "Minus" || e.key === "-" || e.key === "_") {
        e.preventDefault();
        config.stepEpisodeOffset(-1);
        return;
      }
      if (e.code === "Equal" || e.key === "=" || e.key === "+") {
        e.preventDefault();
        config.stepEpisodeOffset(1);
        return;
      }
    }

    const count = search.results.length;
    if (count > 0) {
      const cols = ui.isDesktop ? 2 : 1;
      const curr = search.hoveredIndex;

      if (e.key === "Enter" && curr !== null && !isInputFocused) {
        e.preventDefault();
        if (isCmdOrCtrl && search.results[curr]?.url) {
          openUrl(search.results[curr].url);
        } else {
          search.selectResult(search.results[curr]);
        }
        return;
      }

      if (e.key === "ArrowUp") {
        e.preventDefault();
        if (curr === null || curr < cols) {
          search.hoveredIndex = null;
          ui.focusSearch();
        } else {
          search.hoveredIndex = curr - cols;
        }
        return;
      }

      if (["ArrowDown", "ArrowRight", "ArrowLeft"].includes(e.key)) {
        if (isInputFocused) ui.searchInputEl?.blur();

        if (e.key === "ArrowDown") {
          e.preventDefault();
          if (curr === null) {
            search.hoveredIndex = 0;
          } else if (curr + cols < count) {
            search.hoveredIndex = curr + cols;
          }
          return;
        }
        if (e.key === "ArrowRight" && ui.isDesktop) {
          e.preventDefault();
          search.hoveredIndex = curr === null ? 0 : Math.min(curr + 1, count - 1);
          return;
        }
        if (e.key === "ArrowLeft" && ui.isDesktop) {
          e.preventDefault();
          search.hoveredIndex = curr === null ? 0 : Math.max(curr - 1, 0);
          return;
        }
      }
    }

    if (isCmdOrCtrl && !isEditingInput) {
      if (key === "z") {
        e.preventDefault();
        e.shiftKey ? config.redo() : config.undo();
      } else if (key === "y") {
        e.preventDefault();
        config.redo();
      }
    }
  });
}
