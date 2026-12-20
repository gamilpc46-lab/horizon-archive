"""
Horizon Archive - Multi-Page Permanent Facebook Token Sync
Exchanges a short-lived Graph API Explorer User Token into NEVER-EXPIRING Page Access Tokens
for all 7 language pages (EN, ES, DE, FR, PT, JA, KO), verifies comment permissions,
updates .env, and uploads all 7 tokens to GitHub Actions Secrets automatically.
"""

import argparse
import base64
import os
import sys
from pathlib import Path
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import DOTENV_PATH, SUPPORTED_LANGUAGES, get_facebook_credentials


def _update_dotenv_key(key: str, value: str):
    lines = []
    found = False
    if DOTENV_PATH.exists():
        with open(DOTENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith(f"{key}="):
                    lines.append(f"{key}={value}\n")
                    found = True
                else:
                    lines.append(line)
    if not found:
        if lines and not lines[-1].endswith("\n"):
            lines.append("\n")
        lines.append(f"{key}={value}\n")
    with open(DOTENV_PATH, "w", encoding="utf-8") as f:
        f.writelines(lines)


def _sync_github_secret(secret_name: str, secret_value: str) -> bool:
    gh_token = os.getenv("GITHUB_TOKEN", "").strip()
    gh_repo = (os.getenv("GITHUB_REPO") or "gamilpc46-lab/horizon-archive").strip()
    if not (gh_token and gh_repo and secret_value):
        return False
    from nacl import encoding, public

    headers = {"Authorization": f"Bearer {gh_token}", "Accept": "application/vnd.github.v3+json"}
    pk_resp = requests.get(f"https://api.github.com/repos/{gh_repo}/actions/secrets/public-key", headers=headers, timeout=15)
    if pk_resp.status_code != 200:
        return False
    pk = pk_resp.json()
    pub_key = public.PublicKey(pk["key"].encode("utf-8"), encoding.Base64Encoder)
    enc_val = base64.b64encode(public.SealedBox(pub_key).encrypt(secret_value.encode("utf-8"))).decode("utf-8")
    put_resp = requests.put(
        f"https://api.github.com/repos/{gh_repo}/actions/secrets/{secret_name}",
        headers=headers,
        json={"encrypted_value": enc_val, "key_id": pk["key_id"]},
        timeout=15,
    )
    return put_resp.status_code in (201, 204)


def sync_all_pages(user_token: str):
    app_id = os.getenv("FB_APP_ID", "").strip()
    app_secret = os.getenv("FB_APP_SECRET", "").strip()
    if not (app_id and app_secret):
        raise RuntimeError("Missing FB_APP_ID or FB_APP_SECRET in .env")

    # 1. Exchange short-lived token -> 60-day Long-Lived User Token
    ex_resp = requests.get(
        "https://graph.facebook.com/v21.0/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": user_token.strip(),
        },
        timeout=20,
    ).json()
    long_user_token = ex_resp.get("access_token") or user_token.strip()

    # 2. Fetch all managed pages with permanent page tokens
    acct_resp = requests.get(
        "https://graph.facebook.com/v21.0/me/accounts",
        params={"fields": "id,name,access_token", "limit": 50, "access_token": long_user_token},
        timeout=20,
    ).json()
    pages_by_id = {str(p.get("id")): p for p in acct_resp.get("data", []) if p.get("id") and p.get("access_token")}
    if not pages_by_id:
        raise RuntimeError(f"No Facebook pages returned by /me/accounts: {acct_resp}")

    app_tok = f"{app_id}|{app_secret}"
    for lang in SUPPORTED_LANGUAGES:
        pid, _ = get_facebook_credentials(lang)
        if not pid or pid not in pages_by_id:
            print(f"[WARN] {lang.upper()}: Page ID {pid} not found in /me/accounts response.")
            continue
        pinfo = pages_by_id[pid]
        ptok = pinfo["access_token"]
        dbg = requests.get(
            "https://graph.facebook.com/v21.0/debug_token",
            params={"input_token": ptok, "access_token": app_tok},
            timeout=15,
        ).json().get("data", {})
        scopes = dbg.get("scopes", [])
        exp = dbg.get("expires_at", -1)
        has_eng = "pages_manage_engagement" in scopes
        has_ruc = "pages_read_user_content" in scopes

        env_key = "FB_PAGE_ACCESS_TOKEN" if lang == "en" else f"FB_PAGE_ACCESS_TOKEN_{lang.upper()}"
        _update_dotenv_key(env_key, ptok)
        if lang == "en":
            _update_dotenv_key("FACEBOOK_ACCESS_TOKEN", ptok)
        synced = _sync_github_secret(env_key, ptok)
        print(
            f"[{'✓' if (has_eng and has_ruc) else 'WARN'}] {lang.upper()} ({pinfo.get('name')}): "
            f"exp={exp} | pages_manage_engagement={has_eng} | pages_read_user_content={has_ruc} | "
            f"GitHubSecret={'OK' if synced else 'SKIP'}"
        )


def main():
    parser = argparse.ArgumentParser(description="Sync all 7 never-expiring Facebook Page tokens")
    parser.add_argument("--token", type=str, help="User Access Token from Graph API Explorer")
    args = parser.parse_args()
    tok = (args.token or "").strip() or input("Paste Facebook User Access Token: ").strip()
    sync_all_pages(tok)


if __name__ == "__main__":
    main()
