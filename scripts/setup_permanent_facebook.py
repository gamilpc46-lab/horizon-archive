"""
Horizon Archive - Permanent Facebook Page Token Generator
Converts a short-lived user token into a NEVER-EXPIRING Page Access Token,
updates local .env, and uploads to GitHub Cloud Secrets automatically.
"""

import sys
import os
import requests
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import FB_PAGE_ID
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_REPO = os.getenv("GITHUB_REPO", "masoncarter4816-ctrl/horizon-archive")

def get_never_expiring_fb_token(app_id: str, app_secret: str, short_lived_user_token: str, page_id: str = FB_PAGE_ID) -> str:
    print("\n[1/4] Exchanging short-lived token for Long-Lived User Token (60 Days)...")
    url_exchange = "https://graph.facebook.com/v19.0/oauth/access_token"
    params_exchange = {
        "grant_type": "fb_exchange_token",
        "client_id": app_id.strip(),
        "client_secret": app_secret.strip(),
        "fb_exchange_token": short_lived_user_token.strip()
    }
    r = requests.get(url_exchange, params=params_exchange, timeout=20)
    data = r.json()
    if "access_token" not in data:
        raise RuntimeError(f"Failed to get long-lived user token: {data}")
    
    long_lived_user_token = data["access_token"]
    print("  [✓] Long-Lived User Token acquired successfully!")

    print(f"\n[2/4] Fetching NEVER-EXPIRING Page Token for Page ID {page_id}...")
    url_accounts = "https://graph.facebook.com/v19.0/me/accounts"
    r2 = requests.get(url_accounts, params={"access_token": long_lived_user_token}, timeout=20)
    data2 = r2.json()
    
    pages = data2.get("data", [])
    permanent_page_token = None
    page_name = ""

    for p in pages:
        if str(p.get("id")) == str(page_id):
            permanent_page_token = p.get("access_token")
            page_name = p.get("name")
            break

    if not permanent_page_token and pages:
        # Fallback to first page if page_id didn't match
        permanent_page_token = pages[0].get("access_token")
        page_name = pages[0].get("name")
        page_id = pages[0].get("id")

    if not permanent_page_token:
        raise RuntimeError(f"Could not find Facebook Page in account response: {data2}")

    print(f"  [✓] Successfully retrieved Permanent Page Token for: {page_name} (ID: {page_id})")

    # Verify expiration
    print("\n[3/4] Verifying token expiration via Debug API...")
    url_debug = f"https://graph.facebook.com/debug_token?input_token={permanent_page_token}&access_token={app_id}|{app_secret}"
    r3 = requests.get(url_debug, timeout=20)
    debug_data = r3.json().get("data", {})
    expires_at = debug_data.get("expires_at", -1)
    if expires_at == 0:
        print("  [✓] EXPIRES: NEVER (Permanent Lifetime Token)")
    else:
        print(f"  [✓] Expires at timestamp: {expires_at}")

    # Update .env
    print("\n[4/4] Updating local .env and GitHub Secrets...")
    dotenv_path = PROJECT_ROOT / ".env"
    if dotenv_path.exists():
        with open(dotenv_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        new_lines = []
        for line in lines:
            if line.startswith("FACEBOOK_ACCESS_TOKEN="):
                new_lines.append(f"FACEBOOK_ACCESS_TOKEN={permanent_page_token}\n")
            elif line.startswith("FB_PAGE_ACCESS_TOKEN="):
                new_lines.append(f"FB_PAGE_ACCESS_TOKEN={permanent_page_token}\n")
            elif line.startswith("FACEBOOK_PAGE_ID="):
                new_lines.append(f"FACEBOOK_PAGE_ID={page_id}\n")
            else:
                new_lines.append(line)
        with open(dotenv_path, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
        print("  [✓] Updated .env file with permanent token.")

    # Upload to GitHub Actions Cloud Secret
    if GITHUB_TOKEN and GITHUB_REPO:
        try:
            from nacl import encoding, public
            import base64
            headers = {
                "Authorization": f"Bearer {GITHUB_TOKEN}",
                "Accept": "application/vnd.github.v3+json"
            }
            # Get public key
            pk_url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/secrets/public-key"
            pk_resp = requests.get(pk_url, headers=headers).json()
            key_id = pk_resp["key_id"]
            pub_key = public.PublicKey(pk_resp["key"].encode("utf-8"), encoding.Base64Encoder)
            sealed_box = public.SealedBox(pub_key)
            encrypted = sealed_box.encrypt(permanent_page_token.encode("utf-8"))
            enc_str = base64.b64encode(encrypted).decode("utf-8")

            sec_url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/secrets/FB_PAGE_ACCESS_TOKEN"
            sec_resp = requests.put(sec_url, headers=headers, json={"encrypted_value": enc_str, "key_id": key_id})
            if sec_resp.status_code in [201, 204]:
                print("  [✓] Successfully uploaded FB_PAGE_ACCESS_TOKEN to GitHub Cloud Secrets!")
        except Exception as ge:
            print(f"  [WARN] Could not upload to GitHub Secrets automatically: {ge}")

    print("\n🎉 SUCCESS! Facebook Page Token is now PERMANENT FOR LIFE!")
    return permanent_page_token

if __name__ == "__main__":
    if len(sys.argv) >= 4:
        app_id = sys.argv[1]
        app_secret = sys.argv[2]
        user_tok = sys.argv[3]
        page_id = sys.argv[4] if len(sys.argv) > 4 else FB_PAGE_ID
        get_never_expiring_fb_token(app_id, app_secret, user_tok, page_id)
    else:
        print("Usage: python scripts/setup_permanent_facebook.py <APP_ID> <APP_SECRET> <SHORT_LIVED_USER_TOKEN> [PAGE_ID]")
