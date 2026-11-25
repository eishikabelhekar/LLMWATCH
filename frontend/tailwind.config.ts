import type { Config } from "tailwindcss";

const v = (name: string) => `hsl(var(--${name}) / <alpha-value>)`;

export default {
  darkMode: "class",
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        background: v("background"), foreground: v("foreground"),
        card: { DEFAULT: v("card"), foreground: v("card-foreground") },
        muted: { DEFAULT: v("muted"), foreground: v("muted-foreground") },
        border: v("border"), input: v("input"), ring: v("ring"),
        primary: { DEFAULT: v("primary"), foreground: v("primary-foreground") },
        accent: { DEFAULT: v("accent"), foreground: v("accent-foreground") },
        success: v("success"), warning: v("warning"), danger: v("danger"),
      },
      borderRadius: { lg: "0.6rem", md: "0.45rem", sm: "0.3rem" },
      fontFamily: { sans: ["Inter", "ui-sans-serif", "system-ui", "sans-serif"], mono: ["JetBrains Mono", "ui-monospace", "monospace"] },
      keyframes: { shimmer: { "100%": { transform: "translateX(100%)" } }, in: { from: { opacity: "0", transform: "translateY(4px)" }, to: { opacity: "1", transform: "none" } } },
      animation: { in: "in 180ms ease-out" },
    },
  },
  plugins: [],
} satisfies Config;
