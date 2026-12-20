"""
Horizon Archive - Engine Execution CLI Entrypoint
Supports per-language 6-hour early pre-rendering across country prime-time slots:
- Alternating Long-Video Rotation by Target Publish Day (BDT UTC+6):
    Sat, Mon, Wed, Fri -> 8-12 min Medium Documentary
    Sun, Tue, Thu -> 30-40 min Deep-Dive Mega Documentary
- Supports --lang + --slot (short1, short2, short3, long) OR legacy --mode + --region.
"""

import argparse
from datetime import datetime, timezone, timedelta
from engine.pipeline import (
    pipeline,
    get_schedule_plan,
    get_target_publish_utc,
    get_long_mode_for_publish_utc,
)


def main():
    parser = argparse.ArgumentParser(description="Horizon Archive Autonomous Video Engine")
    parser.add_argument(
        "--mode",
        choices=["short", "medium", "deep_dive", "long", "auto"],
        default="auto",
        help="Video format",
    )
    parser.add_argument(
        "--region",
        choices=["auto", "all", "asia", "west", "en"],
        default="auto",
        help="Target channel region subset (legacy/manual)",
    )
    parser.add_argument(
        "--lang",
        choices=["en", "es", "de", "fr", "pt", "ja", "ko", ""],
        default="",
        help="Target single language prime-time slot",
    )
    parser.add_argument(
        "--slot",
        choices=["short1", "short2", "short3", "long", "auto"],
        default="auto",
        help="Daily prime-time slot type",
    )
    parser.add_argument("--topic", type=str, default=None, help="Optional custom topic")
    args = parser.parse_args()

    utc_now = datetime.now(timezone.utc)
    bst_now = utc_now + timedelta(hours=6)
    print(f"[*] Engine Boot: UTC={utc_now.strftime('%A %H:%M')} | BST={bst_now.strftime('%A %I:%M %p')}")

    target_lang = args.lang.strip().lower() or None
    slot = args.slot if args.slot != "auto" else None

    if target_lang:
        active_slot = slot or ("long" if args.mode in ("medium", "deep_dive", "long") else "short1")
        target_sched = get_target_publish_utc(target_lang, active_slot, utc_now)
        if active_slot == "long":
            auto_mode = get_long_mode_for_publish_utc(target_sched or utc_now)
        else:
            auto_mode = "short"
        selected_mode = auto_mode if args.mode == "auto" else args.mode
        selected_region = target_lang
    else:
        auto_mode, auto_region, target_sched = get_schedule_plan(utc_now)
        selected_mode = auto_mode if args.mode == "auto" else args.mode
        selected_region = auto_region if args.region == "auto" else args.region
        active_slot = slot or ("long" if selected_mode != "short" else "short1")

    sched_bdt = (target_sched + timedelta(hours=6)).strftime("%a %Y-%m-%d %H:%M BDT") if target_sched else "IMMEDIATE LIVE"
    print(
        f"[*] Execution Plan -> Mode: {selected_mode.upper()} | Target: {selected_region.upper()} | "
        f"Slot: {active_slot} | Launch: {sched_bdt}"
    )

    if selected_mode in ["medium", "long"]:
        result = pipeline.run_medium_video_pipeline(
            custom_topic=args.topic, region=selected_region, target_schedule_utc=target_sched, target_lang=target_lang
        )
    elif selected_mode == "deep_dive":
        result = pipeline.run_deep_dive_video_pipeline(
            custom_topic=args.topic, region=selected_region, target_schedule_utc=target_sched, target_lang=target_lang
        )
    else:
        result = pipeline.run_shorts_pipeline(
            custom_topic=args.topic, region=selected_region, target_schedule_utc=target_sched, target_lang=target_lang, slot=active_slot
        )

    print("\nResult Summary:")
    print(f"Status: {result.get('status')}")
    print(f"Primary Video: {result.get('video_path')}")
    if result.get("thumbnail_path"):
        print(f"Thumbnail: {result.get('thumbnail_path')}")


if __name__ == "__main__":
    main()
