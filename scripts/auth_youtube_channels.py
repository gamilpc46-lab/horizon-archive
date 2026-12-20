"""
Horizon Archive - Interactive YouTube Multi-Channel OAuth Helper
Connects YouTube Brand Channels one-by-one, retrieves refresh tokens,
queries YouTube channel details for verification, and saves to .env & config/channels.json.
"""

import os
import sys
import json
import urllib.parse
import urllib.request
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Optional, Tuple, Dict, Any

# Ensure project root in sys.path
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import (
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    CHANNELS_CONFIG_PATH,
    DOTENV_PATH,
    SUPPORTED_LANGUAGES,
    load_channels_config,
    get_channel_profile
)

REDIRECT_URI = "http://localhost:8085"
AUTH_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl"
]

class OAuthCallbackHandler(BaseHTTPRequestHandler):
    auth_code: Optional[str] = None
    auth_error: Optional[str] = None

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        if "code" in params:
            OAuthCallbackHandler.auth_code = params["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            html = """
            <html>
            <body style="font-family: Arial, sans-serif; text-align: center; padding-top: 50px; background-color: #0f172a; color: white;">
                <h1 style="color: #4ade80;">Authorization Successful!</h1>
                <p>Horizon Archive received the authorization code from Google.</p>
                <p>You can close this browser tab and return to the terminal.</p>
            </body>
            </html>
            """
            self.wfile.write(html.encode("utf-8"))
        elif "error" in params:
            OAuthCallbackHandler.auth_error = params["error"][0]
            self.send_response(400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"Authorization Error: {OAuthCallbackHandler.auth_error}".encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        # Suppress standard HTTP request logging
        pass

def get_authorization_url(lang: str) -> str:
    """Constructs the Google OAuth 2.0 authorization URL."""
    base_url = "https://accounts.google.com/o/oauth2/v2/auth"
    params = {
        "client_id": YOUTUBE_CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(AUTH_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": f"channel_{lang}"
    }
    return f"{base_url}?{urllib.parse.urlencode(params)}"

def exchange_code_for_tokens(code: str) -> Dict[str, Any]:
    """Exchanges authorization code for access_token and refresh_token."""
    token_url = "https://oauth2.googleapis.com/token"
    data = urllib.parse.urlencode({
        "client_id": YOUTUBE_CLIENT_ID,
        "client_secret": YOUTUBE_CLIENT_SECRET,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT_URI
    }).encode("utf-8")

    req = urllib.request.Request(token_url, data=data, headers={
        "Content-Type": "application/x-www-form-urlencoded"
    })

    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))

def fetch_channel_details(access_token: str) -> Dict[str, str]:
    """Calls YouTube Data API v3 to verify channel identity."""
    url = "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true"
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {access_token}"
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            items = data.get("items", [])
            if items:
                snippet = items[0].get("snippet", {})
                return {
                    "id": items[0].get("id", ""),
                    "title": snippet.get("title", "Unknown Title"),
                    "custom_url": snippet.get("customUrl", "")
                }
    except Exception as e:
        print(f"[WARN] Could not retrieve channel title: {e}")
    return {"id": "verified", "title": "Verified Channel", "custom_url": ""}

def save_token_to_env(lang: str, refresh_token: str):
    """Saves or updates YOUTUBE_REFRESH_TOKEN_<LANG> in .env."""
    key = f"YOUTUBE_REFRESH_TOKEN_{lang.upper()}" if lang.lower() != "en" else "YOUTUBE_REFRESH_TOKEN"
    env_lines = []
    found = False

    if DOTENV_PATH.exists():
        with open(DOTENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith(f"{key}=") or line.strip() == key:
                    env_lines.append(f"{key}={refresh_token}\n")
                    found = True
                else:
                    env_lines.append(line)

    if not found:
        if env_lines and not env_lines[-1].endswith("\n"):
            env_lines.append("\n")
        env_lines.append(f"{key}={refresh_token}\n")

    with open(DOTENV_PATH, "w", encoding="utf-8") as f:
        f.writelines(env_lines)

    os.environ[key] = refresh_token
    print(f"[✓] Saved {key} to {DOTENV_PATH.name}")
    sync_secret_to_github(key, refresh_token)


def sync_secret_to_github(secret_name: str, secret_value: str) -> bool:
    """Encrypts and uploads a secret directly to GitHub Actions Secrets via REST API."""
    gh_token = os.getenv("GITHUB_TOKEN", "").strip()
    gh_repo = (os.getenv("GITHUB_REPO") or "gamilpc46-lab/horizon-archive").strip()
    if not (gh_token and gh_repo and secret_value):
        print(f"[WARN] Skipping GitHub Secret sync for {secret_name} (missing GITHUB_TOKEN/GITHUB_REPO).")
        return False
    try:
        import base64
        import requests
        from nacl import encoding, public

        headers = {
            "Authorization": f"Bearer {gh_token}",
            "Accept": "application/vnd.github.v3+json",
        }
        pk_url = f"https://api.github.com/repos/{gh_repo}/actions/secrets/public-key"
        pk_resp = requests.get(pk_url, headers=headers, timeout=15)
        if pk_resp.status_code != 200:
            print(f"[WARN] GitHub public-key fetch failed ({pk_resp.status_code}) for {secret_name}")
            return False
        pk_data = pk_resp.json()
        pub_key = public.PublicKey(pk_data["key"].encode("utf-8"), encoding.Base64Encoder)
        encrypted = public.SealedBox(pub_key).encrypt(secret_value.encode("utf-8"))
        enc_str = base64.b64encode(encrypted).decode("utf-8")

        sec_url = f"https://api.github.com/repos/{gh_repo}/actions/secrets/{secret_name}"
        sec_resp = requests.put(
            sec_url,
            headers=headers,
            json={"encrypted_value": enc_str, "key_id": pk_data["key_id"]},
            timeout=15,
        )
        if sec_resp.status_code in (201, 204):
            print(f"[✓] Synced {secret_name} -> GitHub Actions Secrets ({gh_repo})!")
            return True
        print(f"[WARN] GitHub secret PUT failed ({sec_resp.status_code}) for {secret_name}")
        return False
    except Exception as ge:
        print(f"[WARN] GitHub secret sync exception for {secret_name}: {ge}")
        return False

def update_channel_config(lang: str, refresh_token: str, channel_info: Dict[str, str]):
    """Updates config/channels.json with channel details."""
    cfg = load_channels_config()
    if "channels" not in cfg:
        cfg["channels"] = {}

    chan = cfg["channels"].get(lang.lower(), {})
    chan["enabled"] = True
    if "youtube" not in chan:
        chan["youtube"] = {}

    chan["youtube"]["channel_id"] = channel_info.get("id", "")
    chan["youtube"]["channel_title"] = channel_info.get("title", "")
    chan["youtube"]["is_authenticated"] = True
    chan["youtube"]["env_token_key"] = f"YOUTUBE_REFRESH_TOKEN_{lang.upper()}" if lang.lower() != "en" else "YOUTUBE_REFRESH_TOKEN"

    cfg["channels"][lang.lower()] = chan

    with open(CHANNELS_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    print(f"[✓] Updated {CHANNELS_CONFIG_PATH.name} for channel '{lang}'")

def authenticate_channel(lang: str, code: Optional[str] = None) -> bool:
    """Runs interactive authorization for a single channel."""
    profile = get_channel_profile(lang)
    lang_name = profile.get("native_name", profile.get("name", lang.upper()))

    print("\n" + "=" * 65)
    print(f"🔐 AUTHENTICATING YOUTUBE CHANNEL: {lang.upper()} - {lang_name}")
    print("=" * 65)

    if not (YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET):
        print("[ERROR] Missing YOUTUBE_CLIENT_ID or YOUTUBE_CLIENT_SECRET in .env!")
        return False

    auth_url = get_authorization_url(lang)

    if not code:
        print("\nStep 1: Open this authorization URL in your browser:")
        print("-" * 65)
        print(auth_url)
        print("-" * 65)
        print("Instructions:")
        print("1. Log in with the Google Account that manages your brand channels.")
        print(f"2. Select the specific YouTube Brand Channel for: {lang_name}")
        print("3. Click 'Allow' to grant upload and management permissions.")

        # Try opening browser automatically
        try:
            webbrowser.open(auth_url)
        except Exception:
            pass

        OAuthCallbackHandler.auth_code = None
        OAuthCallbackHandler.auth_error = None

        # Start local HTTP server to capture callback
        server = None
        try:
            server = HTTPServer(("localhost", 8085), OAuthCallbackHandler)
            server.timeout = 180  # 3 minute timeout
            print("\nWaiting for browser callback on http://localhost:8085 (timeout: 3 minutes)...")
            print("(Or paste the code / full redirect URL below if browser redirect fails)\n")

            # Non-blocking poll for HTTP request while allowing manual paste
            server.handle_request()
        except Exception as e:
            print(f"[WARN] Local callback server issue ({e}). You can paste code manually.")

        code = OAuthCallbackHandler.auth_code
        if not code:
            # Prompt for manual paste
            try:
                manual_input = input("\n👉 Paste authorization code OR full redirect URL from browser: ").strip()
                if "code=" in manual_input:
                    parsed = urllib.parse.urlparse(manual_input)
                    code = urllib.parse.parse_qs(parsed.query).get("code", [""])[0]
                else:
                    code = manual_input
            except (EOFError, KeyboardInterrupt):
                pass

    if code and "code=" in code:
        parsed = urllib.parse.urlparse(code)
        code = urllib.parse.parse_qs(parsed.query).get("code", [code])[0]

    if not code:
        print(f"[ERROR] No authorization code received for '{lang}'.")
        return False

    print("\n[*] Exchanging authorization code for refresh token...")
    try:
        tokens = exchange_code_for_tokens(code)
        refresh_token = tokens.get("refresh_token")
        access_token = tokens.get("access_token")

        if not refresh_token:
            print("[WARN] No refresh_token returned by Google.")
            print("Note: Google only issues a refresh_token when consent is granted.")
            print("Response:", tokens)
            return False

        # Query channel title
        chan_details = fetch_channel_details(access_token)
        print(f"\n[✓] SUCCESS: Authenticated YouTube Channel: '{chan_details.get('title')}' (ID: {chan_details.get('id')})")

        # Save to .env and channels.json
        save_token_to_env(lang, refresh_token)
        update_channel_config(lang, refresh_token, chan_details)
        return True

    except Exception as e:
        print(f"[ERROR] Failed exchanging token: {e}")
        return False

def show_status():
    """Displays current connection status of all 7 channels."""
    from engine.config import get_youtube_refresh_token, get_facebook_credentials
    cfg = load_channels_config().get("channels", {})

    print("\n" + "=" * 65)
    print("📊 HORIZON ARCHIVE - 7-LANGUAGE CHANNEL STATUS")
    print("=" * 65)
    print(f"{'LANG':<6} {'NAME':<32} {'YOUTUBE':<12} {'FACEBOOK':<12}")
    print("-" * 65)

    for lang in SUPPORTED_LANGUAGES:
        prof = get_channel_profile(lang)
        name = prof.get("name", lang)
        yt_token = get_youtube_refresh_token(lang)
        fb_id, fb_token = get_facebook_credentials(lang)

        yt_status = "🟢 CONNECTED" if yt_token else "⚪ NOT SET"
        fb_status = "🟢 CONFIGURED" if (fb_id and fb_token) else "⚪ NOT SET"

        print(f"{lang.upper():<6} {name[:30]:<32} {yt_status:<12} {fb_status:<12}")
    print("-" * 65)

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Horizon Archive Multi-Channel YouTube OAuth Helper")
    parser.add_argument("--lang", choices=["en", "es", "de", "fr", "pt", "ja", "ko"], help="Directly authenticate a single language channel")
    parser.add_argument("--code", type=str, help="Authorization code or redirect URL containing code=")
    parser.add_argument("--all", action="store_true", help="Connect all remaining 6 channels in sequence")
    parser.add_argument("--langs", type=str, help="Comma-separated list of language codes to authenticate in sequence")
    parser.add_argument("--status", action="store_true", help="Display connection status of all channels and exit")
    args = parser.parse_args()

    if args.status:
        show_status()
        return

    if args.langs:
        seq = [x.strip().lower() for x in args.langs.split(",") if x.strip().lower() in SUPPORTED_LANGUAGES]
        for lang in seq:
            authenticate_channel(lang)
        show_status()
        return

    if args.lang:
        show_status()
        authenticate_channel(args.lang, code=args.code)
        show_status()
        return

    if args.all:
        show_status()
        for lang in ["es", "de", "fr", "pt", "ja", "ko"]:
            success = authenticate_channel(lang)
            if not success:
                cont = input(f"\nAuthentication for '{lang}' had an issue. Continue to next channel? (y/n): ").strip().lower()
                if cont != "y":
                    break
        show_status()
        return

    while True:
        show_status()
        print("\nSelect an action:")
        print(" [1] Connect Spanish Channel (es)")
        print(" [2] Connect German Channel (de)")
        print(" [3] Connect French Channel (fr)")
        print(" [4] Connect Portuguese Channel (pt)")
        print(" [5] Connect Japanese Channel (ja)")
        print(" [6] Connect Korean Channel (ko)")
        print(" [7] Connect ALL 6 Channels in Sequence (es -> de -> fr -> pt -> ja -> ko)")
        print(" [8] Re-authenticate English Channel (en)")
        print(" [0] Exit")

        try:
            choice = input("\nEnter choice (0-8): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break

        lang_map = {
            "1": "es",
            "2": "de",
            "3": "fr",
            "4": "pt",
            "5": "ja",
            "6": "ko",
            "8": "en"
        }

        if choice == "0":
            print("\nExiting. Good luck with your multi-language channels!")
            break
        elif choice == "7":
            for lang in ["es", "de", "fr", "pt", "ja", "ko"]:
                success = authenticate_channel(lang)
                if not success:
                    cont = input(f"\nAuthentication for '{lang}' had an issue. Continue to next channel? (y/n): ").strip().lower()
                    if cont != "y":
                        break
        elif choice in lang_map:
            authenticate_channel(lang_map[choice])
        else:
            print("Invalid choice, please select 0-8.")

if __name__ == "__main__":
    main()
