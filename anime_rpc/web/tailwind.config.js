const withOpacity = (varName) =>
  `color-mix(in srgb, var(${varName}) calc(<alpha-value> * 100%), transparent)`;

export const content = [
    "./static/index.html",
    "./static/components/**/*.html",
    "./static/js/**/*.js",
];

export const theme = {
    extend: {
        colors: {
            surface: {
                base: "var(--bg-base)",
                card: "var(--bg-card)",
                elevated: "var(--bg-elevated)",
                item: "var(--bg-item)",
            },
            line: {
                DEFAULT: withOpacity("--border-default"),
                muted: "var(--border-muted)",
                tooltip: "var(--border-tooltip)",
            },
            brand: {
                blue: {
                    DEFAULT: withOpacity("--color-blue"),
                    hover: "var(--color-blue-hover)",
                    active: "var(--color-blue-active)",
                },
                anilist: "var(--color-anilist)",
                mal: "var(--color-mal)",
            },
            status: {
                success: "var(--color-success)",
                danger: "var(--color-danger)",
                warning: "var(--color-warning-bg)",
            },
            content: {
                muted: "var(--text-muted)",
                subtle: "var(--text-subtle)",
            },
        },
    },
};
