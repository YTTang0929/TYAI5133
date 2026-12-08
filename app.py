import os
import json
import base64
from flask import Flask, render_template, request, jsonify, Response
from pywebpush import webpush, WebPushException
from py_vapid import Vapid01
from cryptography.hazmat.primitives import serialization

app = Flask(__name__)

# 設定班導/幹部發送推播的簡單密碼（可依需求修改）
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "115115")

# 自動產生或讀取 VAPID 推播金鑰（讓 Android 與 iOS 都能接收通知）
VAPID_FILE = "vapid_keys.json"

def get_vapid_keys():
    if os.path.exists(VAPID_FILE):
        with open(VAPID_FILE, "r") as f:
            return json.load(f)
    vapid = Vapid01()
    vapid.generate_keys()
    raw_pub = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint
    )
    pub_b64 = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("utf-8")
    priv_pem = vapid.private_pem().decode("utf-8")
    keys = {"public_key": pub_b64, "private_pem": priv_pem}
    with open(VAPID_FILE, "w") as f:
        json.dump(keys, f)
    return keys

vapid_keys = get_vapid_keys()

# 儲存已訂閱推播的同學裝置清單與最新公告紀錄
subscriptions = []
announcements = [
    {
        "title": "歡迎使用 115電子甲 班級小幫手！",
        "body": "請點擊上方「開啟班級推播通知」，未來有考試或班級公告會直接跳通知與小紅點提醒。",
        "time": "系統置頂"
    }
]

@app.route("/")
def home():
    return render_template(
        "index.html",
        vapid_public_key=vapid_keys["public_key"],
        announcements=announcements
    )

# PWA 應用程式設定檔（決定加到桌面後的名稱、圖示與全螢幕外觀）
@app.route("/manifest.json")
def manifest():
    data = {
        "name": "115電子甲 班級小幫手",
        "short_name": "115電子甲",
        "description": "115電子甲班級公佈欄、日曆提醒與即時推播小幫手",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#f8fafc",
        "theme_color": "#2563eb",
        "icons": [
            {
                "src": "/icon.svg",
                "sizes": "192x192 512x512",
                "type": "image/svg+xml",
                "purpose": "any maskable"
            }
        ]
    }
    return jsonify(data)

# 動態產生專屬班級 App 圖示（免另外上傳圖片檔）
@app.route("/icon.svg")
def icon_svg():
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
      <rect width="512" height="512" rx="112" fill="#2563eb"/>
      <text x="50%" y="44%" dominant-baseline="middle" text-anchor="middle"
            fill="#ffffff" font-family="sans-serif" font-weight="bold" font-size="130">115</text>
      <text x="50%" y="70%" dominant-baseline="middle" text-anchor="middle"
            fill="#dbeafe" font-family="sans-serif" font-weight="bold" font-size="88">電子甲</text>
    </svg>'''
    return Response(svg, mimetype="image/svg+xml")

# Service Worker（負責在手機背景接收推播並點亮桌面小紅點 Badge）
@app.route("/sw.js")
def service_worker():
    js = '''
    let unreadCount = 0;

    self.addEventListener('install', (event) => {
        self.skipWaiting();
    });

    self.addEventListener('activate', (event) => {
        event.waitUntil(self.clients.claim());
    });

    self.addEventListener('push', function(event) {
        let data = { title: '115電子甲 新通知', body: '班級公佈欄有新訊息，請點擊查看！' };
        if (event.data) {
            try {
                data = event.data.json();
            } catch (e) {
                data.body = event.data.text();
            }
        }

        unreadCount += 1;
        // 設定桌面 App 圖示右上角的小紅點數字（支援 Android 與 iOS 16.4+ PWA）
        if ('setAppBadge' in navigator) {
            navigator.setAppBadge(unreadCount).catch(() => {});
        }

        const options = {
            body: data.body,
            icon: '/icon.svg',
            badge: '/icon.svg',
            vibrate: [200, 100, 200],
            data: { url: '/' }
        };

        event.waitUntil(
            self.registration.showNotification(data.title, options)
        );
    });

    self.addEventListener('notificationclick', function(event) {
        event.notification.close();
        unreadCount = 0;
        if ('clearAppBadge' in navigator) {
            navigator.clearAppBadge().catch(() => {});
        }
        event.waitUntil(
            clients.openWindow(event.notification.data.url || '/')
        );
    });
    '''
    return Response(js, mimetype="application/javascript")

# 接收同學手機訂閱推播的註冊資料
@app.route("/api/subscribe", methods=["POST"])
def subscribe():
    sub_info = request.get_json()
    if sub_info and sub_info not in subscriptions:
        subscriptions.append(sub_info)
    return jsonify({"status": "ok", "count": len(subscriptions)})

# 班導 / 幹部發送全班推播通知 API
@app.route("/api/broadcast", methods=["POST"])
def broadcast():
    data = request.get_json()
    pwd = data.get("password", "")
    title = data.get("title", "").strip()
    body = data.get("body", "").strip()

    if pwd != ADMIN_PASSWORD:
        return jsonify({"status": "error", "message": "管理密碼錯誤！"}), 403
    if not title or not body:
        return jsonify({"status": "error", "message": "請輸入通知標題與內容！"}), 400

    announcements.insert(0, {
        "title": title,
        "body": body,
        "time": "剛剛發布"
    })

    payload = json.dumps({"title": f"📢 {title}", "body": body})
    success_count = 0
    dead_subs = []

    for sub in subscriptions:
        try:
            webpush(
                subscription_info=sub,
                data=payload,
                vapid_private_key=vapid_keys["private_pem"],
                vapid_claims={"sub": "mailto:tyai5133@example.com"}
            )
            success_count += 1
        except WebPushException:
            dead_subs.append(sub)

    for dead in dead_subs:
        if dead in subscriptions:
            subscriptions.remove(dead)

    return jsonify({
        "status": "ok",
        "sent": success_count,
        "total": len(subscriptions)
    })

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
