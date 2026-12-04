// Applies the saved theme before first paint and wires every [data-theme-toggle] control.
// Loaded as a classic (render-blocking) script so the page never flashes the wrong theme.
(function () {
  var root = document.documentElement;
  try {
    var saved = localStorage.getItem('arena-theme');
    if (saved === 'light' || saved === 'dark') root.dataset.theme = saved;
  } catch (e) {
    // Storage may be unavailable; the system theme still applies.
  }

  document.addEventListener('click', function (event) {
    var target = event.target;
    if (!(target instanceof Element) || !target.closest('[data-theme-toggle]')) return;
    var prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
    var current = root.dataset.theme || (prefersDark ? 'dark' : 'light');
    var next = current === 'dark' ? 'light' : 'dark';
    root.dataset.theme = next;
    try {
      localStorage.setItem('arena-theme', next);
    } catch (e) {
      // The choice still applies to this page.
    }
  });
})();
