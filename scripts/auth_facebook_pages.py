"""
Horizon Archive - Facebook Multi-Page Setup Helper
Configures Facebook Pages for multi-language channels (es, de, fr, pt, ja, ko),
validates Page Access Tokens against Meta Graph API, updates .env and config/channels.json,
and automatically syncs credentials to GitHub Cloud Secrets.
"""

import os
import sys
import json
import base64
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional, Dict, Any, List

# Ensure project root in sys.path
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT))

import dotenv
dotenv.load_dotenv(PROJECT_ROOT / ".env")

from engine.config import (
    CHANNELS_CONFIG_PATH,
    DOTENV_PATH,
    SUPPORTED_LANGUAGES,
    load_channels_config,
    get_channel_profile,
    get_facebook_credentials
)

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_REPO = os.getenv("GITHUB_REPO", "masoncarter4816-ctrl/horizon-archive")

def verify_facebook_page(page_id: str, access_token: str) -> Optional[Dict[str, Any]]:
    """Calls Graph API to verify that the Page ID and Page Access Token work."""
    url = f"https://graph.facebook.com/v19.0/{page_id}?fields=id,name,link&access_token={access_token}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "HorizonArchive/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if "id" in data and "name" in data:
                return data
    except Exception as e:
        print(f"[ERROR] Verification failed for Page ID {page_id}: {e}")
    return None

def fetch_pages_from_user_token(user_token: str) -> List[Dict[str, Any]]:
    """Fetches all pages managed by the user using a User Access Token."""
    url = f"https://graph.facebook.com/v19.0/me/accounts?fields=id,name,access_token&access_token={user_token}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "HorizonArchive/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("data", [])
    except Exception as e:
        print(f"[WARN] Could not retrieve accounts list: {e}")
        return []

