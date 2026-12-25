// Runs before the page is drawn, so the wrong theme never flashes up.
(() => {
  const key = 'setuplabs-theme-dark';
  let dark = true;
  try { dark = localStorage.getItem(key) !== '0'; } catch { /* storage is off: stay dark */ }
  const show = () => {
    document.documentElement.classList.toggle('light', !dark);
    const button = document.getElementById('theme');
    if (button) button.textContent = dark ? 'Light mode' : 'Dark mode';
  };
  show();
  document.addEventListener('DOMContentLoaded', () => {
    show();
    document.getElementById('theme').addEventListener('click', () => {
      dark = !dark;
      try { localStorage.setItem(key, dark ? '1' : '0'); } catch { /* lasts until reload */ }
      show();
    });
  });
})();
