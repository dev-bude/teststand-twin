// Theme tokens live in CSS (see app.css); canvas code reads them here.

export function css(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

const listeners = new Set();
export function onThemeChange(fn) {
  listeners.add(fn);
}

export function setTheme(name) {
  document.documentElement.dataset.theme = name;
  try { localStorage.setItem("theme", name); } catch { /* private mode */ }
  for (const fn of listeners) fn(name);
}

export function initialTheme() {
  try { return localStorage.getItem("theme") || "isa"; } catch { return "isa"; }
}
