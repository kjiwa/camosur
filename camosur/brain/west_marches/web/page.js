(function () {
  var PERIOD_MS = 5000;

  function summaries(main) {
    return Array.from(main.querySelectorAll("summary"));
  }

  function replaceCards(main, next) {
    var focused = main.contains(document.activeElement);
    var at = summaries(main).indexOf(document.activeElement);
    var opened = Array.from(main.querySelectorAll("details")).map(function (d) {
      return d.open;
    });
    main.replaceChildren.apply(main, Array.from(next.childNodes));
    main.querySelectorAll("details").forEach(function (d, i) {
      if (opened[i]) d.open = true;
    });
    if (focused) refocus(summaries(main)[at] || document.querySelector("h1"));
  }

  function refocus(target) {
    if (!target) return;
    if (target.tagName === "H1") target.tabIndex = -1;
    target.focus({ preventScroll: true });
  }

  function copyMeta(page) {
    var meta = document.querySelector("header .meta");
    var next = page.querySelector("header .meta");
    if (meta && next && meta.textContent !== next.textContent) meta.textContent = next.textContent;
  }

  function refresh() {
    var main = document.querySelector("main.cards");
    if (!main) return;
    // The markup as served: the live one differs once a reader opens a list.
    var shown = main.innerHTML;

    function swap(text) {
      var page = new DOMParser().parseFromString(text, "text/html");
      var next = page.querySelector("main.cards");
      copyMeta(page);
      if (!next || next.innerHTML === shown) return;
      shown = next.innerHTML;
      replaceCards(main, next);
    }

    var timer = null;
    var busy = false;

    function schedule() {
      clearTimeout(timer);
      timer = setTimeout(tick, PERIOD_MS);
    }

    function done() {
      busy = false;
      schedule();
    }

    function tick() {
      clearTimeout(timer);
      if (busy || document.visibilityState !== "visible") return;
      busy = true;
      fetch(location.href, { cache: "no-cache", signal: AbortSignal.timeout(PERIOD_MS * 2) })
        .then(function (response) {
          if (!response.ok) throw new Error(response.status);
          return response.text();
        })
        .then(swap)
        .then(done, done);
    }

    document.addEventListener("visibilitychange", tick);
    schedule();
  }

  document.addEventListener("DOMContentLoaded", refresh);
})();
