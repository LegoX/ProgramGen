// Run before the stylesheet so a saved dark preference applies before first paint.
(() => {
  const key = 'programgen-theme';
  const valid = value => ['light', 'dark', 'system'].includes(value);
  let preference = 'light';
  try {
    const saved = localStorage.getItem(key);
    if (valid(saved)) preference = saved;
  } catch { /* Storage can be disabled; the in-page controls still work. */ }
  const system = matchMedia('(prefers-color-scheme: dark)');
  const apply = () => {
    const theme = preference === 'system' ? (system.matches ? 'dark' : 'light') : preference;
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.themePreference = preference;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', theme === 'dark' ? '#121212' : '#ffffff');
    document.querySelectorAll('[data-theme-option]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.themeOption === preference));
    });
  };
  apply();
  system.addEventListener('change', () => { if (preference === 'system') apply(); });
  addEventListener('storage', event => {
    if (event.key !== key && event.key !== null) return;
    preference = valid(event.newValue) ? event.newValue : 'light';
    apply();
  });
  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('[data-theme-option]').forEach(button => {
      button.addEventListener('click', () => {
        preference = button.dataset.themeOption;
        try { localStorage.setItem(key, preference); } catch { /* Keep the choice in memory. */ }
        apply();
      });
    });
    apply();
    document.querySelectorAll('.theme-switch').forEach(group => { group.hidden = false; });
  });
})();
