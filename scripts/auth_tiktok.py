"""
Horizon Archive - TikTok OAuth2 Content Posting API Token Generator
Automates TikTok Developer OAuth2 flow to capture access and refresh tokens.
Supports both local redirect server and manual browser redirect paste.
"""

import os
import sys
import json
import base64
import urllib.parse
import urllib.request
from http.server import HTTPServer, BaseHTTPRequestHandler
import requests
import dotenv

dotenv.load_dotenv()

SCOPES = [
    "user.info.basic",
    "video.upload",
    "video.publish"
]

DEFAULT_REDIRECT_URI = "https://github.com/masoncarter4816-ctrl/horizon-archive"

def generate_auth_url(client_key: str, redirect_uri: str = DEFAULT_REDIRECT_URI) -> str:
    scope_str = ",".join(SCOPES)
    params = {
        "client_key": client_key,
        "scope": scope_str,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "state": "horizon_tiktok_state"
    }
    return "https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode(params)

def exchange_code_for_tokens(client_key: str, client_secret: str, code: str, redirect_uri: str = DEFAULT_REDIRECT_URI):
    token_url = "https://open.tiktokapis.com/v2/oauth/token/"
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    data = urllib.parse.urlencode({
        "client_key": client_key,
        "client_secret": client_secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri
    }).encode("utf-8")

    req = urllib.request.Request(token_url, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            token_data = body.get("data", body)
            access_token = token_data.get("access_token")
            refresh_token = token_data.get("refresh_token")
            open_id = token_data.get("open_id")

            if not access_token:
                print(f"[ERROR] Failed token exchange: {body}")
                return None

            print("\n" + "=" * 60)
            print("🎉 SUCCESS! TikTok tokens captured successfully!")
            print("=" * 60)
            print(f"Access Token: {access_token[:15]}...")
            print(f"Refresh Token: {refresh_token[:15]}...")

            # Save to local .env
            dotenv_path = os.path.join(os.getcwd(), ".env")
            with open(dotenv_path, "a", encoding="utf-8") as f:
                f.write(f"\nTIKTOK_CLIENT_KEY={client_key}\n")
                f.write(f"TIKTOK_CLIENT_SECRET={client_secret}\n")
                f.write(f"TIKTOK_ACCESS_TOKEN={access_token}\n")
                f.write(f"TIKTOK_REFRESH_TOKEN={refresh_token}\n")
            print("[✓] Saved to local .env file")

            # Upload to GitHub Actions Secrets
            gh_token = os.environ.get("GITHUB_TOKEN")
            gh_repo = os.environ.get("GITHUB_REPO", "masoncarter4816-ctrl/horizon-archive")
            if gh_token:
                try:
                    from nacl import encoding, public
                    gh_headers = {"Authorization": f"token {gh_token}", "Accept": "application/vnd.github.v3+json"}
                    pk_res = requests.get(f"https://api.github.com/repos/{gh_repo}/actions/secrets/public-key", headers=gh_headers).json()
                    key_id = pk_res["key_id"]
                    pub_key = public.PublicKey(pk_res["key"].encode("utf-8"), encoding.Base64Encoder())

                    for s_name, val in [
                        ("TIKTOK_CLIENT_KEY", client_key),
                        ("TIKTOK_CLIENT_SECRET", client_secret),
                        ("TIKTOK_ACCESS_TOKEN", access_token),
                        ("TIKTOK_REFRESH_TOKEN", refresh_token)
                    ]:
                        box = public.SealedBox(pub_key)
                        enc = base64.b64encode(box.encrypt(val.encode("utf-8"))).decode("utf-8")
                        requests.put(f"https://api.github.com/repos/{gh_repo}/actions/secrets/{s_name}", headers=gh_headers, json={"encrypted_value": enc, "key_id": key_id})
                    print("[✓] TikTok credentials automatically saved to GitHub Actions Cloud Secrets!")
                except Exception as ghe:
                    print(f"[WARN] Could not update GitHub Secrets automatically: {ghe}")

            return access_token

    except urllib.error.HTTPError as he:
        err_body = he.read().decode("utf-8") if he.fp else ""
        print(f"[ERROR] Failed token exchange (HTTP {he.code}): {err_body}")
        return None
    except Exception as e:
        print(f"[ERROR] Failed token exchange: {e}")
        return None

if __name__ == "__main__":
    ckey = sys.argv[1] if len(sys.argv) > 1 else "sbaw5qtpb8qt4azvx3"
    csec = sys.argv[2] if len(sys.argv) > 2 else "x96E9h1ODpJUXTqW7lvFg64J8gCGJUJz"
    r_uri = sys.argv[3] if len(sys.argv) > 3 else DEFAULT_REDIRECT_URI

    auth_url = generate_auth_url(ckey, r_uri)
    print("\n" + "=" * 60)
    print("🎵 HORIZON ARCHIVE - TIKTOK AUTHENTICATION")
    print("=" * 60)
    print("\nPlease open the following URL in your browser to authorize:")
    print("-" * 60)
    print(auth_url)
    print("-" * 60)

    try:
        import webbrowser
        webbrowser.open(auth_url)
    except Exception:
        pass

    user_input = input("\nAfter authorizing, copy the full URL from your browser address bar and paste it here: ").strip()
    code = user_input
    if "code=" in user_input:
        parsed = urllib.parse.urlparse(user_input)
        params = urllib.parse.parse_qs(parsed.query)
        code = params.get("code", [user_input])[0]

    if code:
        print(f"\n[✓] Extracted authorization code: {code[:15]}...")
        exchange_code_for_tokens(ckey, csec, code, r_uri)
    else:
        print("[ERROR] No code provided.")
