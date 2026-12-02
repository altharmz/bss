// Apply the saved theme before first paint (same key as src/app/theme.ts). A file, not an
// inline script: the site's CSP (security-headers.json) allows scripts from 'self' only.
try {
  const theme = localStorage.getItem('bss.theme');
  if (theme === 'light' || theme === 'dark') {
    document.documentElement.setAttribute('data-theme', theme);
  }
} catch {
  // blocked storage: the prefers-color-scheme default applies
}
