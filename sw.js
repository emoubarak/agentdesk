self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
// Sent by push.py to a phone. A page on screen notifies by itself (tnotify in index.html), with its own rules.
self.addEventListener("push", e => e.waitUntil((async () => {
  const d = e.data.json(), cs = await self.clients.matchAll({type: "window", includeUncontrolled: true});
  if (!d.test && cs.some(c => c.visibilityState === "visible")) return;
  let again = false;
  for (const n of await self.registration.getNotifications()) {
    if (!n.data?.id) continue;
    if (n.data.id === d.tag) again = n.data.t === d.t;
    else if (d.pending && !d.pending.includes(n.data.id)) n.close();
  }
  await self.registration.showNotification(d.title, {body: d.body, icon: "/icons/icon-192.png", tag: d.tag, renotify: !again,
    requireInteraction: !!d.wait, data: {id: d.test ? "" : d.tag, t: d.t, url: d.url}});
})()));
self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = e.notification.data?.url || "/";
  e.waitUntil(self.clients.matchAll({type: "window", includeUncontrolled: true}).then(cs => {
    const c = cs[0];
    if (c) { c.postMessage({open: url}); return c.focus(); }
    return self.clients.openWindow(url);
  }));
});
