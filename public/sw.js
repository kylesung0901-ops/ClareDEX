/* 클레어덱스 Service Worker — 웹 푸시 + 오프라인 껍데기 (PWA 설치 조건)
 *
 * push: 서버(push_service.py)가 보낸 JSON 을 잠금화면·브라우저 알림으로 띄운다.
 *   {title, body, icon, badge, url, tag}
 * notificationclick: 알림을 누르면 같은 사이트 탭을 찾아 그 글로 이동하고,
 *   없으면 새 창을 연다. data.url 이 없으면 메인(/), 그것도 없으면 /#breaking.
 * fetch: Chrome 설치 조건(설치 가능한 PWA)을 충족하도록 모든 GET 을 처리한다.
 *   - 화면 이동: 네트워크 우선, 끊겼을 때만 저장해 둔 껍데기(/offline.html)
 *   - 같은 사이트의 정적 파일(아이콘·CSS·JS): 캐시 우선(빠른 재방문)
 *   - /api/ 는 절대 캐시하지 않는다 — 시세·속보는 항상 최신이어야 한다
 * install/activate: 껍데기만 미리 저장하고, 예전 버전 캐시는 정리한다.
 */
"use strict";

const DEFAULT_URL = "/#breaking";
const DEFAULT_ICON = "/images/og-claredex.png";
const SHELL_CACHE = "claredex-shell-v82";
const SHELL_FILES = [
  "/offline.html",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  // 새 워커가 바로 대기열을 건너뛰고 활성화된다 — 푸시 수신이 늦어지지 않게.
  event.waitUntil((async () => {
    try {
      const cache = await caches.open(SHELL_CACHE);
      await cache.addAll(SHELL_FILES.map((url) => new Request(url, { cache: "reload" })));
    } catch (e) { /* 오프라인 껍데기 저장 실패는 푸시를 막지 않는다 */ }
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    try {
      const keys = await caches.keys();
      // 이 워커가 쓰는 껍데기 하나만 남기고 예전 실험·구버전 캐시는 지운다.
      await Promise.all(keys.filter((k) => k.indexOf("claredex-") === 0 && k !== SHELL_CACHE)
        .map((k) => caches.delete(k)));
    } catch (e) { /* 캐시 API 가 없어도 푸시는 동작한다 */ }
    await self.clients.claim();
  })());
});

function readPayload(event) {
  if (!event.data) return {};
  try {
    const parsed = event.data.json();
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (e) {
    try { return { body: event.data.text() }; } catch (e2) { return {}; }
  }
}

self.addEventListener("push", (event) => {
  const payload = readPayload(event);
  const data = payload.data && typeof payload.data === "object" ? payload.data : {};
  const url = data.url || payload.url || DEFAULT_URL;
  const title = payload.title || "클레어덱스 실시간 푸시";
  const options = {
    body: payload.body || "새 공식 속보가 도착했습니다. 눌러서 3초 요약을 확인하세요.",
    icon: payload.icon || DEFAULT_ICON,
    badge: payload.badge || DEFAULT_ICON,
    tag: payload.tag || "claredex",
    data: { url: url },
    lang: "ko",
    requireInteraction: false,
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const raw = (event.notification.data && event.notification.data.url) || DEFAULT_URL;
  let target;
  try { target = new URL(raw, self.location.origin).href; }
  catch (e) { target = self.location.origin + DEFAULT_URL; }

  event.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of all) {
      if (client.url === target) {
        await client.focus();
        return;
      }
    }
    // 같은 사이트 탭이 이미 열려 있으면 그 탭을 그 주소로 옮겨 연다.
    for (const client of all) {
      if (client.url.indexOf(self.location.origin) === 0 && "navigate" in client) {
        await client.focus();
        try { await client.navigate(target); return; } catch (e) { /* 아래 openWindow 로 넘어간다 */ }
      }
    }
    await self.clients.openWindow(target);
  })());
});

/* ---------------------------------------------------------------- fetch
 * 설치 가능 조건을 채우면서도 '숫자가 멈춰 보이는' 일이 없도록:
 * 화면(HTML)·API 는 네트워크가 언제나 우선이고, 껍데기 정적 파일만 캐시를 먼저 본다.
 */
const CACHEABLE = /\.(?:css|js|png|jpe?g|svg|webp|gif|ico|woff2?|ttf)$/i;

async function networkFirst(request) {
  try {
    return await fetch(request);
  } catch (e) {
    const cached = await caches.match("/offline.html");
    if (cached) return cached;
    throw e;
  }
}

async function cacheFirst(request) {
  const hit = await caches.match(request);
  if (hit) return hit;
  const response = await fetch(request);
  if (response && response.ok) {
    try {
      const copy = response.clone();
      const cache = await caches.open(SHELL_CACHE);
      cache.put(request, copy);
    } catch (e) { /* 저장 실패는 응답을 막지 않는다 */ }
  }
  return response;
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  let url;
  try { url = new URL(request.url); } catch (e) { return; }
  if (url.origin !== self.location.origin) return;          // 폰트·외부 CDN 은 브라우저에 맡긴다
  if (url.pathname.indexOf("/api/") === 0) return;          // API 는 캐시 금지 — 시세·속보는 항상 최신
  if (url.pathname === "/sw.js") return;

  if (request.mode === "navigate") {
    event.respondWith(networkFirst(request));
    return;
  }
  if (CACHEABLE.test(url.pathname)) {
    event.respondWith(cacheFirst(request));
  }
});
