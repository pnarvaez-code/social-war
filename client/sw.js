/*
 * For the game as an application (installed, or in an APK): without connection it shows a page that says it, instead of
 * the error of the browser. It keeps nothing else: the browser already keeps the files of the game.
 */
const OFFLINE = `<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Social Wars</title>
<style>body{margin:0;height:100vh;display:grid;place-content:center;gap:16px;text-align:center;background:#1b2408;color:#fff;font:18px system-ui}
button{font:inherit;padding:12px 24px;border:0;border-radius:8px;background:#17708c;color:#fff}</style>
<p>Sin conexión. Revisa tu Internet.<br>No connection. Check your Internet.</p>
<button onclick="location.reload()">Reintentar / Retry</button>
<script>addEventListener("online", () => location.reload())</script>`;

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
    if (event.request.mode !== "navigate") return;
    event.respondWith(fetch(event.request).catch(() =>
        new Response(OFFLINE, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
