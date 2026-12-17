"use client";

import { createContext, useContext, useEffect, useSyncExternalStore, type ReactNode } from "react";

export type Theme = "light" | "dark" | "system";

const storageKey = "multi-algo-rag-theme";
const ThemeContext = createContext<Theme | null>(null);
let memoryTheme: Theme | undefined;

function readTheme(): Theme {
  if (memoryTheme) return memoryTheme;
  try {
    const value = localStorage.getItem(storageKey);
    if (value === "light" || value === "dark") return value;
  } catch {
    // Storage may be unavailable in a private browsing session.
  }
  return "system";
}

function subscribe(notify: () => void) {
  window.addEventListener("storage", notify);
  window.addEventListener("themechange", notify);
  return () => {
    window.removeEventListener("storage", notify);
    window.removeEventListener("themechange", notify);
  };
}

function setTheme(theme: Theme) {
  try {
    localStorage.setItem(storageKey, theme);
    memoryTheme = undefined;
  } catch {
    memoryTheme = theme;
  }
  window.dispatchEvent(new Event("themechange"));
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const theme = useSyncExternalStore(subscribe, readTheme, () => null);

  useEffect(() => {
    if (!theme) return;
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    function applyTheme() {
      const dark = theme === "dark" || (theme === "system" && system.matches);
      document.documentElement.classList.toggle("dark", dark);
    }
    applyTheme();
    if (theme !== "system") return;
    system.addEventListener("change", applyTheme);
    return () => system.removeEventListener("change", applyTheme);
  }, [theme]);

  return <ThemeContext.Provider value={theme ?? "system"}>{children}</ThemeContext.Provider>;
}

export function useTheme() {
  const theme = useContext(ThemeContext);
  if (!theme) throw new Error("useTheme requires ThemeProvider");
  return { theme, setTheme };
}
