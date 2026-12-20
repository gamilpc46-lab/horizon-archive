"""
Horizon Archive - YouTube Master Playlist & Smart Scheduled First-Comment Engine
Lightweight module (only stdlib + requests) safe for both the main video pipeline
and the hourly lightweight post_comments workflow.
Strictly never persists any tokens, secrets, or credentials into repository JSON files.
"""

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional

import requests

from engine.config import (
    PROJECT_ROOT,
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    get_youtube_refresh_token,
    get_facebook_credentials,
)

PLAYLISTS_CACHE_PATH = PROJECT_ROOT / "data" / "playlists_cache.json"
PENDING_COMMENTS_PATH = PROJECT_ROOT / "data" / "pending_comments.json"

MASTER_PLAYLIST_TITLES = {
    "en": "Full Documentaries — Horizon Archive",
    "es": "Documentales Completos — Horizon Archive",
    "de": "Vollständige Dokumentationen — Horizon Archive",
    "fr": "Documentaires Complets — Horizon Archive",
    "pt": "Documentários Completos — Horizon Archive",
    "ja": "完全版ドキュメンタリー — Horizon Archive",
    "ko": "전체 다큐멘터리 — Horizon Archive",
    "hi": "पूर्ण वृत्तचित्र — Horizon Archive",
}

MASTER_PLAYLIST_DESCRIPTIONS = {
    "en": "Complete deep-dive science and cosmic mystery documentaries by Horizon Archive.",
    "es": "Documentales completos de ciencia y misterios cósmicos por Horizon Archive.",
    "de": "Vollständige Wissenschafts- und Kosmos-Dokumentationen von Horizon Archive.",
    "fr": "Documentaires complets sur les mystères scientifiques et cosmiques par Horizon Archive.",
    "pt": "Documentários completos de ciência e mistérios cósmicos do Horizon Archive.",
    "ja": "Horizon Archiveによる宇宙・深海・科学ミステリーの完全版ドキュメンタリー集。",
    "ko": "Horizon Archive의 우주 및 과학 미스터리 전체 다큐멘터리 모음.",
    "hi": "Horizon Archive द्वारा विज्ञान और ब्रह्मांड के रहस्यों पर पूर्ण वृत्तचित्र।",
}

YT_FIRST_COMMENT_TEMPLATES = {
    "en": (
        "What fascinates you most about {subject}? Share your theory below!\n\n"
        "Explore the full documentary series here: {playlist_url}"
    ),
    "es": (
        "¿Qué es lo que más te intriga sobre {subject}? ¡Cuéntanos tu teoría abajo!\n\n"
        "Mira la serie completa de documentales aquí: {playlist_url}"
    ),
    "de": (
        "Was fasziniert dich an {subject} am meisten? Teile deine Theorie unten!\n\n"
        "Alle vollständigen Dokumentationen in dieser Reihe: {playlist_url}"
    ),
    "fr": (
        "Qu'est-ce qui vous intrigue le plus à propos de {subject} ? Partagez votre hypothèse !\n\n"
        "Découvrez toute la série documentaire ici : {playlist_url}"
    ),
    "pt": (
        "O que mais intriga você sobre {subject}? Compartilhe sua teoria nos comentários!\n\n"
        "Assista à coleção completa de documentários aqui: {playlist_url}"
    ),
    "ja": (
        "{subject}について最も不思議に思う点は何ですか？ぜひコメントで教えてください！\n\n"
        "完全版ドキュメンタリーの全編リストはこちら: {playlist_url}"
    ),
    "ko": (
        "{subject}에서 가장 미스터리하게 느껴지는 부분은 무엇인가요? 여러분의 생각을 남겨주세요!\n\n"
        "전체 다큐멘터리 시리즈 모아보기: {playlist_url}"
    ),
    "hi": (
        "{subject} के बारे में आपको सबसे अधिक क्या हैरान करता है? अपनी राय नीचे लिखें!\n\n"
        "पूरी डॉक्यूमेंट्री श्रृंखला यहाँ देखें: {playlist_url}"
    ),
}

