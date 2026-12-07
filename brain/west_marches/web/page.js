(function () {
  var PERIOD_MS = 5000;

  function refresh() {
    var main = document.querySelector("main.cards");
    if (!main) return;

    function swap(text) {
      var next = new DOMParser().parseFromString(text, "text/html").querySelector("main.cards");
      if (!next || next.innerHTML === main.innerHTML) return;
      var focused = main.contains(document.activeElement);
      var opened = Array.from(main.querySelectorAll("details")).map(function (d) {
        return d.open;
      });
      main.replaceChildren.apply(main, Array.from(next.childNodes));
      main.querySelectorAll("details").forEach(function (d, i) {
        if (opened[i]) d.open = true;
      });
      var heading = document.querySelector("h1");
      if (focused && heading) {
        heading.tabIndex = -1;
        heading.focus();
      }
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
