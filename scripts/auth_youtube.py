"""
Horizon Archive - YouTube OAuth2 Lifetime Refresh Token Generator
Automates Google Cloud OAuth2 flow to capture a permanent refresh_token for YouTube Data API v3.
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
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl"
]

auth_code = None

class OAuthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        global auth_code
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        if "code" in params:
            auth_code = params["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"""
            <html><body style="font-family:sans-serif; text-align:center; padding:50px; background:#0f172a; color:#f8fafc;">
                <h1 style="color:#10b981;">&#10004; YouTube Authentication Successful!</h1>
                <p>You can close this tab and return to the terminal. Horizon Archive is now connected.</p>
            </body></html>
            """)
        else:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b"Failed to capture authorization code.")

    def log_message(self, format, *args):
        return  # Suppress server logs

def get_refresh_token(client_id: str, client_secret: str, port: int = 8085):
    global auth_code
    redirect_uri = f"http://localhost:{port}"

    scope_str = " ".join(SCOPES)
    auth_url = (
        "https://accounts.google.com/o/oauth2/v2/auth?"
        + urllib.parse.urlencode({
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope_str,
            "access_type": "offline",
            "prompt": "consent"
        })
    )

    print("\n" + "=" * 60)
    print("🎥 HORIZON ARCHIVE - YOUTUBE AUTHENTICATION")
    print("=" * 60)
    print("\nPlease open the following URL in your browser to sign in:")
    print("-" * 60)
    print(auth_url)
    print("-" * 60)

    # Try opening browser automatically
    try:
        import webbrowser
        webbrowser.open(auth_url)
    except Exception:
        pass

    server = HTTPServer(("localhost", port), OAuthHandler)
    print(f"\nWaiting for authorization on localhost:{port} (or press Ctrl+C to cancel)...")
    while not auth_code:
        server.handle_request()

    server.server_close()
    print("[✓] Authorization code received! Exchanging for lifetime refresh token...")

    token_url = "https://oauth2.googleapis.com/token"
    data = urllib.parse.urlencode({
        "code": auth_code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code"
    }).encode("utf-8")

    req = urllib.request.Request(token_url, data=data)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            tokens = json.loads(resp.read().decode("utf-8"))
            refresh_token = tokens.get("refresh_token")
            access_token = tokens.get("access_token")

            if not refresh_token:
                print("[ERROR] No refresh token returned. Did you already authorize? Try revoking access or passing prompt=consent.")
                return None

            print("\n🎉 SUCCESS! Permanent Refresh Token captured!")
            print(f"Refresh Token: {refresh_token[:15]}... (saved)")

            # Save to local .env
            dotenv_path = os.path.join(os.getcwd(), ".env")
            with open(dotenv_path, "a", encoding="utf-8") as f:
                f.write(f"\nYOUTUBE_CLIENT_ID={client_id}\n")
                f.write(f"YOUTUBE_CLIENT_SECRET={client_secret}\n")
                f.write(f"YOUTUBE_REFRESH_TOKEN={refresh_token}\n")

            # Upload to GitHub Actions Secrets
            gh_token = os.environ.get("GITHUB_TOKEN")
            gh_repo = os.environ.get("GITHUB_REPO", "masoncarter4816-ctrl/horizon-archive")
            if gh_token:
                try:
                    from nacl import encoding, public
                    headers = {"Authorization": f"token {gh_token}", "Accept": "application/vnd.github.v3+json"}
                    pk_res = requests.get(f"https://api.github.com/repos/{gh_repo}/actions/secrets/public-key", headers=headers).json()
                    key_id = pk_res["key_id"]
                    pub_key = public.PublicKey(pk_res["key"].encode("utf-8"), encoding.Base64Encoder())

                    for s_name, val in [("YOUTUBE_CLIENT_ID", client_id), ("YOUTUBE_CLIENT_SECRET", client_secret), ("YOUTUBE_REFRESH_TOKEN", refresh_token)]:
                        box = public.SealedBox(pub_key)
                        enc = base64.b64encode(box.encrypt(val.encode("utf-8"))).decode("utf-8")
                        requests.put(f"https://api.github.com/repos/{gh_repo}/actions/secrets/{s_name}", headers=headers, json={"encrypted_value": enc, "key_id": key_id})
                    print("[✓] YouTube credentials automatically saved to GitHub Actions Cloud Secrets!")
                except Exception as ghe:
                    print(f"[WARN] Could not update GitHub Secrets automatically: {ghe}")

            return refresh_token

    except urllib.error.HTTPError as he:
        err_body = he.read().decode("utf-8") if he.fp else ""
        print(f"[ERROR] Failed token exchange (HTTP {he.code}): {err_body}")
        return None
    except Exception as e:
        print(f"[ERROR] Failed token exchange: {e}")
        return None

if __name__ == "__main__":
    cid = sys.argv[1] if len(sys.argv) > 1 else input("Enter YouTube Client ID: ").strip()
    csec = sys.argv[2] if len(sys.argv) > 2 else input("Enter YouTube Client Secret: ").strip()
    get_refresh_token(cid, csec)
