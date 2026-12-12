#!/usr/bin/env python3
"""Run the same BSD-backed full Telegram replay engine for Esteghlal vs Neftchi."""
from replay_arsenal_real_madrid import main


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        import sys
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
