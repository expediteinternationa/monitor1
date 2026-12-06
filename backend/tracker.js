(function () {
  var s = document.currentScript;
  if (!s) return;
  var api = s.src.split("/api/t.js")[0] + "/api/track";
  var site = s.getAttribute("data-site") || location.hostname;
  var container = s.getAttribute("data-container") || "";
  function safeReferrer() {
    try {
      var ref = new URL(document.referrer);
      return ref.origin + ref.pathname;
    } catch (e) { return ""; }
  }
  function id(store, key) {
    try {
      var v = store.getItem(key);
      if (!v) { v = Math.random().toString(36).slice(2) + Date.now().toString(36); store.setItem(key, v); }
      return v;
    } catch (e) { return "anon-" + Math.random().toString(36).slice(2); }
  }
  var vid = id(localStorage, "_dm_vid");
  var sid = id(sessionStorage, "_dm_sid");
  function user() { return window.DM_USER || s.getAttribute("data-user") || ""; }
  function send(type) {
    var body = JSON.stringify({
      type: type, site: site, container: container, session_id: sid, visitor_id: vid, user: String(user()),
      page: location.pathname, title: document.title,
      referrer: safeReferrer(), screen: screen.width + "x" + screen.height,
      lang: navigator.language, tz: (Intl.DateTimeFormat().resolvedOptions() || {}).timeZone || ""
    });
    if (navigator.sendBeacon) navigator.sendBeacon(api, body);
    else fetch(api, { method: "POST", body: body, keepalive: true });
  }
  var last = location.pathname;
  function check() { if (location.pathname !== last) { last = location.pathname; send("view"); } }
  ["pushState", "replaceState"].forEach(function (m) {
    var o = history[m];
    history[m] = function () { var r = o.apply(this, arguments); setTimeout(check, 0); return r; };
  });
  window.addEventListener("popstate", check);
  window.addEventListener("pagehide", function () { send("leave"); });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) send("ping"); });
  window.DM_identify = function (u) { window.DM_USER = u; send("ping"); };
  send("view");
  setInterval(function () { if (!document.hidden) send("ping"); }, 15000);
})();