def save_facebook_credentials_to_env(lang: str, page_id: str, access_token: str):
    """Saves FB_PAGE_ID_<LANG> and FB_PAGE_ACCESS_TOKEN_<LANG> to .env."""
    key_id = f"FB_PAGE_ID_{lang.upper()}" if lang.lower() != "en" else "FB_PAGE_ID"
    key_tok = f"FB_PAGE_ACCESS_TOKEN_{lang.upper()}" if lang.lower() != "en" else "FB_PAGE_ACCESS_TOKEN"

    env_lines = []
    found_id = False
    found_tok = False

    if DOTENV_PATH.exists():
        with open(DOTENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith(f"{key_id}=") or line.strip() == key_id:
                    env_lines.append(f"{key_id}={page_id}\n")
                    found_id = True
                elif line.strip().startswith(f"{key_tok}=") or line.strip() == key_tok:
                    env_lines.append(f"{key_tok}={access_token}\n")
                    found_tok = True
                else:
                    env_lines.append(line)

    if not found_id:
        env_lines.append(f"{key_id}={page_id}\n")
    if not found_tok:
        env_lines.append(f"{key_tok}={access_token}\n")

    with open(DOTENV_PATH, "w", encoding="utf-8") as f:
        f.writelines(env_lines)

    os.environ[key_id] = page_id
    os.environ[key_tok] = access_token
    print(f"[✓] Saved {key_id} and {key_tok} to {DOTENV_PATH.name}")

def update_facebook_channel_config(lang: str, page_id: str, page_name: str):
    """Updates config/channels.json for the language's Facebook settings."""
    cfg = load_channels_config()
    if "channels" not in cfg:
        cfg["channels"] = {}

    chan = cfg["channels"].get(lang.lower(), {})
    if "facebook" not in chan:
        chan["facebook"] = {}

    chan["facebook"]["page_id"] = page_id
    chan["facebook"]["page_name"] = page_name
    chan["facebook"]["is_configured"] = True
    chan["facebook"]["env_token_key"] = f"FB_PAGE_ACCESS_TOKEN_{lang.upper()}" if lang.lower() != "en" else "FB_PAGE_ACCESS_TOKEN"

    cfg["channels"][lang.lower()] = chan

    with open(CHANNELS_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    print(f"[✓] Updated {CHANNELS_CONFIG_PATH.name} for Facebook channel '{lang}'")

def upload_secrets_to_github(lang: str, page_id: str, access_token: str):
    """Uploads Facebook Page ID and Token to GitHub Actions Secrets."""
    if not (GITHUB_TOKEN and GITHUB_REPO):
        return

    try:
        import requests
        from nacl import encoding, public

        headers = {
            "Authorization": f"token {GITHUB_TOKEN}",
            "Accept": "application/vnd.github.v3+json"
        }
        pk_res = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/actions/secrets/public-key", headers=headers).json()
        key_id = pk_res["key_id"]
        pub_key = public.PublicKey(pk_res["key"].encode("utf-8"), encoding.Base64Encoder())

        key_id_name = f"FB_PAGE_ID_{lang.upper()}" if lang.lower() != "en" else "FB_PAGE_ID"
        key_tok_name = f"FB_PAGE_ACCESS_TOKEN_{lang.upper()}" if lang.lower() != "en" else "FB_PAGE_ACCESS_TOKEN"

        for s_name, val in [(key_id_name, page_id), (key_tok_name, access_token)]:
            box = public.SealedBox(pub_key)
            enc = base64.b64encode(box.encrypt(val.encode("utf-8"))).decode("utf-8")
            requests.put(
                f"https://api.github.com/repos/{GITHUB_REPO}/actions/secrets/{s_name}",
                headers=headers,
                json={"encrypted_value": enc, "key_id": key_id}
            )
        print(f"[✓] Synced {key_id_name} and {key_tok_name} to GitHub Cloud Secrets!")
    except Exception as e:
        print(f"[WARN] Could not sync to GitHub Secrets: {e}")

def configure_page_manually(lang: str, page_id: Optional[str] = None, access_token: Optional[str] = None) -> bool:
    """Configures a Facebook Page for a specific language."""
    profile = get_channel_profile(lang)
    lang_name = profile.get("native_name", profile.get("name", lang.upper()))

    print("\n" + "=" * 65)
    print(f"📘 CONFIGURING FACEBOOK PAGE FOR: {lang.upper()} - {lang_name}")
    print("=" * 65)

    if not page_id:
        try:
            page_id = input("👉 Enter Facebook Page ID: ").strip()
        except (EOFError, KeyboardInterrupt):
            return False

    if not access_token:
        try:
            access_token = input("👉 Enter Facebook Page Access Token: ").strip()
        except (EOFError, KeyboardInterrupt):
            return False

    if not (page_id and access_token):
        print("[ERROR] Page ID and Access Token are required.")
        return False

    print("\n[*] Verifying Page with Meta Graph API...")
    verified = verify_facebook_page(page_id, access_token)
    if not verified:
        print(f"[ERROR] Could not verify Page ID '{page_id}' with the provided Access Token.")
        confirm = input("Save anyway? (y/N): ").strip().lower()
        if confirm != "y":
            return False
        page_name = lang_name
    else:
        page_name = verified.get("name", lang_name)
        print(f"[✓] SUCCESS: Verified Facebook Page: '{page_name}' (ID: {page_id})")

    # Save
    save_facebook_credentials_to_env(lang, page_id, access_token)
    update_facebook_channel_config(lang, page_id, page_name)
    upload_secrets_to_github(lang, page_id, access_token)
    return True

def auto_configure_from_user_token(user_token: str):
    """Auto-detects and maps all Facebook Pages from a single User Access Token."""
    print("\n[*] Fetching all Facebook Pages from Meta Graph API...")
    pages = fetch_pages_from_user_token(user_token)
    if not pages:
        print("[ERROR] No pages found or User Token is invalid.")
        return

    print(f"\n[✓] Found {len(pages)} Facebook Page(s):")
    for i, p in enumerate(pages, 1):
        print(f" [{i}] {p.get('name')} (ID: {p.get('id')})")

    for lang in ["es", "de", "fr", "pt", "ja", "ko", "en"]:
        profile = get_channel_profile(lang)
        lang_name = profile.get("name", lang.upper())

        # Check if already matched by name
        matched_page = None
        for p in pages:
            p_name = p.get("name", "")
            p_lower = p_name.lower()
            
            if lang == "ja" and ("日本語" in p_name or "japan" in p_lower or "nihongo" in p_lower):
                matched_page = p
                break
            elif lang == "ko" and ("한국어" in p_name or "korea" in p_lower or "hangul" in p_lower):
                matched_page = p
                break
            elif lang == "es" and ("español" in p_lower or "espanol" in p_lower or "spanish" in p_lower):
                matched_page = p
                break
            elif lang == "de" and ("deutsch" in p_lower or "german" in p_lower):
                matched_page = p
                break
            elif lang == "fr" and ("français" in p_lower or "francais" in p_lower or "french" in p_lower):
                matched_page = p
                break
            elif lang == "pt" and ("português" in p_lower or "portugues" in p_lower or "portuguese" in p_lower):
                matched_page = p
                break
            elif lang == "en" and p_name.strip() == "Horizon Archive":
                matched_page = p
                break
            elif lang.lower() in p_lower or profile.get("native_name", "").lower() in p_lower:
                matched_page = p
                break

        if matched_page:
            p_id = matched_page.get("id")
            p_tok = matched_page.get("access_token")
            p_name = matched_page.get("name")
            print(f"\n🎯 Auto-detected '{p_name}' for language '{lang.upper()}'!")
            save_facebook_credentials_to_env(lang, p_id, p_tok)
            update_facebook_channel_config(lang, p_id, p_name)
            upload_secrets_to_github(lang, p_id, p_tok)

def show_status():
    """Displays current connection status of all channels across YouTube & Facebook."""
    print("\n" + "=" * 65)
    print("📊 HORIZON ARCHIVE - 7-LANGUAGE CHANNEL STATUS")
    print("=" * 65)
    print(f"{'LANG':<6} {'NAME':<32} {'YOUTUBE':<12} {'FACEBOOK':<12}")
    print("-" * 65)

    for lang in SUPPORTED_LANGUAGES:
        prof = get_channel_profile(lang)
        name = prof.get("name", lang)
        from engine.config import get_youtube_refresh_token
        yt_token = get_youtube_refresh_token(lang)
        fb_id, fb_token = get_facebook_credentials(lang)

        yt_status = "🟢 CONNECTED" if yt_token else "⚪ NOT SET"
        fb_status = "🟢 CONFIGURED" if (fb_id and fb_token) else "⚪ NOT SET"

        print(f"{lang.upper():<6} {name[:30]:<32} {yt_status:<12} {fb_status:<12}")
    print("-" * 65)

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Horizon Archive Multi-Page Facebook Setup Helper")
    parser.add_argument("--lang", choices=["en", "es", "de", "fr", "pt", "ja", "ko"], help="Target language to configure")
    parser.add_argument("--page-id", type=str, help="Facebook Page ID")
    parser.add_argument("--token", type=str, help="Facebook Page Access Token")
    parser.add_argument("--user-token", type=str, help="Meta User Access Token to auto-map all pages at once")
    parser.add_argument("--status", action="store_true", help="Display current status and exit")
    args = parser.parse_args()

    if args.status:
        show_status()
        return

    if args.user_token:
        auto_configure_from_user_token(args.user_token)
        show_status()
        return

    if args.lang and args.page_id and args.token:
        configure_page_manually(args.lang, page_id=args.page_id, access_token=args.token)
        show_status()
        return

    while True:
        show_status()
        print("\nSelect an action:")
        print(" [1] Configure Spanish Facebook Page (es)")
        print(" [2] Configure German Facebook Page (de)")
        print(" [3] Configure French Facebook Page (fr)")
        print(" [4] Configure Portuguese Facebook Page (pt)")
        print(" [5] Configure Japanese Facebook Page (ja)")
        print(" [6] Configure Korean Facebook Page (ko)")
        print(" [7] Auto-map ALL Pages from a User Token (Graph API Explorer)")
        print(" [0] Exit")

        try:
            choice = input("\nEnter choice (0-7): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break

        lang_map = {"1": "es", "2": "de", "3": "fr", "4": "pt", "5": "ja", "6": "ko"}

        if choice == "0":
            print("Exiting.")
            break
        elif choice == "7":
            tok = input("Paste User Access Token: ").strip()
            if tok:
                auto_configure_from_user_token(tok)
        elif choice in lang_map:
            configure_page_manually(lang_map[choice])
        else:
            print("Invalid choice.")

if __name__ == "__main__":
    main()
