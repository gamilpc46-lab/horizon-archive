"""
Horizon Archive - Scheduled First-Comment Queue Runner
Executes safely in standalone workflows or pipeline hooks.
"""

from engine.comments_manager import process_pending_comments


def main():
    stats = process_pending_comments()
    print(
        f"[*] Comment Queue Summary -> checked={stats['checked']} | posted={stats['posted']} "
        f"| deferred={stats['deferred']} | retried={stats['retried']} "
        f"| dropped={stats['dropped']} | alerted={stats['alerted']}"
    )


if __name__ == "__main__":
    main()
