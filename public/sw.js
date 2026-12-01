/* 클레어덱스 웹 푸시 Service Worker (PR #35)
 *
 * push: 서버(push_service.py)가 보낸 JSON 을 잠금화면·브라우저 알림으로 띄운다.
 *   {title, body, icon, badge, url, tag}
 * notificationclick: 알림을 누르면 같은 사이트 탭을 찾아 그 글로 이동하고,
 *   없으면 새 창을 연다. data.url 이 없으면 메인(/), 그것도 없으면 /#breaking.
 */
"use strict";

const DEFAULT_URL = "/#breaking";
const DEFAULT_ICON = "/images/og-claredex.png";

self.addEventListener("install", () => {
  // 새 워커가 바로 대기열을 건너뛰고 활성화된다 — 푸시 수신이 늦어지지 않게.
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    try {
      const keys = await caches.keys();
      // 이 워커는 정적 자산을 캐시하지 않는다. 예전 실험이 남긴 캐시만 정리한다.
      await Promise.all(keys.filter((k) => k.indexOf("claredex-sw-") === 0).map((k) => caches.delete(k)));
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
