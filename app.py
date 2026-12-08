import os
import json
import time
import hashlib
import base64
import requests
from datetime import datetime, timedelta, timezone
from flask import Flask, render_template, request, jsonify, Response
from pywebpush import webpush, WebPushException
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization
from apscheduler.schedulers.background import BackgroundScheduler
from icalendar import Calendar

app = Flask(__name__)

GOOGLE_DOC_ID = os.environ.get("GOOGLE_DOC_ID", "").strip()
GOOGLE_CAL_ICS_URL = os.environ.get("GOOGLE_CAL_ICS_URL", "").strip()

VAPID_FILE = "vapid_keys.json"
TW_TZ = timezone(timedelta(hours=8))

def get_vapid_keys():
    if os.path.exists(VAPID_FILE):
        with open(VAPID_FILE, "r") as f:
            return json.load(f)
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = private_key.public_key()
    raw_pub = public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint
    )
    pub_b64 = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("utf-8")
    priv_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()
    ).decode("utf-8")
    keys = {"public_key": pub_b64, "private_pem": priv_pem}
    with open(VAPID_FILE, "w") as f:
        json.dump(keys, f)
    return keys

vapid_keys = get_vapid_keys()
subscriptions = []

doc_state = {
    "last_notified_hash": None,
    "pending_hash": None,
    "pending_text": "",
    "last_modified_ts": None,
    "current_display": "尚未設定 GOOGLE_DOC_ID 或正在讀取班級即時看板...",
    "last_updated_str": "同步中"
}

calendar_events = []

def send_push_to_all(title, body):
    payload = json.dumps({"title": title, "body": body})
    dead_subs = []
    for sub in subscriptions:
        try:
            webpush(
                subscription_info=sub,
                data=payload,
                vapid_private_key=vapid_keys["private_pem"],
                vapid_claims={"sub": "mailto:tyai5133@example.com"}
            )
        except WebPushException:
            dead_subs.append(sub)
    for dead in dead_subs:
        if dead in subscriptions:
            subscriptions.remove(dead)

def check_google_doc_job():
    if not GOOGLE_DOC_ID:
        return
    export_url = f"https://docs.google.com/document/d/{GOOGLE_DOC_ID}/export?format=txt"
    try:
        res = requests.get(export_url, timeout=10)
        if res.status_code != 200:
            return
        text = res.text.strip()
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        now_ts = time.time()
        now_str = datetime.now(TW_TZ).strftime("%m/%d %H:%M")

        if doc_state["last_notified_hash"] is None:
            doc_state["last_notified_hash"] = content_hash
            doc_state["current_display"] = text[:600]
            doc_state["last_updated_str"] = now_str
            return

        if content_hash != doc_state["last_notified_hash"]:
            if content_hash != doc_state["pending_hash"]:
                doc_state["pending_hash"] = content_hash
                doc_state["pending_text"] = text
                doc_state["last_modified_ts"] = now_ts
            else:
                if doc_state["last_modified_ts"] and (now_ts - doc_state["last_modified_ts"] >= 300):
                    doc_state["last_notified_hash"] = content_hash
                    doc_state["current_display"] = text[:600]
                    doc_state["last_updated_str"] = now_str
                    doc_state["pending_hash"] = None
                    doc_state["last_modified_ts"] = None

                    preview = text.splitlines()[0][:40] if text else "班級看板已更新"
                    send_push_to_all("📢 115電子甲 即時看板更新", f"最新內容：{preview}...")
        else:
            doc_state["pending_hash"] = None
            doc_state["last_modified_ts"] = None
    except Exception:
        pass

def sync_google_calendar_job():
    if not GOOGLE_CAL_ICS_URL:
        return
    try:
        res = requests.get(GOOGLE_CAL_ICS_URL, timeout=10)
        if res.status_code != 200:
            return
        cal = Calendar.from_ical(res.content)
        now = datetime.now(TW_TZ)
        upcoming = []
        for component in cal.walk():
            if component.name == "VEVENT":
                summary = str(component.get("summary", "無標題事項"))
                dtstart = component.get("dtstart").dt
                if isinstance(dtstart, datetime):
                    dt_tw = dtstart.astimezone(TW_TZ)
                    date_str = dt_tw.strftime("%m/%d %H:%M")
                else:
                    dt_tw = datetime(dtstart.year, dtstart.month, dtstart.day, tzinfo=TW_TZ)
                    date_str = dtstart.strftime("%m/%d (全天)")
                if now - timedelta(days=1) <= dt_tw <= now + timedelta(days=14):
                    upcoming.append({"title": summary, "time": date_str, "sort_key": dt_tw.timestamp()})
        upcoming.sort(key=lambda x: x["sort_key"])
        calendar_events.clear()
        calendar_events.extend(upcoming[:10])
    except Exception:
        pass

scheduler = BackgroundScheduler(timezone="Asia/Taipei")
scheduler.add_job(check_google_doc_job, "interval", minutes=1, id="doc_watcher")
scheduler.add_job(sync_google_calendar_job, "interval", minutes=15, id="cal_syncer")
scheduler.start()

@app.route("/")
def home():
    if doc_state["last_notified_hash"] is None:
        check_google_doc_job()
    if not calendar_events:
        sync_google_calendar_job()
    return render_template(
        "index.html",
        vapid_public_key=vapid_keys["public_key"],
        doc_state=doc_state,
        calendar_events=calendar_events
    )

@app.route("/manifest.json")
def manifest():
    return jsonify({
        "name": "115電子甲 班級小幫手",
        "short_name": "115電子甲",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#f8fafc",
        "theme_color": "#2563eb",
        "icons": [{"src": "/icon.svg", "sizes": "192x192 512x512", "type": "image/svg+xml", "purpose": "any maskable"}]
    })

@app.route("/icon.svg")
def icon_svg():
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
      <rect width="512" height="512" rx="112" fill="#2563eb"/>
      <text x="50%" y="44%" dominant-baseline="middle" text-anchor="middle" fill="#ffffff" font-family="sans-serif" font-weight="bold" font-size="130">115</text>
      <text x="50%" y="70%" dominant-baseline="middle" text-anchor="middle" fill="#dbeafe" font-family="sans-serif" font-weight="bold" font-size="88">電子甲</text>
    </svg>'''
    return Response(svg, mimetype="image/svg+xml")

@app.route("/sw.js")
def service_worker():
    js = '''
    let unreadCount = 0;
    self.addEventListener('install', e => self.skipWaiting());
    self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
    self.addEventListener('push', function(event) {
        let data = { title: '115電子甲 新通知', body: '班級公佈欄或日曆有更新！' };
        if (event.data) {
            try { data = event.data.json(); } catch (e) { data.body = event.data.text(); }
        }
        unreadCount += 1;
        if ('setAppBadge' in navigator) { navigator.setAppBadge(unreadCount).catch(() => {}); }
        event.waitUntil(self.registration.showNotification(data.title, {
            body: data.body, icon: '/icon.svg', badge: '/icon.svg', vibrate: [200, 100, 200], data: { url: '/' }
        }));
    });
    self.addEventListener('notificationclick', function(event) {
        event.notification.close();
        unreadCount = 0;
        if ('clearAppBadge' in navigator) { navigator.clearAppBadge().catch(() => {}); }
        event.waitUntil(clients.openWindow('/'));
    });
    '''
    return Response(js, mimetype="application/javascript")

@app.route("/api/subscribe", methods=["POST"])
def subscribe():
    sub_info = request.get_json()
    if sub_info and sub_info not in subscriptions:
        subscriptions.append(sub_info)
    return jsonify({"status": "ok"})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
