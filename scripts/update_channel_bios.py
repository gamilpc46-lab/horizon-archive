"""
Horizon Archive - Localized Channel & Page Bio Updater
Updates all 7 YouTube channel descriptions and all 7 Facebook Page descriptions
with high-retention, mini-series-focused native bios via API.
Defaults to --dry-run; pass --execute to apply live updates.
"""

import argparse
import sys
from pathlib import Path
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import SUPPORTED_LANGUAGES, load_dotenv, get_facebook_credentials
from engine.publisher import SocialPublisher

load_dotenv()

LOCALIZED_BIOS = {
    "en": (
        "Horizon Archive investigates cosmic anomalies, abyssal ocean trenches, and paradoxes that challenge known physics.\n\n"
        "• Daily 5-Part Mini-Series Investigations (New episode every prime hour)\n"
        "• Weekly Deep-Dive Space & Earth Documentaries (8–40 minutes)\n"
        "Subscribe and follow the archive so you never miss the next case."
    ),
    "es": (
        "Horizon Archive Español investiga anomalías cósmicas, fosas oceánicas abisales y paradojas que desafían la física conocida.\n\n"
        "• Miniseries diarias de 5 episodios (Nuevos casos cada día)\n"
        "• Documentales profundos de ciencia y universo (8 a 40 minutos)\n"
        "Sigue el archivo para no perderte la continuación de cada misterio."
    ),
    "de": (
        "Horizon Archive Deutsch erforscht kosmische Anomalien, Tiefseegräben und wissenschaftliche Paradoxa.\n\n"
        "• Tägliche 5-teilige Mini-Serien über ungelöste Phänomene\n"
        "• Tiefgründige Weltraum- und Wissenschaftsdokus (8–40 Minuten)\n"
        "Folge dem Archiv für den nächsten Teil jeder Untersuchung."
    ),
    "fr": (
        "Horizon Archive Français explore les anomalies cosmiques, les abysses océaniques et les paradoxes de la physique.\n\n"
        "• Mini-séries quotidiennes en 5 parties (Un nouvel épisode chaque jour)\n"
        "• Documentaires complets sur l'univers et la science (8 à 40 minutes)\n"
        "Rejoignez l'archive pour découvrir la suite de chaque enquête."
    ),
    "pt": (
        "Horizon Archive Português investiga anomalias cósmicas, fossas oceânicas e paradoxos que desafiam a física.\n\n"
        "• Minisséries diárias em 5 partes com novos casos todos os dias\n"
        "• Documentários completos de ciência e espaço (8 a 40 minutos)\n"
        "Acompanhe o arquivo para ver o desfecho de cada mistério."
    ),
    "ja": (
        "Horizon Archive 日本語は、宇宙の異常現象、深海の謎、現代物理学のパラドックスを徹底解説するドキュメンタリーです。\n\n"
        "・毎日更新の全5話ミニシリーズ解説\n"
        "・深宇宙・地球科学の長編ドキュメンタリー（8〜40分）\n"
        "次回エピソードを見逃さないよう、ぜひご登録ください。"
    ),
    "ko": (
        "Horizon Archive 한국어는 우주의 미스터리, 심해 해구, 현대 물리학의 역설을 파헤치는 과학 다큐멘터리입니다.\n\n"
        "• 매일 공개되는 5부작 미스터리 미니 시리즈\n"
        "• 심우주 및 지구과학 장편 다큐멘터리 (8~40분)\n"
        "다음 에피소드를 놓치지 않도록 채널을 팔로우하세요."
    ),
}


def update_youtube_bio(pub: SocialPublisher, lang: str, bio: str, execute: bool) -> str:
    token = pub.get_youtube_access_token(lang)
    if not token:
        return "MISSING TOKEN"
    hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    ch = requests.get(
        "https://www.googleapis.com/youtube/v3/channels?part=id,brandingSettings&mine=true",
        headers=hdrs, timeout=15,
    ).json()
    items = ch.get("items") or []
    if not items:
        return f"NO CHANNEL ({ch})"
    chan_id = items[0]["id"]
    branding = items[0].get("brandingSettings", {})
    branding.setdefault("channel", {})["description"] = bio
    if not execute:
        return f"DRY-RUN OK (channel={chan_id})"
    up = requests.put(
        "https://www.googleapis.com/youtube/v3/channels?part=brandingSettings",
        headers=hdrs,
        json={"id": chan_id, "brandingSettings": branding},
        timeout=15,
    )
    return "UPDATED OK" if up.status_code == 200 else f"ERR {up.status_code}: {up.text[:140]}"


def update_facebook_bio(lang: str, bio: str, execute: bool) -> str:
    page_id, page_token = get_facebook_credentials(lang)
    if not (page_id and page_token):
        return "MISSING CREDS"
    if not execute:
        return f"DRY-RUN OK (page={page_id})"
    resp = requests.post(
        f"https://graph.facebook.com/v21.0/{page_id}",
        data={"about": bio[:255], "description": bio, "access_token": page_token},
        timeout=15,
    )
    return "UPDATED OK" if resp.status_code == 200 else f"ERR {resp.status_code}: {resp.text[:140]}"


def main():
    parser = argparse.ArgumentParser(description="Update all 7 YouTube channel & Facebook page bios.")
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument("--dry-run", action="store_true", default=True)
    grp.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    execute = bool(args.execute)

    pub = SocialPublisher()
    print(f"=== HORIZON ARCHIVE BIO UPDATER ({'EXECUTE' if execute else 'DRY-RUN'}) ===")
    for lang in SUPPORTED_LANGUAGES:
        bio = LOCALIZED_BIOS[lang]
        yt_res = update_youtube_bio(pub, lang, bio, execute)
        fb_res = update_facebook_bio(lang, bio, execute)
        print(f"[{lang.upper()}] YouTube: {yt_res} | Facebook: {fb_res}")


if __name__ == "__main__":
    main()
