"""
Horizon Archive - Local Admin Dashboard Server
Serves the dark-mode responsive admin panel with live video playback,
topic queue manager, and one-click multi-platform publishing.
"""

import os
import sys
import re
import socket
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import json
import mimetypes
import subprocess
import threading
from http.server import HTTPServer, SimpleHTTPRequestHandler
import urllib.parse

from engine.config import (
    YOUTUBE_HANDLE,
    BRAND_NAME,
    FB_PAGE_ID,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID
)
from engine.db import db
from engine.publisher import publisher

PORT = 5000
PUBLIC_MOBILE_URL = None

def get_local_wifi_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()

LOCAL_WIFI_IP = get_local_wifi_ip()

def start_mobile_tunnel():
    global PUBLIC_MOBILE_URL
    cf_bin = PROJECT_ROOT / "bin" / "cloudflared.exe"
    if not cf_bin.exists():
        return

    try:
        proc = subprocess.Popen(
            [str(cf_bin), "tunnel", "--url", f"http://localhost:{PORT}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True
        )

        for line in proc.stdout:
            m = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", line)
            if m:
                PUBLIC_MOBILE_URL = m.group(0)
                print(f"\n[📱 MOBILE CLOUD URL ACTIVE]: {PUBLIC_MOBILE_URL}\n")

                # Telegram broadcast disabled by default; only send if explicit --notify flag is passed
                if "--notify" in sys.argv and TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
                    try:
                        import requests
                        tg_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
                        msg = (
                            f"📱 *HORIZON ARCHIVE - MOBILE DASHBOARD READY!*\n\n"
                            f"👉 *Open on Phone:* {PUBLIC_MOBILE_URL}\n"
                            f"🏠 *Home Wi-Fi Link:* http://{LOCAL_WIFI_IP}:{PORT}"
                        )
                        requests.post(tg_url, json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "Markdown"}, timeout=10)
                        print("[✓] Sent live mobile link to your Telegram app!")
                    except Exception as te:
                        print(f"[WARN] Telegram mobile notification error: {te}")
                break
    except Exception as e:
        print(f"[WARN] Cloudflare tunnel background error: {e}")