YT_FIRST_COMMENT_NO_PLAYLIST = {
    "en": "What is your take on {subject}? Share your thoughts as we uncover the next cosmic anomaly!",
    "es": "¿Qué opinas sobre {subject}? Comparte tu teoría mientras exploramos el próximo misterio cósmico.",
    "de": "Was denkst du über {subject}? Teile deine Gedanken zur nächsten kosmischen Entdeckung!",
    "fr": "Que pensez-vous de {subject} ? Partagez votre point de vue pour la suite de l'enquête !",
    "pt": "O que você acha sobre {subject}? Compartilhe sua opinião para os próximos mistérios!",
    "ja": "{subject}についてどう考えますか？次の宇宙ミステリーもぜひお楽しみに！",
    "ko": "{subject}에 대해 어떻게 생각하시나요? 다음 우주 미스터리도 기대해 주세요!",
    "hi": "{subject} के बारे में आपका क्या विचार है? अगले रहस्य के लिए जुड़े रहें!",
}

FB_FIRST_COMMENT_TEMPLATES = {
    "en": "Do you think science will ever fully explain {subject}? Follow our page so you don't miss the next investigation!",
    "es": "¿Crees que la ciencia logrará explicar por completo {subject}? ¡Sigue nuestra página para no perderte el próximo episodio!",
    "de": "Wird die Wissenschaft {subject} jemals vollständig erklären können? Folge unserer Seite für die nächsten Entdeckungen!",
    "fr": "Pensez-vous que la science expliquera un jour {subject} ? Abonnez-vous à la page pour ne rien manquer des prochaines enquêtes !",
    "pt": "Você acha que a ciência vai explicar completamente {subject}? Siga nossa página para acompanhar os próximos mistérios!",
    "ja": "科学はいつの日か{subject}の謎を完全に解明できると思いますか？次回の調査も見逃さないようページをフォローしてください！",
    "ko": "과학이 언젠가 {subject}의 비밀을 완전히 밝혀낼 수 있을까요? 다음 미스터리도 놓치지 않도록 페이지를 팔로우해 주세요!",
    "hi": "क्या विज्ञान कभी {subject} के रहस्य को पूरी तरह सुलझा पाएगा? अगली जांच के लिए पेज को फ़ॉलो करें!",
}

PERMISSION_ERROR_MARKERS = (
    "insufficientpermissions",
    "youtube.force-ssl",
    "oauthexception",
    "(#200)",
    "pages_manage_engagement",
    "permissions error",
    "insufficient permission",
)

DELETED_VIDEO_MARKERS = (
    "videonotfound",
    "video not found",
    "does not exist",
    "unsupported post request",
    "cannot be found",
)


def _sanitize_error_text(raw: Any) -> str:
    """Redacts any possible OAuth/Graph token strings before logging or Telegram alerts."""
    txt = str(raw or "")
    txt = re.sub(r"(access_token|refresh_token|key|secret)=[^&\s\"']+", r"\1=[REDACTED]", txt, flags=re.IGNORECASE)
    txt = re.sub(r"Bearer\s+[A-Za-z0-9._\-]+", "Bearer [REDACTED]", txt, flags=re.IGNORECASE)
    txt = re.sub(r"EAA[A-Za-z0-9]{12,}", "[REDACTED_FB_TOKEN]", txt)
    txt = re.sub(r"ya29\.[A-Za-z0-9_\-\.]{12,}", "[REDACTED_YT_TOKEN]", txt)
    return txt[:240]


def _send_telegram_alert(message: str) -> None:
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        data = urllib.parse.urlencode({
            "chat_id": TELEGRAM_CHAT_ID,
            "text": _sanitize_error_text(message) if "REDACTED" in message else message,
            "disable_web_page_preview": "true",
        }).encode("utf-8")
        urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15)
    except Exception as e:
        print(f"[WARN] Telegram alert failed: {_sanitize_error_text(e)}")


