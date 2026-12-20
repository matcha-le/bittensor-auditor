"""CLI: audit / scan / weights / probe / record / dashboard / watch.

Examples:
  python -m auditor audit --netuid 1 --live
  python -m auditor audit --netuid 64 --sample --json out.json --md out.md
  python -m auditor scan --live --top 10
  python -m auditor scan --sample
  python -m auditor weights --netuid 8 --live
  python -m auditor probe
  python -m auditor record --netuids 1,8,64,120
  python -m auditor dashboard --sample --out dashboard/index.html
  python -m auditor watch --netuids 1,64 --live --interval 3600 --iterations 24 \
      --alerts-file alerts.jsonl        # Telegram too, iff env token/chat set

Exit codes: 0 ok · 1 data/usage error · 2 --fail-on severity reached.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import client
from .analysis import audit_subnet, detect_weight_copying
from .report import (render_dashboard, render_markdown, render_scan_text,
                     render_text, send_telegram, write_alerts_jsonl)

SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "warn": 2, "low": 1}


def _parse_netuids(text):
    return [int(x) for x in str(text).split(",") if x.strip()]


def _load_snapshots(args, netuids):
    if args.live:
        return [client.fetch_subnet(n) for n in netuids]
    sample = client.load_sample()
    return [client.sample_subnet(sample, n) for n in netuids]


def _thresholds(args):
    if getattr(args, "config", None):
        data = json.loads(Path(args.config).read_text())
        return data.get("thresholds", data)
    return None


def _emit_reports(args, reports):
    if getattr(args, "json", None):
        Path(args.json).write_text(json.dumps(reports, indent=2, default=str))
        print(f"wrote {args.json}")
    if getattr(args, "md", None):
        Path(args.md).write_text(render_markdown(reports))
        print(f"wrote {args.md}")
    if getattr(args, "html", None):
        Path(args.html).parent.mkdir(parents=True, exist_ok=True)
        Path(args.html).write_text(render_dashboard(reports))
        print(f"wrote {args.html}")
    alerts = [a for r in reports for a in r["alerts"]]
    if getattr(args, "alerts_file", None) and alerts:
        n = write_alerts_jsonl(alerts, args.alerts_file)
        print(f"appended {n} alert(s) to {args.alerts_file}")
    if getattr(args, "telegram", False) and alerts:
        print("telegram:", "sent" if send_telegram(alerts) else
              "skipped (set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)")
    if getattr(args, "fail_on", None):
        worst = max((SEVERITY_RANK.get(a["severity"], 0) for a in alerts), default=0)
        if worst >= SEVERITY_RANK[args.fail_on]:
            return 2
    return 0


def _add_source(p, default_live=False):
    g = p.add_mutually_exclusive_group()
    g.add_argument("--live", action="store_true", default=default_live,
                   help="fetch live public data (Taoswap API, no key)")
    g.add_argument("--sample", action="store_true",
                   help="use recorded offline snapshot in data/sample_snapshot.json")
    p.add_argument("--config", help="JSON file with alert threshold overrides")
    p.add_argument("--json", help="write full report JSON here")
    p.add_argument("--md", help="write Markdown report here")
    p.add_argument("--html", help="write static dashboard HTML here")
    p.add_argument("--alerts-file", help="append alerts as JSONL here")
    p.add_argument("--telegram", action="store_true",
                   help="also send alerts via Telegram iff TELEGRAM_BOT_TOKEN/"
                        "TELEGRAM_CHAT_ID env vars are set (user-supplied)")
    p.add_argument("--fail-on", choices=sorted(SEVERITY_RANK),
                   help="exit 2 if any alert reaches this severity (CI gate)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="auditor",
        description="Subnet Health & Incentive Auditor — read-only Bittensor "
                    "subnet audit from public data. No wallet, no API key.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("audit", help="audit one subnet in detail")
    p.add_argument("--netuid", type=int, required=True)
    _add_source(p)

    p = sub.add_parser("scan", help="rank several subnets by health")
    p.add_argument("--netuids", help="comma list, e.g. 1,8,64 (default: sample set, "
                                     "or top-N by emission with --live --top)")
    p.add_argument("--top", type=int, default=10,
                   help="with --live and no --netuids: top N subnets by emission share")
    _add_source(p)

    p = sub.add_parser("weights", help="weight-copying detail for one subnet")
    p.add_argument("--netuid", type=int, required=True)
    _add_source(p)

    sub.add_parser("probe", help="check which public endpoints answer from here")

    p = sub.add_parser("record", help="record a fresh offline sample snapshot (live)")
    p.add_argument("--netuids", default="1,8,64,120")
    p.add_argument("--out", default=str(client.SAMPLE_PATH))

    p = sub.add_parser("dashboard", help="build the static HTML dashboard")
    p.add_argument("--netuids", help="comma list (default: sample set / top with --live)")
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--out", default="dashboard/index.html")
    _add_source(p)

    p = sub.add_parser("watch", help="repeat audits, append alerts (cron-friendly)")
    p.add_argument("--netuids", required=True)
    p.add_argument("--interval", type=int, default=3600, help="seconds between rounds")
    p.add_argument("--iterations", type=int, default=1)
    _add_source(p)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "probe":
            for row in client.probe():
                mark = "OK " if row["ok"] else "FAIL"
                print(f"[{mark}] {row['endpoint']:<32} {row['ms']:>6} ms  {row['detail']}")
            return 0

        if args.cmd == "record":
            netuids = _parse_netuids(args.netuids)
            subnets = [client.fetch_subnet(n) for n in netuids]
            index = client.fetch_subnet_index()
            payload = {
                "provenance": ("Recorded from the public Taoswap API "
                               "(https://api.taoswap.org, no API key) by "
                               "`python -m auditor record`. Real on-chain state "
                               "at record time; identities trimmed to names."),
                "recorded_at": subnets[0]["recorded_at"] if subnets else None,
                "subnet_index": index, "subnets": subnets,
            }
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(payload))
            print(f"recorded {len(subnets)} subnet(s) + index of {len(index)} -> {args.out}")
            return 0

        # default to sample when neither flag given (offline-safe demo)
        if not args.live and not args.sample:
            args.sample = True

        if args.cmd in ("audit", "weights"):
            snapshot = _load_snapshots(args, [args.netuid])[0]
            if args.cmd == "weights":
                result = detect_weight_copying(snapshot.get("weights") or [])
                print(json.dumps(result, indent=2, default=str))
                return 0
            report = audit_subnet(snapshot, _thresholds(args))
            print(render_text(report))
            return _emit_reports(args, [report])

        if args.cmd in ("scan", "dashboard", "watch"):
            if args.cmd == "watch":
                netuids = _parse_netuids(args.netuids)
            elif args.netuids:
                netuids = _parse_netuids(args.netuids)
            elif args.live:
                index = [r for r in client.fetch_subnet_index() if r["netuid"]]
                index.sort(key=lambda r: -(r["emission_percent"] or 0))
                netuids = [r["netuid"] for r in index[:args.top]]
            else:
                netuids = [s["netuid"] for s in client.load_sample().get("subnets") or []]

            exit_code = 0
            rounds = args.iterations if args.cmd == "watch" else 1
            for i in range(rounds):
                snapshots = _load_snapshots(args, netuids)
                reports = [audit_subnet(s, _thresholds(args)) for s in snapshots]
                print(render_scan_text(reports))
                if args.cmd == "dashboard":
                    args.html = args.out
                exit_code = _emit_reports(args, reports) or exit_code
                if i + 1 < rounds:
                    time.sleep(args.interval)
            return exit_code
    except client.DataError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
