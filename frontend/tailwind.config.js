/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // Dark-first VS Code-like palette (matches the backend brand blue).
        surface: {
          0: "#0d1117",
          1: "#161b22",
          2: "#1c2128",
          3: "#22272e",
        },
        brand: "#2f81f7",
        ok: "#3fb950",
        warn: "#d29922",
        err: "#f85149",
      },
      fontFamily: {
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};
