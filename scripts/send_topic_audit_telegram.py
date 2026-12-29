"""
Horizon Archive - Zero-Cost Telegram Topic Audit Notifier
Builds a strict plain-text (<= 550 chars, zero Markdown) audit summary
and sends it to this repo's configured Telegram bot/chat without logging secrets.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

ROOT = Path(__file__).resolve().parent.parent
REPORT_CANDIDATES = [
    ROOT / "reports" / "topic_audit_latest.md",
    ROOT / "reports" / "topic_audit_summary.md",
]
WEIGHTS_PATH = ROOT / "config" / "topic_weights.json"
REPO_LABEL = "Horizon Archive"


def _find_report() -> Optional[Path]:
    for p in REPORT_CANDIDATES:
        if p.exists():
            return p
    return None


def _load_weights() -> Dict[str, Any]:
    if WEIGHTS_PATH.exists():
        try:
            return json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _clean_plain(text: str) -> str:
    cleaned = re.sub(r"[*`#]+", "", text or "")
    cleaned = re.sub(r"\|[-:]+\|", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _format_source_line(prefix: str, section: Dict[str, Any]) -> Tuple[str, bool]:
    eligible = int(section.get("eligible_videos", 0) or 0)
    langs = section.get("language_ranking") or []
    total_views = sum(int(x.get("total_views", 0) or 0) for x in langs)
    weights = section.get("topic_weights") or {}

    top_topics = [k.replace("_", " ") for k in list(weights.keys())[:2]]
    top_langs = [str(x.get("lang", "")).upper() for x in langs[:2] if x.get("lang")]

    picks: List[str] = []
    for idx in range(2):
        t = top_topics[idx] if idx < len(top_topics) else ""
        l = top_langs[idx] if idx < len(top_langs) else ""
        if t and l:
            picks.append(f"{l} {t}")
        elif t:
            picks.append(t)
        elif l:
            picks.append(l)

    top_str = ", ".join(picks) if picks else "none"
    line = f"{prefix}: {eligible} elig, {total_views:,}v | Top: {top_str}"
    is_zero_views = (eligible > 0 and total_views == 0)
    return _clean_plain(line), is_zero_views


def _extract_api_warnings(report_path: Optional[Path]) -> List[str]:
    if not report_path:
        return []
    warnings: List[str] = []
    for raw in report_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if "Facebook Pages:" in raw or "YouTube Channels:" in raw:
            plain = _clean_plain(raw.lstrip("- "))
            for part in plain.split(","):
                if "=" in part and not part.strip().lower().endswith("=ok"):
                    warnings.append(part.strip())
    return warnings


def build_message(job_status: str) -> str:
    ok = job_status.strip().lower() == "success"
    status_word = "OK" if ok else "FAIL"
    weights = _load_weights()
    report_path = _find_report()

    gen_raw = str(weights.get("generated_at_utc", "") or "")
    date_str = gen_raw[:10] if len(gen_raw) >= 10 else datetime.now(timezone.utc).strftime("%Y-%m-%d")

    yt_line, yt_zero = _format_source_line("YT", weights.get("channels") or {})
    fb_line, fb_zero = _format_source_line("FB", weights.get("pages") or {})

    lines = [
        f"[{REPO_LABEL}] Audit {status_word} | {date_str}",
        yt_line,
        fb_line,
    ]

    notes: List[str] = []
    if not ok:
        notes.append(f"workflow {job_status.lower()}")
    if not weights:
        notes.append("missing topic_weights.json")
    api_warns = _extract_api_warnings(report_path)
    if api_warns:
        notes.append("API: " + ", ".join(api_warns[:3]))
    if yt_zero:
        notes.append("YT 0 views")
    if fb_zero:
        notes.append("FB 0 views")

    if notes:
        lines.append("Note: " + _clean_plain("; ".join(notes)))

    msg = "\n".join(lines)
    return msg[:550]


def main() -> int:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    job_status = os.getenv("AUDIT_JOB_STATUS", "unknown").strip() or "unknown"

    if not bot_token or not chat_id:
        print("[SKIP] Telegram credentials not configured in environment.")
        return 0

    msg = build_message(job_status)
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={"chat_id": chat_id, "text": msg, "disable_web_page_preview": True},
            timeout=20,
        )
        print(f"[TELEGRAM] status={resp.status_code} len={len(msg)}")
        return 0 if resp.status_code == 200 else 1
    except Exception as exc:
        print(f"[WARN] Telegram send failed: {type(exc).__name__}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
