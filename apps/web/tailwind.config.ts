import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        studio: {
          950: "#08090d",
          900: "#0f1118",
          850: "#141722",
          800: "#1a1e2d",
          700: "#262b3f",
          600: "#363d59",
          500: "#4e577d",
          400: "#747ea3",
          300: "#a2aaca",
          200: "#cbd1e4",
          100: "#e9ebf5",
          accent: "#6366f1",
          accentHover: "#4f46e5",
          playhead: "#ef4444",
          trackVideo: "#2563eb",
          trackAudio: "#059669",
          trackCaption: "#d97706",
        },
      },
      fontFamily: {
        sans: ["Inter", "-apple-system", "BlinkMacSystemFont", "sans-serif"],
        mono: ["JetBrains Mono", "monospace"],
      },
    },
  },
  plugins: [],
};
export default config;

