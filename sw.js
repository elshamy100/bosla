/* بوصلة المتداول — Service Worker
   - ملفات التطبيق: من الكاش الأول (يفتح فورًا ومن غير نت)، وبيتحدّث في الخلفية
   - stocks.json: من النت الأول عشان الأسعار تبقى أحدث حاجة، ولو مفيش نت من الكاش
   غيّر VERSION مع كل تعديل في index.html عشان المستخدمين ياخدوا النسخة الجديدة */
const VERSION = 'bosla-v2.4.0';
const SHELL = ['./', './index.html', './manifest.json', './icon-192.png', './icon-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return; // TradingView والخطوط: من النت مباشرة

  if (url.pathname.endsWith('/stocks.json')) {
    e.respondWith(
      fetch(req).then(res => {
        if (res.ok) { const copy = res.clone(); caches.open(VERSION).then(c => c.put('./stocks.json', copy)); }
        return res;
      }).catch(() => caches.match('./stocks.json'))
    );
    return;
  }

  e.respondWith(
    caches.match(req, { ignoreSearch: true }).then(hit => {
      const net = fetch(req).then(res => {
        if (res.ok) { const copy = res.clone(); caches.open(VERSION).then(c => c.put(req, copy)); }
        return res;
      }).catch(() => hit);
      return hit || net;
    })
  );
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
      for (const c of list) { if ('focus' in c) { c.navigate('./index.html#alerts'); return c.focus(); } }
      return self.clients.openWindow('./index.html#alerts');
    })
  );
});
