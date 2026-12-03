/* Cultivate service worker
 * - Installs a release only if EVERY file matches the SHA-256 in version.json (all-or-nothing).
 * - Keeps the previous release cached as a fallback.
 * - If a new release fails to start 3 times (page never reports "booted"), it rolls back automatically.
 * - Serves everything from the phone's cache, so the app works with the server off.
 */
const VERSION = '2.0.0'; // stamped by tools/release.py — must match version.json
const PREFIX = 'cultivate-rel-';
const STATE_CACHE = 'cultivate-state';
const STATE_KEY = '/__cultivate_state__';
const MAX_FAILED_BOOTS = 3;

const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');
const sha256 = async buf => hex(await crypto.subtle.digest('SHA-256', buf));

async function getState() {
  try {
    const r = await (await caches.open(STATE_CACHE)).match(STATE_KEY);
    if (r) return await r.json();
  } catch (e) {}
  return { current: null, previous: null, confirmed: true, attempts: 0, rolledBack: null, rollbackAck: true };
}
async function putState(s) {
  await (await caches.open(STATE_CACHE)).put(STATE_KEY, new Response(JSON.stringify(s), { headers: { 'Content-Type': 'application/json' } }));
}

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const name = PREFIX + VERSION;
    await caches.delete(name); // start clean if a previous attempt was interrupted
    const res = await fetch('version.json?sw=' + VERSION + '&t=' + Date.now(), { cache: 'no-store' });
    if (!res.ok) throw new Error('version.json HTTP ' + res.status);
    const manBuf = await res.arrayBuffer();
    const man = JSON.parse(new TextDecoder().decode(manBuf));
    if (man.version !== VERSION) throw new Error('version mismatch: sw ' + VERSION + ' vs manifest ' + man.version);
    const files = Object.keys(man.files || {}).filter(f => f !== 'sw.js');
    if (!files.includes('index.html')) throw new Error('manifest missing index.html');
    const staged = [];
    for (const f of files) {
      const r = await fetch(f + '?v=' + VERSION, { cache: 'no-store' });
      if (!r.ok) throw new Error(f + ' HTTP ' + r.status);
      const buf = await r.arrayBuffer();
      const got = await sha256(buf);
      if (got !== man.files[f]) throw new Error('checksum mismatch on ' + f);
      staged.push([f, buf, r.headers.get('Content-Type') || 'application/octet-stream']);
    }
    // Everything verified — only now write the cache.
    const cache = await caches.open(name);
    for (const [f, buf, type] of staged) await cache.put(new Request(f), new Response(buf, { headers: { 'Content-Type': type } }));
    await cache.put(new Request('version.json'), new Response(manBuf, { headers: { 'Content-Type': 'application/json' } }));
    await cache.put(new Request('__complete__'), new Response('ok'));
  })());
  // No skipWaiting here: the page snapshots your data first, then tells us to activate.
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const s = await getState();
    if (s.current !== VERSION) {
      if (s.current && await hasComplete(s.current)) s.previous = s.current;
      const first = !s.current;
      s.current = VERSION; s.confirmed = first; s.attempts = 0; // first install: nothing to roll back to
    }
    await putState(s);
    const keep = new Set([STATE_CACHE, PREFIX + s.current, s.previous ? PREFIX + s.previous : '']);
    // Only ever touch Cultivate's own caches — other apps on this site (e.g. Shroomstead) keep theirs.
    for (const k of await caches.keys()) if (k.startsWith(PREFIX) && !keep.has(k)) await caches.delete(k);
    await self.clients.claim();
  })());
});

async function hasComplete(v) {
  const c = await caches.open(PREFIX + v);
  return !!(await c.match('__complete__'));
}

async function rollback(reason) {
  const s = await getState();
  if (!s.previous || !(await hasComplete(s.previous))) return false;
  s.rolledBack = s.current; s.rollbackAck = false; s.rollbackReason = reason;
  s.current = s.previous; s.previous = null; s.confirmed = true; s.attempts = 0;
  await putState(s);
  return true;
}

async function broadcastState(client) {
  const s = await getState();
  (client ? [client] : await self.clients.matchAll()).forEach(c => c.postMessage({ type: 'state', state: s }));
}

self.addEventListener('message', event => {
  const m = event.data || {};
  event.waitUntil((async () => {
    if (m.type === 'skipWaiting') return self.skipWaiting();
    const s = await getState();
    if (m.type === 'booted') {
      if (m.version === s.current && !s.confirmed) { s.confirmed = true; s.attempts = 0; await putState(s); }
    } else if (m.type === 'rollback') {
      const ok = await rollback('manual');
      event.source && event.source.postMessage({ type: 'rolledback', ok });
    } else if (m.type === 'ackRollback') {
      s.rollbackAck = true; await putState(s);
    } else if (m.type === 'getState') {
      await broadcastState(event.source);
    }
  })());
});

const PASSTHROUGH = /^\/api\//;
self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  const scope = new URL(self.registration.scope).pathname;
  let path = url.pathname.startsWith(scope) ? url.pathname.slice(scope.length) : url.pathname.replace(/^\//, '');
  if (PASSTHROUGH.test('/' + path) || path === 'sw.js' || url.searchParams.has('sw')) return; // network only
  const isNav = req.mode === 'navigate';
  if (isNav || path === '') path = 'index.html';
  event.respondWith((async () => {
    const s = await getState();
    let v = s.current || VERSION;
    if (isNav && !s.confirmed) {
      s.attempts = (s.attempts || 0) + 1;
      if (s.attempts > MAX_FAILED_BOOTS && await rollback('failed-boots')) {
        v = (await getState()).current;
      } else await putState(s);
    }
    const cache = await caches.open(PREFIX + v);
    const hit = await cache.match(path);
    if (hit) return hit;
    for (const k of await caches.keys()) {           // any release that has it
      if (!k.startsWith(PREFIX)) continue;
      const h = await (await caches.open(k)).match(path);
      if (h) return h;
    }
    return fetch(req);
  })());
});
