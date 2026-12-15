(function () {
  var root = document.documentElement;
  var key = "camosur-map-theme";
  var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");

  function setTheme(mode) {
    if (mode === "light" || mode === "dark") root.dataset.theme = mode;
    else delete root.dataset.theme;
  }

  function bind() {
    var button = document.getElementById("theme-toggle");
    var metas = document.querySelectorAll('meta[name="theme-color"]');

    function syncThemeColor() {
      var color = getComputedStyle(document.body).backgroundColor;
      metas.forEach(function (meta) {
        meta.setAttribute("content", color);
      });
    }

    function show() {
      button.textContent = "Theme: " + (root.dataset.theme || "auto");
      syncThemeColor();
    }

    show();

    if (dark && dark.addEventListener) {
      dark.addEventListener("change", syncThemeColor);
    }

    button.addEventListener("click", function () {
      var current = root.dataset.theme || "auto";
      var next = current === "auto" ? "light" : current === "light" ? "dark" : "auto";
      try {
        if (next === "auto") localStorage.removeItem(key);
        else localStorage.setItem(key, next);
      } catch {
        // Blocked storage: the choice lasts for this page only.
      }
      setTheme(next);
      show();
    });
  }

  var saved = null;
  try {
    saved = localStorage.getItem(key);
  } catch {
    // Blocked storage: nothing was saved.
  }
  setTheme(saved);
  document.addEventListener("DOMContentLoaded", bind);
})();