class DashboardHandler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        # Override to serve output files correctly
        parsed = urllib.parse.urlparse(path)
        clean_path = parsed.path.lstrip("/")

        if clean_path.startswith("output/"):
            return str(PROJECT_ROOT / clean_path)
        elif clean_path == "" or clean_path == "index.html":
            return str(PROJECT_ROOT / "dashboard" / "index.html")
        else:
            return str(PROJECT_ROOT / "dashboard" / clean_path)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/api/data":
            try:
                # Read from local_db
                local_data = db._read_local()
                videos = local_data.get("videos", [])
                settings = local_data.get("settings", {})

                # Prepare stats
                total = len(videos)
                shorts = sum(1 for v in videos if v.get("video_type") == "short")
                longs = sum(1 for v in videos if v.get("video_type") == "long")
                pending = sum(1 for v in videos if v.get("review_status") == "pending_review")
                published = sum(1 for v in videos if v.get("review_status") == "published")

                # Enrich video records with web-accessible URLs
                enriched_videos = []
                for v in reversed(videos):
                    v_copy = dict(v)
                    storage_path = v.get("storage_path", "")
                    if storage_path:
                        fname = Path(storage_path).name
                        v_copy["web_video_url"] = f"/output/{fname}"
                    thumb_path = v.get("thumbnail_path", "")
                    if thumb_path:
                        tfname = Path(thumb_path).name
                        v_copy["web_thumb_url"] = f"/output/{tfname}"
                    enriched_videos.append(v_copy)

                response_payload = {
                    "settings": settings,
                    "mobile_url": PUBLIC_MOBILE_URL,
                    "local_wifi_url": f"http://{LOCAL_WIFI_IP}:{PORT}",
                    "stats": {
                        "total": total,
                        "shorts": shorts,
                        "longs": longs,
                        "pending": pending,
                        "published": published
                    },
                    "channels": {
                        "youtube": {
                            "name": "Horizon Archive",
                            "handle": YOUTUBE_HANDLE,
                            "status": "connected",
                            "badge": "Active"
                        },
                        "facebook": {
                            "name": "Horizon Archive",
                            "page_id": FB_PAGE_ID,
                            "status": "connected",
                            "badge": "Active"
                        },
                        "tiktok": {
                            "name": "Horizon Archive",
                            "handle": "@horizonarchivehq",
                            "status": "connected",
                            "badge": "Active"
                        }
                    },
                    "videos": enriched_videos,
                    "activity_logs": local_data.get("activity_logs", [])
                }

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps(response_payload).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        elif parsed.path == "/" or parsed.path == "/index.html":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.end_headers()
            with open(PROJECT_ROOT / "dashboard" / "index.html", "rb") as f:
                self.wfile.write(f.read())
            return

        # Serve static assets / video files with proper range support
        super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        content_len = int(self.headers.get("Content-Length", 0))
        post_body = self.rfile.read(content_len).decode("utf-8") if content_len > 0 else "{}"
        try:
            body = json.loads(post_body)
        except Exception:
            body = {}

        if parsed.path == "/api/publish":
            video_id = body.get("video_id")
            platform = body.get("platform", "all")

            local_data = db._read_local()
            videos = local_data.get("videos", [])
            target = next((v for v in videos if v.get("id") == video_id), None)

            if not target:
                self._send_json({"error": "Video not found"}, 404)
                return

            v_path = target.get("storage_path")
            if not (v_path and os.path.exists(v_path)):
                self._send_json({"error": f"Video file not found at {v_path}"}, 400)
                return

            title = target.get("title", "Horizon Archive Documentary")
            meta = target.get("metadata", {})
            yt_meta = meta.get("youtube", {})
            desc = yt_meta.get("description", title)
            tags = yt_meta.get("tags", ["documentary", "science"])
            thumb = target.get("thumbnail_path")
            is_shorts = (target.get("video_type") == "short")

            # Run publishing
            if platform == "all":
                res = publisher.publish_all(
                    video_path=v_path,
                    title=title,
                    description=desc,
                    tags=tags,
                    thumbnail_path=thumb,
                    is_shorts=is_shorts
                )
            elif platform == "youtube":
                res = {"youtube": publisher.publish_to_youtube(v_path, title, desc, tags, thumb, is_shorts)}
            elif platform == "facebook":
                res = {"facebook": publisher.publish_to_facebook(v_path, title, desc, is_shorts)}
            elif platform == "tiktok":
                res = {"tiktok": publisher.publish_to_tiktok(v_path, title, is_shorts)}
            else:
                res = {}

            # Update statuses
            target["review_status"] = "published"
            if "youtube" in res and res["youtube"].get("status") == "success":
                target["yt_status"] = "posted"
                target["yt_video_id"] = res["youtube"].get("video_id")
            if "facebook" in res and res["facebook"].get("status") == "success":
                target["fb_status"] = "posted"
                target["fb_video_id"] = res["facebook"].get("video_id")
            if "tiktok" in res and res["tiktok"].get("status") == "success":
                target["tt_status"] = "posted"
                target["tt_publish_id"] = res["tiktok"].get("publish_id")

            db._write_local(local_data)
            self._send_json({"success": True, "results": res})
            return

        elif parsed.path == "/api/trigger":
            mode = body.get("mode", "short")
            topic = body.get("topic", "")

            cmd = [sys.executable, str(PROJECT_ROOT / "run_engine.py"), "--mode", mode]
            if topic:
                cmd.extend(["--topic", topic])

            def run_bg():
                subprocess.run(cmd, cwd=str(PROJECT_ROOT))

            t = threading.Thread(target=run_bg, daemon=True)
            t.start()
            self._send_json({"success": True, "message": f"Generation for {mode} started!"})
            return

        elif parsed.path == "/api/mode":
            mode = body.get("mode", "review")
            local_data = db._read_local()
            local_data.setdefault("settings", {})["master_mode"] = mode
            db._write_local(local_data)
            self._send_json({"success": True, "mode": mode})
            return

        self._send_json({"error": "Endpoint not found"}, 404)

    def _send_json(self, data: dict, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))

    def log_message(self, format, *args):
        # Quiet logger for smooth dashboard operation
        return

def run_server():
    # Start Cloudflare mobile tunnel in background
    threading.Thread(target=start_mobile_tunnel, daemon=True).start()

    server = HTTPServer(("0.0.0.0", PORT), DashboardHandler)
    print(f"\n=======================================================")
    print(f"🌟 HORIZON ARCHIVE - ADMIN DASHBOARD LIVE!")
    print(f"=======================================================")
    print(f"▶ Local URL:      http://localhost:{PORT}")
    print(f"▶ Home Wi-Fi URL: http://{LOCAL_WIFI_IP}:{PORT}")
    print(f"=======================================================\n")
    server.serve_forever()

if __name__ == "__main__":
    run_server()
