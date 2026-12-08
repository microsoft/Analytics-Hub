(function (root) {
  "use strict";

  const HOUR = 3600000;
  const formatDate = value => new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Chicago", weekday: "short", month: "short", day: "numeric",
    year: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short",
  }).format(new Date(value));

  function describe(status, now = Date.now()) {
    const expires = typeof status?.expiresAt === "string" ? Date.parse(status.expiresAt) : NaN;
    const checked = typeof status?.checkedAt === "string" ? Date.parse(status.checkedAt) : NaN;
    const remaining = expires - now;
    let state = "unknown";
    let message = "Update date unavailable. Ask the maintainer to verify the token expiry.";
    if (Number.isFinite(expires)) {
      state = remaining <= 0 ? "expired" : remaining <= 48 * HOUR ? "soon" : "scheduled";
      message = `${remaining <= 0 ? "Update overdue" : "Update before"}: ${formatDate(expires)}.`;
    }
    let detail = "Refreshes automatically after each token rotation snapshot. Times shown in US Central.";
    if (status?.apiStatus != null && status.apiStatus !== 200) {
      state = "error";
      detail = "Traffic access check failed. The date shown is the last recorded expiry; the maintainer should check the workflow.";
    } else if (Number.isFinite(checked) && now - checked > 36 * HOUR) {
      detail = "Expiry check is more than 36 hours old. The maintainer should check the snapshot workflow.";
    } else if (!Number.isFinite(checked) && Number.isFinite(expires)) {
      detail = "Recorded from the latest rotation. The next snapshot will verify this date. Times shown in US Central.";
    }
    if (Number.isFinite(checked)) detail += ` Last checked: ${formatDate(checked)}.`;
    return { state, message, detail };
  }

  function render(status, now = Date.now(), doc = document) {
    const box = doc.getElementById("token-renewal");
    if (!box) return;
    const description = describe(status, now);
    box.dataset.state = description.state;
    doc.getElementById("token-renewal-due").textContent = description.message;
    doc.getElementById("token-renewal-detail").textContent = description.detail;
  }

  const api = { describe, render };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.TrafficTokenStatus = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
