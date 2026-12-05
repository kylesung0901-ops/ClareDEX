/* 클레어덱스 웹 푸시 클라이언트 (PR #35)
 *
 * Service Worker(/sw.js) 등록 → VAPID 공개키(/api/push/public-key) → pushManager.subscribe()
 * → /api/push/subscribe 저장 → /api/push/test 로 테스트 푸시.
 * 권한 요청은 사용자가 버튼을 누를 때만 한다(페이지를 열자마자 권한 팝업을 띄우지 않는다).
 */
(function () {
  "use strict";

  const ENDPOINT_KEY = "claredex_push_endpoint";
  const state = { registration: null, subscription: null, busy: false };

  function supported() {
    return typeof navigator !== "undefined"
      && "serviceWorker" in navigator
      && "PushManager" in window
      && "Notification" in window;
  }

  function readEndpoint() {
    try { return localStorage.getItem(ENDPOINT_KEY) || ""; } catch (e) { return ""; }
  }

  function storeEndpoint(endpoint) {
    try {
      if (endpoint) localStorage.setItem(ENDPOINT_KEY, endpoint);
      else localStorage.removeItem(ENDPOINT_KEY);
    } catch (e) { /* 저장 실패는 무시 — 이번 세션에는 메모리 값으로 동작한다 */ }
  }

  /* VAPID 공개키(base64url) → Uint8Array (applicationServerKey) */
  function urlBase64ToUint8Array(base64String) {
    const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(base64);
    const out = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
    return out;
  }

  async function register() {
    if (!supported()) return null;
    if (state.registration) return state.registration;
    try {
      state.registration = await navigator.serviceWorker.register("/sw.js", {
        scope: "/",
        updateViaCache: "none"
      });
      return state.registration;
    } catch (e) {
      return null;
    }
  }

  async function currentSubscription() {
    const registration = await register();
    if (!registration) return null;
    try {
      const subscription = await registration.pushManager.getSubscription();
      state.subscription = subscription || null;
      if (subscription) storeEndpoint(subscription.endpoint);
      return state.subscription;
    } catch (e) {
      return null;
    }
  }

  async function enable() {
    if (!supported()) {
      throw new Error("이 브라우저는 웹 푸시를 지원하지 않습니다. 크롬·엣지·삼성 인터넷에서 켜 주세요.");
    }
    if (Notification.permission === "denied") {
      throw new Error("브라우저에서 알림이 차단되어 있습니다. 주소창 옆 자물쇠에서 알림을 허용해 주세요.");
    }
    let permission = Notification.permission;
    if (permission !== "granted") {
      try {
        if (window.ClareDEXTrack && window.ClareDEXTrack.stage) {
          window.ClareDEXTrack.stage("push_permission_prompt", { once: true });
        }
      } catch (e) { /* noop */ }
      permission = await Notification.requestPermission();
    }
    if (permission !== "granted") {
      throw new Error("알림 권한을 허용해야 푸시가 도착합니다. 주소창 옆 자물쇠 → 알림 → 허용으로 바꾸면 다시 켤 수 있습니다.");
    }
    /* 권한을 실제로 허용한 순간만 한 번 남긴다(이미 허용된 상태의 재연결은 세지 않는다) */
    try {
      if (window.ClareDEXTrack && window.ClareDEXTrack.cta) {
        window.ClareDEXTrack.cta("push_permission_allow", "이 기기 푸시 허용");
      }
      if (window.ClareDEXTrack && window.ClareDEXTrack.stage) {
        window.ClareDEXTrack.stage("push_permission_granted", { once: true });
      }
    } catch (e) { /* 계측 실패는 푸시를 막지 않는다 */ }

    const registration = await register();
    if (!registration) {
      throw new Error("서비스 워커를 등록하지 못했습니다. 잠시 후 다시 시도해 주세요.");
    }

    const keyRes = await fetch("/api/push/public-key", { cache: "no-store" });
    const keyData = await keyRes.json().catch(() => ({}));
    if (!keyRes.ok || !keyData.ok || !keyData.public_key) {
      throw new Error(keyData.error || "푸시 키를 받지 못했습니다.");
    }

    let subscription = await registration.pushManager.getSubscription();
    if (!subscription) {
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(keyData.public_key)
      });
    }
    const payload = subscription.toJSON ? subscription.toJSON() : {};
    const keys = payload.keys || {};
    if (!payload.endpoint || !keys.p256dh || !keys.auth) {
      throw new Error("푸시 구독 정보를 만들지 못했습니다. 잠시 후 다시 시도해 주세요.");
    }

    const res = await fetch("/api/push/subscribe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ endpoint: payload.endpoint, keys: { p256dh: keys.p256dh, auth: keys.auth } })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      throw new Error(data.error || "푸시 구독을 저장하지 못했습니다.");
    }
    state.subscription = subscription;
    storeEndpoint(subscription.endpoint);
    return data;
  }

  async function test() {
    const subscription = state.subscription || await currentSubscription();
    const endpoint = (subscription && subscription.endpoint) || readEndpoint();
    const res = await fetch("/api/push/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(endpoint ? { endpoint: endpoint } : {})
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      throw new Error(data.error || "테스트 푸시를 보내지 못했습니다.");
    }
    return data;
  }

  function status() {
    return {
      supported: supported(),
      permission: supported() ? Notification.permission : "unsupported",
      endpoint: readEndpoint()
    };
  }

  window.ClareDEXPush = {
    enable: enable,
    test: test,
    status: status,
    register: register,
    currentSubscription: currentSubscription
  };

  // 권한 팝업 없이 워커만 미리 등록해 둔다(첫 푸시가 늦지 않게).
  register();
})();
