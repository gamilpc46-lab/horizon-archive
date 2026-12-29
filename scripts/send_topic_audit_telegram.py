"""
Horizon Archive - Zero-Cost Telegram Topic Audit Notifier
Reads the latest non-secret audit report/weights and sends a concise summary
to this repo's configured Telegram bot/chat without logging any credentials.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import requests

ROOT = Path(__file__).resolve().parent.parent
REPORT_CANDIDATES = [
    ROOT / "reports" / "topic_audit_latest.md",
    ROOT / "reports" / "topic_audit_summary.md",
]
WEIGHTS_PATH = ROOT / "config" / "topic_weights.json"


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


def _fmt_top_section(section: Dict[str, Any], label: str) -> str:
    if not section:
        return f"{label}: no data"
    eligible = section.get("eligible_videos", 0)
    langs = section.get("language_ranking") or []
    top_langs = ", ".join(
        f"{x.get('lang', '?').upper()}({x.get('total_views', 0):,}v)"
        for x in langs[:3]
    ) or "none"
    weights = section.get("topic_weights") or {}
    top_topics = ", ".join(
        f"{k} {v:.1%}" for k, v in list(weights.items())[:3]
    ) or "none"
    total_views = sum(int(x.get("total_views", 0) or 0) for x in langs)
    note = " | note: 0 recorded views" if eligible > 0 and total_views == 0 else ""
    return (
        f"• {label} ({eligible} videos{note})\n"
        f"  Top Langs: {top_langs}\n"
        f"  Top Topics: {top_topics}"
    )


def build_message(job_status: str) -> str:
    icon = "✅" if job_status.lower() == "success" else "⚠️"
    weights = _load_weights()
    report_path = _find_report()

    lines = [
        f"{icon} [Horizon Archive] Weekly Topic Audit ({job_status.upper()})",
    ]
    if weights:
        gen = weights.get("generated_at_utc", "")[:19].replace("T", " ")
        if gen:
            lines.append(f"🕒 {gen} UTC")
        lines.append(_fmt_top_section(weights.get("pages") or {}, "FB Pages"))
        lines.append(_fmt_top_section(weights.get("channels") or {}, "YT Channels"))

    if report_path:
        text = report_path.read_text(encoding="utf-8", errors="ignore")
        for line in text.splitlines():
            if line.startswith("- **Facebook Pages:**") or line.startswith("- **YouTube Channels:**"):
                lines.append(line.lstrip("- ").replace("**", ""))
    elif not weights:
        lines.append("Audit report/weights not generated (check workflow logs).")

    msg = "\n".join(lines)
    return msg[:3950]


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
        print(f"[TELEGRAM] status={resp.status_code}")
        return 0 if resp.status_code == 200 else 1
    except Exception as exc:
        print(f"[WARN] Telegram send failed: {type(exc).__name__}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
