import type { Config } from "tailwindcss";

/** Colours resolve to CSS variables so light/dark themes swap in one place (app/globals.css). */
const v = (name: string) => `rgb(var(--${name}) / <alpha-value>)`;

const config: Config = {
  darkMode: "class",
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: v("bg"),
        surface: v("surface"),
        raised: v("raised"),
        line: v("line"),
        ink: v("ink"),
        muted: v("muted"),
        accent: v("accent"),
        "accent-ink": v("accent-ink"),
        live: v("live"),
        good: v("good"),
        warn: v("warn"),
      },
      fontFamily: {
        sans: ["var(--font-sans)", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", "ui-monospace", "monospace"],
      },
      keyframes: {
        pulseDot: { "0%,100%": { opacity: "1" }, "50%": { opacity: ".35" } },
        flash: { "0%": { backgroundColor: "rgb(var(--accent) / .25)" }, "100%": { backgroundColor: "transparent" } },
      },
      animation: { pulseDot: "pulseDot 1.4s ease-in-out infinite", flash: "flash 1.6s ease-out" },
    },
  },
  plugins: [],
};
export default config;
