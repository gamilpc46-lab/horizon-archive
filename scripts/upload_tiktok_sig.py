import urllib.request
import json
import os
import base64
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Read downloaded file
sig_path = Path(r"C:\Users\Khalid Mama\Downloads\tiktokqFWEKxgIfQxBAhwscgMmoztmDVPwtwNH.txt")
with open(sig_path, "rb") as f:
    content_bytes = f.read()

# Load GITHUB_TOKEN
token = ""
with open(PROJECT_ROOT / ".env", "r", encoding="utf-8") as f:
    for line in f:
        if line.startswith("GITHUB_TOKEN="):
            token = line.strip().split("=", 1)[1].strip().strip("'\"")

headers = {
    "Authorization": f"Bearer {token}",
    "User-Agent": "Horizon",
    "Accept": "application/vnd.github.v3+json"
}

# Upload both filenames to horizon-site
filenames = [
    "tiktokqFWEKxgIfQxBAhwscgMmoztmDVPwtwNH.txt",
    "tiktok-developers-site-verification.txt"
]

for fname in filenames:
    url_file = f"https://api.github.com/repos/masoncarter4816-ctrl/horizon-site/contents/{fname}"
    sha = None
    try:
        req_chk = urllib.request.Request(url_file, headers=headers)
        with urllib.request.urlopen(req_chk) as resp_chk:
            sha = json.loads(resp_chk.read().decode()).get("sha")
    except Exception:
        pass
    
    body = {
        "message": f"add {fname}",
        "content": base64.b64encode(content_bytes).decode("ascii")
    }
    if sha:
        body["sha"] = sha
    
    req_put = urllib.request.Request(url_file, data=json.dumps(body).encode(), headers=headers, method="PUT")
    with urllib.request.urlopen(req_put) as r_put:
        print(f"[✓] Uploaded {fname} to horizon-site!")

print("Upload complete!")
