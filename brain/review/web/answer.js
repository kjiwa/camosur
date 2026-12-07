(function () {
  var root;
  var run;

  function hex(buffer) {
    return Array.from(new Uint8Array(buffer))
      .map(function (byte) {
        return byte.toString(16).padStart(2, "0");
      })
      .join("");
  }

  // CloudFront needs the body hash. Plain HTTP off localhost has no crypto.subtle.
  function headers(body) {
    var plain = { "content-type": "application/json" };
    if (!window.crypto || !crypto.subtle) return Promise.resolve(plain);
    return crypto.subtle.digest("SHA-256", new TextEncoder().encode(body)).then(function (digest) {
      plain["x-amz-content-sha256"] = hex(digest);
      return plain;
    });
  }

  function send(check, verdict) {
    var body = JSON.stringify({ check: check, verdict: verdict });
    return headers(body).then(function (sent) {
      return fetch("/review/" + encodeURIComponent(run) + "/answer" + location.search, {
        method: "POST",
        headers: sent,
        body: body,
      });
    });
  }

  function buttons(box, disabled) {
    box.querySelectorAll("button").forEach(function (button) {
      button.disabled = disabled;
    });
  }

  function done(box, verdict) {
    box.querySelector(".actions").hidden = true;
    box.querySelector(".result").textContent =
      "Sent: you said " + verdict + ". The bot applies it soon.";
    box.querySelector("h3").focus();
  }

  function failed(box, number, why) {
    buttons(box, false);
    box.querySelector(".result").textContent =
      "Could not send the answer (" + why + "). Press a button to try again, or type " +
      '"review yes ' + number + '" or "review no ' + number + '" to the bot.';
  }

  function answer(button) {
    var box = button.closest(".check");
    var number = Number(box.dataset.check);
    var verdict = button.dataset.verdict;
    buttons(box, true);
    box.querySelector(".result").textContent = "Sending.";
    send(number, verdict).then(
      function (response) {
        if (response.ok) done(box, verdict);
        else failed(box, number, "error " + response.status);
      },
      function () {
        failed(box, number, "no connection");
      }
    );
  }

  document.addEventListener("DOMContentLoaded", function () {
    root = document.querySelector("[data-run]");
    if (!root) return;
    run = root.dataset.run;
    root.addEventListener("click", function (event) {
      var button = event.target.closest("button[data-verdict]");
      if (button) answer(button);
    });
  });
})();
