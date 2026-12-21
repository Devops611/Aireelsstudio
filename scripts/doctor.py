#!/usr/bin/env python3
"""Inspect a running Studio deployment without starting services or sending mail."""
import argparse
import json
import os
from pathlib import Path
import sys

SOURCE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE_ROOT))

import database
import readiness


def main(argv=None):
    parser = argparse.ArgumentParser(description="AI Reels Studio deployment doctor; local checks by default.")
    parser.add_argument("--network", action="store_true", help="Explicitly allow SMTP TLS/auth/NOOP, Stripe test GETs and S3 HeadBucket. No messages, charges, uploads or social posts.")
    parser.add_argument("--json", action="store_true", help="Print a sanitized JSON report.")
    args = parser.parse_args(argv)
    root = database.state_root()

    def existing_database():
        # Ordinary diagnostics must not create a new SQLite database/state tree.
        if not os.getenv("DATABASE_URL") and not (root / "accounts.sqlite").is_file():
            raise RuntimeError("Application database is not initialized")
        return database.connect(root / "accounts.sqlite")

    result = readiness.report(existing_database, root, network=args.network)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("AI Reels Studio deployment diagnostics")
        print("External probes: " + ("explicitly enabled (read-only)" if args.network else "disabled"))
        for check in result["checks"]:
            cache = " (cached)" if check["cached"] else ""
            print(f"[{check['status']}]{cache} {check['name']}: {check['detail']}")
        print("Local pilot ready: " + str(result["local_pilot_ready"]).lower())
        print("Pilot checks ready: " + str(result["ready_for_pilot"]).lower())
        print("Production configuration valid: " + str(result["production_config_valid"]).lower())
        print(result["scope_note"])
        for issue in result["configuration_issues"]:
            print(f"{issue['severity']}: {issue['message']}")
    return 0 if result["ready_for_pilot"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
