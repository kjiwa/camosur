document.addEventListener("DOMContentLoaded", function () {
  var found = /^#token=([0-9]+\.[0-9a-f]+)$/.exec(location.hash);
  if (!found) {
    document.querySelector(".empty").textContent = "Message the bot with: status";
    return;
  }
  document.cookie =
    "camosur-token=" + found[1] + "; Path=/status; SameSite=Strict; Max-Age=604800";
  location.replace("/status");
});