def _read_json(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else dict(default)
    except Exception:
        return dict(default)


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


_YT_SCOPE_CACHE: Dict[str, bool] = {}
_YT_CHANNEL_ID_CACHE: Dict[str, str] = {}


def _has_youtube_comment_scope(lang: str) -> bool:
    """Checks (and caches) whether a channel's YouTube OAuth token includes youtube.force-ssl for commentThreads.insert."""
    lang_key = (lang or "en").lower()
    if lang_key in _YT_SCOPE_CACHE:
        return _YT_SCOPE_CACHE[lang_key]
    token = _get_youtube_token(lang_key)
    if not token:
        _YT_SCOPE_CACHE[lang_key] = False
        return False
    try:
        r = requests.get("https://oauth2.googleapis.com/tokeninfo", params={"access_token": token}, timeout=10)
        if r.status_code == 200:
            scopes = str(r.json().get("scope") or "")
            has_scope = "youtube.force-ssl" in scopes
            _YT_SCOPE_CACHE[lang_key] = has_scope
            return has_scope
    except Exception:
        return True
    return True


def _get_youtube_token(lang: str) -> Optional[str]:
    refresh_token = get_youtube_refresh_token(lang)
    if not (YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET and refresh_token):
        return None
    try:
        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": YOUTUBE_CLIENT_ID,
                "client_secret": YOUTUBE_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=15,
        )
        if resp.status_code == 200:
            return resp.json().get("access_token")
    except Exception:
        pass
    return None


def _parse_iso_utc(iso_str: str) -> Optional[datetime]:
    if not iso_str:
        return None
    try:
        norm = iso_str.strip()
        if norm.endswith("Z"):
            norm = norm[:-1] + "+00:00"
        dt = datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def ensure_youtube_master_playlist(lang: str, access_token: Optional[str] = None) -> Optional[str]:
    """
    Finds cached or existing YouTube Master Playlist for a language channel (never duplicates),
    or creates a public localized Master Playlist once and stores its public playlist_id in data/playlists_cache.json.
    """
    lang_key = (lang or "en").lower()
    env_pl_key = "YOUTUBE_PLAYLIST_ID" if lang_key == "en" else f"YOUTUBE_PLAYLIST_ID_{lang_key.upper()}"
    env_pl_id = os.getenv(env_pl_key, "").strip()
    cache = _read_json(PLAYLISTS_CACHE_PATH, {"playlists": {}})
    playlists = cache.setdefault("playlists", {})
    cached = playlists.get(lang_key, {})
    if isinstance(cached, dict) and cached.get("playlist_id"):
        return str(cached["playlist_id"])
    if env_pl_id:
        playlists[lang_key] = {
            "playlist_id": env_pl_id,
            "title": MASTER_PLAYLIST_TITLES.get(lang_key, MASTER_PLAYLIST_TITLES["en"]),
        }
        _write_json(PLAYLISTS_CACHE_PATH, cache)
        return env_pl_id

    token = access_token or _get_youtube_token(lang_key)
    if not token:
        return None

    target_title = MASTER_PLAYLIST_TITLES.get(lang_key, MASTER_PLAYLIST_TITLES["en"])
    target_desc = MASTER_PLAYLIST_DESCRIPTIONS.get(lang_key, MASTER_PLAYLIST_DESCRIPTIONS["en"])
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    # 1. Check existing channel playlists first to guarantee zero duplicates
    try:
        page_token = None
        for _ in range(4):
            params: Dict[str, Any] = {"part": "snippet,status", "mine": "true", "maxResults": 50}
            if page_token:
                params["pageToken"] = page_token
            r = requests.get("https://www.googleapis.com/youtube/v3/playlists", params=params, headers={"Authorization": f"Bearer {token}"}, timeout=20)
            if r.status_code != 200:
                print(f"[WARN] YT playlists.list failed [{lang_key.upper()}] HTTP {r.status_code}: {_sanitize_error_text(r.text)}")
                break
            payload = r.json()
            for item in payload.get("items", []):
                pl_title = str(item.get("snippet", {}).get("title") or "").strip()
                pl_low = pl_title.lower()
                if pl_title == target_title or (
                    "horizon archive" in pl_low and any(k in pl_low for k in ("document", "ドキュメンタリー", "다큐멘터리", "वृत्तचित्र"))
                ):
                    pl_id = item.get("id")
                    if pl_id:
                        playlists[lang_key] = {"playlist_id": pl_id, "title": pl_title}
                        _write_json(PLAYLISTS_CACHE_PATH, cache)
                        print(f"[✓] Found existing Master Playlist [{lang_key.upper()}]: {pl_id}")
                        return str(pl_id)
            page_token = payload.get("nextPageToken")
            if not page_token:
                break
    except Exception as e:
        print(f"[WARN] YT playlist lookup exception [{lang_key.upper()}]: {_sanitize_error_text(e)}")

    # 2. Create public Master Playlist once
    try:
        create_body = {
            "snippet": {
                "title": target_title,
                "description": target_desc,
                "defaultLanguage": lang_key if lang_key != "pt" else "pt",
            },
            "status": {"privacyStatus": "public"},
        }
        cr = requests.post(
            "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status",
            headers=headers,
            json=create_body,
            timeout=20,
        )
        if cr.status_code in (200, 201):
            pl_id = cr.json().get("id")
            if pl_id:
                playlists[lang_key] = {"playlist_id": pl_id, "title": target_title}
                _write_json(PLAYLISTS_CACHE_PATH, cache)
                print(f"[✓] Created Master Playlist [{lang_key.upper()}]: {pl_id}")
                return str(pl_id)
        else:
            print(f"[WARN] YT playlists.insert failed [{lang_key.upper()}] HTTP {cr.status_code}: {_sanitize_error_text(cr.text)}")
    except Exception as e:
        print(f"[WARN] YT playlist create exception [{lang_key.upper()}]: {_sanitize_error_text(e)}")

    return None


