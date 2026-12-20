"""
Horizon Archive - Telegram Bot Listener for /chack and /check
Listens for commands and replies instantly with the 14-channel live status report.
"""

import os
import time
import requests
from dotenv import load_dotenv
from scripts.live_status_checker import generate_live_status_report

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"


def send_message(chat_id: int, text: str, reply_to_id: int = None):
    url = f"{TELEGRAM_API}/sendMessage"
    payload = {"chat_id": chat_id, "text": text}
    if reply_to_id:
        payload["reply_to_message_id"] = reply_to_id
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"[WARN] Error sending telegram message: {e}")


def run_bot_polling():
    if not BOT_TOKEN:
        print("[ERROR] TELEGRAM_BOT_TOKEN is missing in .env")
        return

    print("[*] Horizon Archive Telegram Status Bot started.")
    print("[*] Listening for /chack, /check, /status commands...")

    # Clear webhook if any so getUpdates works cleanly
    try:
        requests.get(f"{TELEGRAM_API}/deleteWebhook", timeout=10)
    except Exception:
        pass

    offset = None
    while True:
        try:
            params = {"timeout": 25}
            if offset:
                params["offset"] = offset

            res = requests.get(f"{TELEGRAM_API}/getUpdates", params=params, timeout=30).json()
            if not res.get("ok"):
                time.sleep(3)
                continue

            for update in res.get("result", []):
                offset = update["update_id"] + 1
                msg = update.get("message")
                if not msg:
                    continue

                text = (msg.get("text") or "").strip().lower()
                chat_id = msg["chat"]["id"]
                msg_id = msg["message_id"]

                if text in ["/chack", "/check", "/status", "chack", "check"]:
                    print(f"[*] Received command '{text}' from chat {chat_id}. Generating report...")
                    # Send a quick acknowledgment
                    send_message(chat_id, "⏳ Fetching live stats across all 14 channels (7 YouTube + 7 Facebook)...", reply_to_id=msg_id)
                    
                    report = generate_live_status_report()
                    send_message(chat_id, report)
                    print(f"[✓] Live report sent to chat {chat_id}!")

        except requests.exceptions.RequestException:
            time.sleep(2)
        except Exception as e:
            print(f"[WARN] Polling exception: {e}")
            time.sleep(2)


if __name__ == "__main__":
    run_bot_polling()
