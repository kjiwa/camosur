(function () {
  var root = document.documentElement;
  var button = document.getElementById("theme-toggle");
  var metas = document.querySelectorAll('meta[name="theme-color"]');
  var key = "camosur-map-theme";
  var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");

  function syncThemeColor() {
    var color = getComputedStyle(document.body).backgroundColor;
    metas.forEach(function (meta) {
      meta.setAttribute("content", color);
    });
  }

  function apply(mode) {
    if (mode === "light" || mode === "dark") {
      root.dataset.theme = mode;
      button.textContent = "Theme: " + mode;
    } else {
      delete root.dataset.theme;
      button.textContent = "Theme: auto";
    }
    syncThemeColor();
  }

  var saved = null;
  try {
    saved = localStorage.getItem(key);
  } catch (e) {}
  apply(saved);

  if (dark && dark.addEventListener) {
    dark.addEventListener("change", syncThemeColor);
  }

  button.addEventListener("click", function () {
    var current = root.dataset.theme || "auto";
    var next = current === "auto" ? "light" : current === "light" ? "dark" : "auto";
    try {
      if (next === "auto") localStorage.removeItem(key);
      else localStorage.setItem(key, next);
    } catch (e) {}
    apply(next);
  });
})();