def add_video_to_youtube_master_playlist(
    lang: str, video_id: str, access_token: Optional[str] = None
) -> Optional[str]:
    """
    Ensures the channel's Master Playlist exists and inserts a YouTube Long Video (8-12m or 30-40m) into it.
    Returns playlist_id on success or resolved playlist, never raises.
    """
    if not video_id:
        return None
    try:
        token = access_token or _get_youtube_token(lang)
        if not token:
            return None
        playlist_id = ensure_youtube_master_playlist(lang, access_token=token)
        if not playlist_id:
            return None

        resp = requests.post(
            "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
            timeout=20,
        )
        if resp.status_code in (200, 201):
            print(f"[✓] Added video {video_id} to Master Playlist {playlist_id} [{lang.upper()}]!")
        else:
            print(f"[WARN] YT playlistItems.insert HTTP {resp.status_code} [{lang.upper()}]: {_sanitize_error_text(resp.text)}")
        return playlist_id
    except Exception as e:
        print(f"[WARN] Playlist assignment skipped [{lang.upper()}]: {_sanitize_error_text(e)}")
        return None


def _localize_subject_for_comment(lang_key: str, core_subject: str, title: str) -> str:
    """Uses translated core_subject or derives clean localized topic from title for non-English channels."""
    subject = (core_subject or title or "this cosmic mystery").strip()
    if lang_key == "en":
        return subject
    # If core_subject remained pure ASCII English while localized title is available, extract clean topic from title
    if re.fullmatch(r"[A-Za-z0-9\s\-:,.'()/]+", subject) and title:
        cleaned_title = re.sub(
            r"(?:\(|\[|【)\s*(?:part|parte|teil|partie|파트|第)\s*\d+\s*/\s*\d+[^)\]}】]*(?:\)|\]|】)",
            "",
            title,
            flags=re.IGNORECASE,
        )
        cleaned_title = re.sub(r"#shorts\b", "", cleaned_title, flags=re.IGNORECASE).strip(" -–—|:?？!！")
        if cleaned_title and cleaned_title != subject:
            return cleaned_title
    return subject


def build_first_comment(
    platform: str,
    lang: str,
    core_subject: str,
    title: str = "",
    playlist_id: Optional[str] = None,
) -> str:
    """Creates natural native-language first comment without external links."""
    lang_key = (lang or "en").lower()
    subject = _localize_subject_for_comment(lang_key, core_subject, title)

    if platform == "youtube":
        if playlist_id:
            tpl = YT_FIRST_COMMENT_TEMPLATES.get(lang_key, YT_FIRST_COMMENT_TEMPLATES["en"])
            pl_url = f"https://www.youtube.com/playlist?list={playlist_id}"
            return tpl.format(subject=subject, playlist_url=pl_url)
        tpl = YT_FIRST_COMMENT_NO_PLAYLIST.get(lang_key, YT_FIRST_COMMENT_NO_PLAYLIST["en"])
        return tpl.format(subject=subject)

    # Facebook Reel & Long: strictly zero URLs/links
    tpl = FB_FIRST_COMMENT_TEMPLATES.get(lang_key, FB_FIRST_COMMENT_TEMPLATES["en"])
    text = tpl.format(subject=subject)
    return re.sub(r"(?:https?://|www\.)\S+", "", text, flags=re.IGNORECASE).strip()


