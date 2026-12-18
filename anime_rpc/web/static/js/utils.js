export const PROVIDERS = {
  myanimelist: { full: "MyAnimeList", short: "MAL" },
  anilist: { full: "AniList", short: "AniList" },
};

export function formatProvider(provider, { short = false } = {}) {
  const entry = PROVIDERS[provider?.toLowerCase()];
  if (!entry) return provider || "";
  return short ? entry.short : entry.full;
}

export function providerBadgeClass(provider) {
  switch (provider?.toLowerCase()) {
    case "anilist":
      return "bg-brand-anilist";
    case "myanimelist":
      return "bg-brand-mal";
    default:
      return "bg-surface-elevated text-content-muted";
  }
}

export function formatTimeAgo(timestamp, now = Date.now()) {
  const diffSec = Math.max(0, Math.floor((now - timestamp) / 1000));
  if (diffSec < 60) return "just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return `${Math.floor(diffHr / 24)}d ago`;
}

export function formatTrackerStatus(status) {
  const labels = {
    CURRENT: "Watching",
    COMPLETED: "Completed",
    REPEATING: "Rewatching",
    PAUSED: "Paused",
    DROPPED: "Dropped",
    PLANNING: "Planning",
  };
  return labels[status] || status;
}

export function trackerStatusBadgeClass(status) {
  switch (status) {
    case "COMPLETED":
      return "text-status-success bg-status-success/10 border-status-success/30";
    case "REPEATING":
      return "text-brand-blue bg-brand-blue/10 border-brand-blue/30";
    default:
      return "text-content-muted bg-surface-elevated border-line";
  }
}

export function getScoreColor(score) {
  if (!score) return "var(--color-content-subtle)";
  const percentage = Math.min(Math.max((score / 1000) * 100, 0), 100);
  return `color-mix(in srgb, var(--color-status-success) ${percentage}%, var(--color-status-danger))`;
}

export function formatStatus(status) {
  if (!status) return "";
  const s = status.toLowerCase();
  if (s === "tba") return "TBA";
  if (s === "releasing") return "Airing";
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function getRewatchCount(entry) {
  const prevRepeat = entry.prev_repeat ?? 0;
  const newRepeat = entry.new_repeat ?? 0;

  if (newRepeat > prevRepeat) return newRepeat;
  if (entry.new_status === "REPEATING") return newRepeat + 1;
  return null;
}

export function formatRewatch(entry) {
  const count = getRewatchCount(entry);
  return count ? `Rewatch #${count}` : null;
}

export function formatMobileTrackerStatus(entry) {
  if (entry.new_status === "REPEATING") {
    return `Rewatching #${getRewatchCount(entry)}`;
  }
  return formatTrackerStatus(entry.new_status);
}

export function getStatusColor(status, isHovered) {
  if (isHovered) return "text-white";

  switch (status?.toLowerCase()) {
    case "tba":
      return "text-status-danger";
    case "releasing":
      return "text-brand-blue";
    default:
      return "text-status-success";
  }
}

export function applyEpisodeOffset(rawEpisode, offset) {
  if (!rawEpisode || !offset || rawEpisode === "Movie") return rawEpisode;
  const num = Number(rawEpisode);
  if (Number.isNaN(num)) return rawEpisode;
  return String(num + offset);
}

export function cleanDirName(path) {
  if (!path) return "";
  const base = path.split(/[/\\]/).pop() || "";
  return base
    .replace(/\[.*?\]|\(.*?\)/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function openUrl(url) {
  if (url) window.open(url, "_blank");
}

export function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function marqueeHtml(text, options = {}) {
  const {
    auto = false,
    threshold = 22,
    classNames = "",
    fallback = "Waiting",
  } = options;

  const rawText = text || fallback;
  const safeText = escapeHtml(rawText);

  if (!text || rawText.length <= threshold) {
    return `<span class="${classNames} block truncate">${safeText}</span>`;
  }

  const autoClass = auto ? "marquee-auto" : "";
  return `
    <div class="flex marquee-track ${autoClass}">
      <span class="${classNames} pr-6 marquee-item block">${safeText}</span>
      <span class="${classNames} pr-6 marquee-duplicate">${safeText}</span>
    </div>
  `;
}

export const isMac = (() => {
  if (typeof navigator === "undefined") return false;
  if (navigator.userAgentData?.platform) {
    return navigator.userAgentData.platform.toLowerCase().includes("mac");
  }
  return /Mac|iPhone|iPad|iPod/i.test(
    navigator.userAgent || navigator.platform || "",
  );
})();

export function kbdText(shortcut) {
  if (!isMac) return shortcut;
  return shortcut
    .replace(/Ctrl|Cmd/gi, "⌘")
    .replace(/Shift/gi, "⇧")
    .replace(/Alt/gi, "⌥")
    .replace(/\+/g, "");
}

export function formatDuration(ms) {
  const totalSec = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
  const hrs = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return hrs > 0 ? `${hrs}:${pad(mins)}:${pad(secs)}` : `${mins}:${pad(secs)}`;
}

export function readStorage(key, fallback = null) {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? fallback : raw;
  } catch {
    return fallback;
  }
}

export function writeStorage(key, value) {
  try {
    if (value === null || value === undefined) {
      localStorage.removeItem(key);
    } else {
      localStorage.setItem(key, String(value));
    }
  } catch {
    // ignore quota or private-mode errors
  }
}

export function readStoredNumber(key, min, max, fallback = null) {
  const raw = readStorage(key);
  if (raw === null) return fallback;
  const n = Number(raw);
  return Number.isFinite(n)
    ? Math.min(max, Math.max(min, Math.round(n)))
    : fallback;
}

export const utils = {
  PROVIDERS,
  formatProvider,
  providerBadgeClass,
  formatTimeAgo,
  formatTrackerStatus,
  trackerStatusBadgeClass,
  getScoreColor,
  formatStatus,
  getRewatchCount,
  formatRewatch,
  formatMobileTrackerStatus,
  getStatusColor,
  applyEpisodeOffset,
  cleanDirName,
  openUrl,
  escapeHtml,
  marqueeHtml,
  isMac,
  kbdText,
  formatDuration,
  readStorage,
  writeStorage,
  readStoredNumber,
};

export function registerUtilsMagic(Alpine) {
  Alpine.magic("utils", () => utils);
}
