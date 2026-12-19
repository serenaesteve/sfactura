// Service worker de sfactura: la app se abre aunque no haya red (la última versión vista).
// La API nunca se guarda: son datos cifrados de cada cuenta.
const CACHE = "sfactura-v2";
const BASE = ["/", "/index.html", "/css/sfactura.css", "/js/app.js", "/js/util.js", "/js/estado.js", "/js/trimestre.js",
  "/js/gastos.js", "/js/facturas.js", "/js/clientes.js", "/js/ajustes.js", "/js/camara.js", "/favicon.svg",
  "/fuentes/DMSans.woff2", "/fuentes/DMMono-400.woff2", "/fuentes/DMMono-500.woff2"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(BASE)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  // primero la red (para tener siempre lo último); sin red, lo guardado
  e.respondWith(fetch(e.request).then((r) => {
    if (r.ok) { const copia = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copia)); }
    return r;
  }).catch(() => caches.match(e.request).then((r) => r || caches.match("/index.html"))));
});