def enqueue_pending_comment(
    platform: str,
    lang: str,
    video_id: str,
    publish_at_utc: Optional[datetime],
    comment_text: str,
    post_id: Optional[str] = None,
) -> bool:
    """
    Queues a scheduled first comment into data/pending_comments.json with strictly non-secret fields.
    Deduplicates by (platform, lang, video_id). Never raises.
    """
    if not (platform in ("youtube", "facebook") and video_id and comment_text):
        return False
    try:
        data = _read_json(PENDING_COMMENTS_PATH, {"comments": []})
        clean_platform = platform.lower()
        clean_lang = (lang or "en").lower()

        if clean_platform == "youtube" and not _has_youtube_comment_scope(clean_lang):
            print(f"[INFO] Skipping YT comment queue [{clean_lang.upper()}]: token lacks youtube.force-ssl scope.")
            return False

        items: List[Dict[str, Any]] = [
            c for c in (data.get("comments") or []) if isinstance(c, dict)
        ]
        item_id = f"{clean_platform}_{clean_lang}_{video_id}"

        if any(c.get("id") == item_id for c in items):
            return True

        pub_dt = (publish_at_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        clean_text = comment_text.strip()
        if clean_platform == "facebook":
            clean_text = re.sub(r"(?:https?://|www\.)\S+", "", clean_text, flags=re.IGNORECASE).strip()

        entry: Dict[str, Any] = {
            "id": item_id,
            "platform": clean_platform,
            "lang": clean_lang,
            "video_id": str(video_id),
            "publish_at_utc": pub_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "comment_text": clean_text,
            "retry_count": 0,
        }
        if post_id:
            entry["post_id"] = str(post_id)
        items.append(entry)
        data["comments"] = items
        _write_json(PENDING_COMMENTS_PATH, data)
        print(f"[✓] Queued smart first comment: {item_id} (target >= {pub_dt.strftime('%Y-%m-%d %H:%M UTC')})")
        return True
    except Exception as e:
        print(f"[WARN] Failed queueing pending comment: {_sanitize_error_text(e)}")
        return False


def _is_permission_error(status_code: int, err_text: str) -> bool:
    low = (err_text or "").lower()
    if any(m in low for m in PERMISSION_ERROR_MARKERS):
        return True
    if status_code in (401, 403) and ("permission" in low or "scope" in low or "oauth" in low or "auth" in low):
        return True
    return False


def _is_deleted_error(status_code: int, err_text: str) -> bool:
    low = (err_text or "").lower()
    if status_code == 404:
        return True
    return any(m in low for m in DELETED_VIDEO_MARKERS)


def _get_youtube_channel_id(lang: str, token: str) -> Optional[str]:
    lang_key = (lang or "en").lower()
    if lang_key in _YT_CHANNEL_ID_CACHE:
        return _YT_CHANNEL_ID_CACHE[lang_key]
    try:
        r = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "id", "mine": "true"},
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
        )
        if r.status_code == 200:
            items = r.json().get("items") or []
            if items and items[0].get("id"):
                _YT_CHANNEL_ID_CACHE[lang_key] = str(items[0]["id"])
                return _YT_CHANNEL_ID_CACHE[lang_key]
    except Exception:
        pass
    return None


def _youtube_own_comment_exists(lang: str, token: str, video_id: str) -> bool:
    """Checks if our own channel already posted a top-level comment on this YouTube video."""
    channel_id = _get_youtube_channel_id(lang, token)
    if not channel_id:
        return False
    try:
        r = requests.get(
            "https://www.googleapis.com/youtube/v3/commentThreads",
            params={"part": "snippet", "videoId": video_id, "maxResults": 50},
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
        )
        if r.status_code != 200:
            return False
        for th in r.json().get("items") or []:
            snip = (th.get("snippet") or {}).get("topLevelComment", {}).get("snippet", {})
            if (snip.get("authorChannelId") or {}).get("value") == channel_id:
                return True
    except Exception:
        pass
    return False


