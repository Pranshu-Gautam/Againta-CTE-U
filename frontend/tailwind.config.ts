import type { Config } from "tailwindcss";

/**
 * A calm clinical palette. Warm neutrals, one restrained accent, no gradients.
 *
 * The brief is a patient reading about their own illness: the interface should
 * feel like a well-set document, not a dashboard.
 */
const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: {
          DEFAULT: "#1c1917",
          soft: "#57534e",
          // Measured, not chosen by eye. The lighter grey this started as
          // (#a8a29e) came out at 2.5:1 against the page — below WCAG AA, on
          // exactly the small text that carries NCT IDs and field labels.
          // This is 5.3:1 on `paper` and 4.9:1 on `paper-sunken`, and still
          // reads as a step back from `ink-soft`.
          faint: "#706963",
        },
        paper: {
          DEFAULT: "#fdfcfb",
          raised: "#ffffff",
          sunken: "#f6f4f1",
        },
        edge: "#e7e2dc",
        accent: {
          DEFAULT: "#0f6b62",
          soft: "#e6f1ef",
          ring: "#14857a",
        },
        caution: {
          DEFAULT: "#8a5a1a",
          soft: "#fbf3e6",
        },
        alert: {
          DEFAULT: "#9b2c2c",
          soft: "#fbeceb",
        },
      },
      fontFamily: {
        sans: ["ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"],
        serif: ["ui-serif", "Georgia", "Cambria", "serif"],
      },
      maxWidth: {
        reading: "44rem",
      },
    },
  },
  plugins: [],
};

export default config;
