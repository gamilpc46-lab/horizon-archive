import urllib.request
import json
import os
import base64
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
dotenv_path = PROJECT_ROOT / ".env"
if dotenv_path.exists():
    with open(dotenv_path, "r", encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ[k.strip()] = v.strip().strip("'\"")

token = os.getenv("GITHUB_TOKEN")
headers = {
    "Authorization": f"Bearer {token}",
    "User-Agent": "Horizon",
    "Accept": "application/vnd.github.v3+json"
}

# 1. Create public repo horizon-site if not exists
url_create = "https://api.github.com/user/repos"
payload = {
    "name": "horizon-site",
    "description": "Official legal terms and verification for Horizon Archive",
    "private": False,
    "auto_init": True
}
try:
    req = urllib.request.Request(url_create, data=json.dumps(payload).encode(), headers=headers)
    with urllib.request.urlopen(req) as resp:
        print("[✓] Created public repo horizon-site!")
except Exception as e:
    print("[*] Repo creation note:", e)

# 2. Put index.html, privacy.html, terms.html into horizon-site
with open(PROJECT_ROOT / "docs" / "privacy.html", "r", encoding="utf-8") as f:
    privacy_content = f.read()
with open(PROJECT_ROOT / "docs" / "terms.html", "r", encoding="utf-8") as f:
    terms_content = f.read()

index_html = """<!DOCTYPE html>
<html>
<head><title>Horizon Archive</title></head>
<body style="font-family:sans-serif; text-align:center; padding:50px;">
<h1>Horizon Archive</h1>
<p>Official educational space & ocean science documentary platform.</p>
<p><a href="privacy.html">Privacy Policy</a> | <a href="terms.html">Terms of Service</a></p>
</body>
</html>"""

files = {
    "index.html": index_html,
    "privacy.html": privacy_content,
    "terms.html": terms_content
}

for fname, content in files.items():
    url_file = f"https://api.github.com/repos/masoncarter4816-ctrl/horizon-site/contents/{fname}"
    sha = None
    try:
        req_chk = urllib.request.Request(url_file, headers=headers)
        with urllib.request.urlopen(req_chk) as resp_chk:
            sha = json.loads(resp_chk.read().decode()).get("sha")
    except Exception:
        pass
    
    body = {
        "message": f"update {fname}",
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii")
    }
    if sha:
        body["sha"] = sha
    
    req_put = urllib.request.Request(url_file, data=json.dumps(body).encode(), headers=headers, method="PUT")
    with urllib.request.urlopen(req_put) as r_put:
        print(f"[✓] Committed {fname} to horizon-site!")

# 3. Enable GitHub Pages on main branch
url_pages = "https://api.github.com/repos/masoncarter4816-ctrl/horizon-site/pages"
pages_body = {"source": {"branch": "main", "path": "/"}}
try:
    req_pg = urllib.request.Request(url_pages, data=json.dumps(pages_body).encode(), headers=headers)
    with urllib.request.urlopen(req_pg) as r_pg:
        data_pg = json.loads(r_pg.read().decode())
        print("[✓] GitHub Pages enabled successfully:", data_pg.get("html_url"))
except Exception as pe:
    print("[*] Pages enable status:", pe)
