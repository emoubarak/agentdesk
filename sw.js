self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
// Sent by push.py to a phone. A page on screen notifies by itself (tnotify in index.html), with its own rules.
self.addEventListener("push", e => e.waitUntil((async () => {
  const d = e.data.json(), cs = await self.clients.matchAll({type: "window", includeUncontrolled: true});
  const seen = d.test ? [] : cs.filter(c => c.visibilityState === "visible");
  if (seen.some(c => c.frameType !== "nested")) return;
  // In the hub's frame the page shows its own message, but the browser does not count a frame as a page on screen and
  // would say "updated in the background" if nothing was shown: a silent notification.
  let again = false;
  for (const n of await self.registration.getNotifications()) {
    if (!n.data?.id) continue;
    if (n.data.id === d.tag) again = n.data.t === d.t;
    else if (d.pending && !d.pending.includes(n.data.id)) n.close();
  }
  await self.registration.showNotification(d.title, {body: d.body, icon: "/icons/icon-192.png", tag: d.tag, renotify: !again && !seen.length, silent: !!seen.length,
    requireInteraction: !!d.wait, data: {id: d.test ? "" : d.tag, t: d.t, url: d.url, hub: d.hub}});
})()));
self.addEventListener("message", e => {
  const keep = e.data?.keep;
  if (Array.isArray(keep)) e.waitUntil(self.registration.getNotifications().then(l => { for (const n of l) if (n.data?.id && !keep.includes(n.data.id)) n.close() }));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = e.notification.data?.url || "/", hub = e.notification.data?.hub;
  e.waitUntil(self.clients.matchAll({type: "window", includeUncontrolled: true}).then(cs => {
    // With a hub (its address in data.hub), its frame is used, else the hub is opened: never AgentDesk alone in the browser.
    const c = hub ? cs.find(x => x.frameType === "nested") : cs[0];
    if (!c && hub) // the frame about to load reads where to go
      return caches.open("open").then(s => s.put("/pending-open", new Response(JSON.stringify({url, at: Date.now()})))).then(() => self.clients.openWindow(hub));
    if (c) { c.postMessage({open: url}); return c.focus(); }
    return self.clients.openWindow(url);
  }));
});
