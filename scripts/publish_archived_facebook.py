import os
import sys
from pathlib import Path

# Ensure project root is in sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import io
import glob
import zipfile
import requests
import urllib.request
import urllib.parse
from engine.publisher import publisher

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
GH_TOKEN = os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN")
GH_REPO = os.getenv("GITHUB_REPOSITORY", "masoncarter4816-ctrl/horizon-archive")

def send_telegram(msg: str):
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("[WARN] Telegram credentials missing.")
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        data = urllib.parse.urlencode({"chat_id": TELEGRAM_CHAT_ID, "text": msg, "disable_web_page_preview": "true"}).encode()
        req = urllib.request.Request(url, data=data)
        urllib.request.urlopen(req, timeout=15)
        print("[✓] Telegram notification delivered.")
    except Exception as e:
        print(f"[WARN] Failed sending Telegram: {e}")

def ensure_artifacts(run_id: str = "46061729449"):
    os.makedirs("output", exist_ok=True)
    mp4s = glob.glob("output/*.mp4")
    if mp4s:
        print(f"[*] Found {len(mp4s)} existing MP4s in output/")
        return

    print(f"[*] Downloading archived videos from GitHub run {run_id}...")
    headers = {"Authorization": f"token {GH_TOKEN}", "Accept": "application/vnd.github.v3+json"}
    r = requests.get(f"https://api.github.com/repos/{GH_REPO}/actions/runs/{run_id}/artifacts", headers=headers, timeout=20).json()
    artifacts = r.get("artifacts", [])
    if not artifacts:
        raise Exception(f"No artifacts found in run {run_id}")

    art = artifacts[0]
    art_id = art["id"]
    print(f"[*] Downloading artifact ID {art_id} ({art['size_in_bytes'] / (1024*1024):.1f} MB)...")

    # Download zip stream
    res = requests.get(f"https://api.github.com/repos/{GH_REPO}/actions/artifacts/{art_id}/zip", headers=headers, timeout=300)
    if res.status_code != 200:
        raise Exception(f"Failed downloading zip: HTTP {res.status_code} {res.text[:200]}")

    print("[*] Extracting videos...")
    with zipfile.ZipFile(io.BytesIO(res.content)) as z:
        z.extractall("output")
    print(f"[✓] Extracted: {os.listdir('output')}")

def main():
    print("[*] Starting Facebook Resumable Publisher for Archived Mega Documentary...")
    run_id = os.getenv("ARTIFACT_RUN_ID", "46061729449")
    ensure_artifacts(run_id)

    output_files = glob.glob("output/*.mp4")
    print(f"[*] Ready to upload {len(output_files)} MP4s from output/: {output_files}")

    title = "The Galaxy That Existed Before Time Allowed"
    description = (
        "In the deep cosmos lies ZF-UDS-7329 — a massive, dead galaxy that formed billions of years "
        "before standard cosmological models predicted it was possible. Discover the cosmic anomaly "
        "that challenges everything we understand about the early universe.\n\n"
        "#space #science #astronomy #documentary #universe #horizonarchive"
    )

    results = {}
    langs = ["en", "es", "de", "fr", "pt", "ja", "ko"]

    for lang in langs:
        target_file = None
        for f in output_files:
            fname = Path(f).name.lower()
            if lang == "en":
                if not any(f"_{l}." in fname for l in ["es", "de", "fr", "pt", "ja", "ko"]):
                    target_file = f
                    break
            else:
                if f"_{lang}." in fname:
                    target_file = f
                    break

        if not target_file:
            print(f"[WARN] No MP4 found for language '{lang}'. Skipping.")
            results[lang] = {"status": "failed", "error": "Video file not found in output"}
            continue

        size_mb = os.path.getsize(target_file) / (1024*1024)
        print(f"[*] Uploading {lang.upper()} -> {target_file} ({size_mb:.1f} MB) via Resumable API...")
        res = publisher.publish_to_facebook(
            video_path=target_file,
            title=title,
            description=description,
            is_shorts=False,
            lang=lang,
        )
        print(f"[✓] Result {lang.upper()}: {res}")
        results[lang] = res

    # Build Telegram Summary
    lines = [
        "🎬 MEGA DOCUMENTARY — FACEBOOK LIVE UPDATE!",
        "✨ 7 Facebook Pages Published via Resumable Cloud Engine!\n",
        f"📌 Title: {title}",
        "⏱ Duration: ~35 mins (Full 16:9 1080p)\n",
    ]

    for lang in langs:
        r = results.get(lang, {})
        status = r.get("status")
        link = r.get("link", r.get("error", "Unknown"))
        if status == "success":
            lines.append(f"🔵 [{lang.upper()}] Facebook:\n{link}\n")
        else:
            lines.append(f"❌ [{lang.upper()}] Facebook Failed:\n{link}\n")

    lines.append("🌟 Horizon Archive 100% Autonomous Factory")
    msg = "\n".join(lines)
    print("\n" + msg)
    send_telegram(msg)

if __name__ == "__main__":
    main()