def _facebook_own_comment_exists(page_id: str, page_token: str, video_id: str) -> bool:
    """Checks if our own Facebook Page already commented on this post/video/reel."""
    if not page_id:
        return False
    try:
        r = requests.get(
            f"https://graph.facebook.com/v21.0/{video_id}/comments",
            params={"fields": "id,from", "limit": 50, "access_token": page_token},
            timeout=15,
        )
        if r.status_code != 200:
            return False
        for c in r.json().get("data") or []:
            if str((c.get("from") or {}).get("id") or "") == str(page_id):
                return True
    except Exception:
        pass
    return False


def _post_youtube_comment(lang: str, video_id: str, comment_text: str) -> Dict[str, Any]:
    token = _get_youtube_token(lang)
    if not token:
        return {"ok": False, "status_code": 401, "error": "OAuthException: Unable to refresh YouTube access token"}
    if _youtube_own_comment_exists(lang, token, video_id):
        return {"ok": True, "already_posted": True}
    try:
        resp = requests.post(
            "https://www.googleapis.com/youtube/v3/commentThreads?part=snippet",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {"snippet": {"textOriginal": comment_text}},
                }
            },
            timeout=20,
        )
        if resp.status_code in (200, 201):
            return {"ok": True}
        return {"ok": False, "status_code": resp.status_code, "error": _sanitize_error_text(resp.text)}
    except Exception as e:
        return {"ok": False, "status_code": 0, "error": _sanitize_error_text(e)}


def _is_video_still_private_or_processing(platform: str, lang: str, video_id: str) -> bool:
    """Returns True if the target video is still private/scheduled/unpublished/processing (must stay pending)."""
    try:
        if platform == "youtube":
            tok = _get_youtube_token(lang)
            if not tok:
                return False
            r = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "status", "id": video_id},
                headers={"Authorization": f"Bearer {tok}"},
                timeout=15,
            )
            if r.status_code == 200:
                items = r.json().get("items") or []
                if items:
                    st = items[0].get("status") or {}
                    if st.get("privacyStatus") != "public" or st.get("uploadStatus") == "uploaded":
                        return True
        elif platform == "facebook":
            _, page_token = get_facebook_credentials(lang)
            if not page_token:
                return False
            r = requests.get(
                f"https://graph.facebook.com/v21.0/{video_id}",
                params={"fields": "id,published,status", "access_token": page_token},
                timeout=15,
            )
            if r.status_code == 200:
                j = r.json()
                vid_st = (j.get("status") or {}).get("video_status")
                if j.get("published") is False or vid_st == "processing":
                    return True
    except Exception:
        pass
    return False


def _post_facebook_comment(lang: str, video_id: str, comment_text: str, post_id: Optional[str] = None) -> Dict[str, Any]:
    page_id, page_token = get_facebook_credentials(lang)
    if not page_token:
        return {"ok": False, "status_code": 401, "error": "OAuthException: Missing Facebook page credential"}
    targets = [str(video_id)]
    if post_id and str(post_id) != str(video_id):
        targets.append(str(post_id))
    for tid in targets:
        if page_id and _facebook_own_comment_exists(page_id, page_token, tid):
            return {"ok": True, "already_posted": True}
    last_err = {"ok": False, "status_code": 0, "error": "Unknown Facebook comment failure"}
    for tid in targets:
        try:
            resp = requests.post(
                f"https://graph.facebook.com/v21.0/{tid}/comments",
                data={"message": comment_text, "access_token": page_token},
                timeout=20,
            )
            if resp.status_code in (200, 201):
                j = resp.json()
                if "error" not in j:
                    return {"ok": True}
                last_err = {"ok": False, "status_code": resp.status_code, "error": _sanitize_error_text(j["error"])}
            else:
                last_err = {"ok": False, "status_code": resp.status_code, "error": _sanitize_error_text(resp.text)}
        except Exception as e:
            last_err = {"ok": False, "status_code": 0, "error": _sanitize_error_text(e)}
    return last_err


