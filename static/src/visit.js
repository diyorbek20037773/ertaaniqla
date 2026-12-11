// Cookieless visit signal (DECISIONS D-118). One request per page a real browser shows, so the
// daily report counts people instead of bots that only download HTML. No cookie, no id, no third
// party: nginx answers 204 and its access log (anonymised IP) is all that remains.
export function sendVisit() {
  if (navigator.webdriver) return; // browser automation announces itself
  const url = "/v/?p=" + encodeURIComponent(location.pathname);
  try {
    if (navigator.sendBeacon && navigator.sendBeacon(url)) return;
    fetch(url, { method: "POST", keepalive: true, credentials: "omit" }).catch(() => {});
  } catch (e) {
    /* never break the page for a statistic */
  }
}