def process_pending_comments(now_utc: Optional[datetime] = None) -> Dict[str, int]:
    """
    Processes pending_comments.json safely:
    - Waits until >= 2 minutes AFTER publish_at_utc
    - Drops expired items (>24 hours past publish_at_utc) or deleted videos
    - Posts YT/FB comments and immediately removes succeeded items
    - Sends concise Telegram warning & drops item on permission error or retry_count >= 3
    """
    stats = {"checked": 0, "posted": 0, "deferred": 0, "dropped": 0, "retried": 0, "alerted": 0}
    try:
        data = _read_json(PENDING_COMMENTS_PATH, {"comments": []})
        items = [c for c in (data.get("comments") or []) if isinstance(c, dict)]
        if not items:
            return stats

        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        remaining: List[Dict[str, Any]] = []
        changed = False

        for item in items:
            stats["checked"] += 1
            try:
                platform = str(item.get("platform") or "").lower()
                lang = str(item.get("lang") or "en").lower()
                video_id = str(item.get("video_id") or "").strip()
                comment_text = str(item.get("comment_text") or "").strip()
                retry_count = int(item.get("retry_count") or 0)
                pub_dt = _parse_iso_utc(str(item.get("publish_at_utc") or ""))

                if not (platform in ("youtube", "facebook") and video_id and comment_text and pub_dt):
                    stats["dropped"] += 1
                    changed = True
                    continue

                elapsed_sec = (now - pub_dt).total_seconds()
                if elapsed_sec < 120:
                    stats["deferred"] += 1
                    remaining.append(item)
                    continue

                if elapsed_sec > 172800:
                    print(f"[INFO] Removing expired comment item >48h old: {platform}/{lang}/{video_id}")
                    stats["dropped"] += 1
                    changed = True
                    continue

                if _is_video_still_private_or_processing(platform, lang, video_id):
                    print(f"[INFO] Video still Private/Scheduled/Processing ({platform}/{lang}/{video_id}) — keeping pending.")
                    stats["deferred"] += 1
                    remaining.append(item)
                    continue

                if platform == "youtube":
                    res = _post_youtube_comment(lang, video_id, comment_text)
                else:
                    res = _post_facebook_comment(lang, video_id, comment_text, post_id=item.get("post_id"))

                if res.get("ok"):
                    tag = "Already posted (skipped duplicate)" if res.get("already_posted") else "Posted smart first comment"
                    print(f"[✓] {tag} [{platform.upper()} | {lang.upper()} | {video_id}]")
                    stats["posted"] += 1
                    changed = True
                    continue

                err_txt = str(res.get("error") or "Unknown error")
                status_code = int(res.get("status_code") or 0)

                if _is_video_still_private_or_processing(platform, lang, video_id):
                    print(f"[INFO] Video not yet live ({platform}/{lang}/{video_id}) — keeping pending for retry.")
                    stats["deferred"] += 1
                    remaining.append(item)
                    continue

                if _is_deleted_error(status_code, err_txt):
                    print(f"[INFO] Video unavailable/deleted ({platform}/{lang}/{video_id}), removing from queue: {err_txt}")
                    stats["dropped"] += 1
                    changed = True
                    continue

                retry_count += 1
                changed = True

                if _is_permission_error(status_code, err_txt) or retry_count >= 3:
                    reason_tag = "Permission Error" if _is_permission_error(status_code, err_txt) else f"Failed after {retry_count} attempts"
                    alert_msg = (
                        f"⚠️ COMMENT BOT ALERT ({reason_tag})\n"
                        f"• Platform: {platform.upper()}\n"
                        f"• Language: {lang.upper()}\n"
                        f"• Video ID: {video_id}\n"
                        f"• Detail: {_sanitize_error_text(err_txt)}"
                    )
                    print(f"[WARN] {reason_tag} for {platform}/{lang}/{video_id}: {_sanitize_error_text(err_txt)}")
                    _send_telegram_alert(alert_msg)
                    stats["alerted"] += 1
                    stats["dropped"] += 1
                    continue

                updated_item = dict(item)
                updated_item["retry_count"] = retry_count
                remaining.append(updated_item)
                stats["retried"] += 1
            except Exception as ie:
                print(f"[WARN] Comment queue item processing error: {_sanitize_error_text(ie)}")
                remaining.append(item)

        if changed:
            _write_json(PENDING_COMMENTS_PATH, {"comments": remaining})
    except Exception as e:
        print(f"[WARN] Comment queue processor error: {_sanitize_error_text(e)}")
    return stats
