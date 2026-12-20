"""Rendering: terminal text, Markdown, static HTML dashboard, alert sinks."""
from __future__ import annotations

import html
import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def _pct(x, digits=1):
    return "n/a" if x is None else f"{x * 100:.{digits}f}%"


def render_text(r: dict) -> str:
    h, c, a, e = r["health"], r["concentration"], r["miner_activity"], r["emissions"]
    w, lv = r["weight_copying"], r["validator_liveness"]
    lines = [
        f"SN{r['netuid']} {r['name'] or ''} — health {h['score']}/100 ({h['grade']}, "
        f"coverage {h['coverage_percent']}%)",
        f"  source: {r.get('source')}  block: {r.get('current_block')}  "
        f"commit-reveal: {r.get('commit_reveal')}",
        "  components: " + ", ".join(
            f"{k} {v['points']}/{v['max']}" for k, v in h["components"].items()),
        f"  validators: {c['validator_count']}  HHI(norm) {c['hhi_normalized']:.3f}  "
        f"effective {c['effective_validators']}  nakamoto {c['nakamoto_coefficient']}  "
        f"top1 {_pct(c['top1_share'])} top3 {_pct(c['top3_share'])}",
        f"  miners: {a['miner_count']}  earning {a['earning']} ({_pct(a['earning_ratio'], 0)})  "
        f"likely-dead {a['likely_dead']} ({_pct(a['likely_dead_ratio'], 0)})  "
        f"new-in-immunity {a['new_within_immunity']}",
        f"  emission: {e['total']['emission_alpha']:.4f} alpha "
        f"({e['total']['emission_tao']:.6f} TAO, ${e['total']['emission_usd']:.2f})  "
        f"miner share {_pct(e['miner_share_of_emission'], 0)}  "
        f"owner share {_pct(e['owner_share_of_emission'], 0)}  "
        f"miner gini {e['miner_emission_gini']:.3f}  top10 {_pct(e['miner_emission_top10_share'], 0)}",
    ]
    if w.get("available"):
        lines.append(
            f"  weights: {w['validators_with_weights']} validators, "
            f"{w['rewarded_miners']} rewarded miners, median pair cosine "
            f"{w['median_pair_cosine']:.4f}, flagged pairs {len(w['flagged'])}")
        for f in w["flagged"][:5]:
            lines.append(f"    [{f['severity']}] validators {f['validator_a']} & "
                         f"{f['validator_b']} cosine {f['cosine']:.4f} L1 {f['l1']:.4f} "
                         f"— {f['reason']}")
    else:
        lines.append(f"  weights: unavailable ({w.get('reason')})")
    lines.append(f"  vtrust mean {lv['mean_vtrust']}  stale validators "
                 f"{len(lv['stale_validators'])}")
    if r["alerts"]:
        lines.append("  alerts:")
        for al in r["alerts"]:
            lines.append(f"    [{al['severity']}] {al['code']}: {al['message']}")
    else:
        lines.append("  alerts: none")
    return "\n".join(lines)


def render_scan_text(reports) -> str:
    rows = sorted(reports, key=lambda r: -r["health"]["score"])
    out = [f"{'SN':>4} {'name':<22} {'health':>6} {'grade':>5} {'HHI-n':>6} "
           f"{'nak':>4} {'earn%':>6} {'dead%':>6} {'flagged':>7} {'alerts':>6}"]
    for r in rows:
        out.append(
            f"{r['netuid']:>4} {(r['name'] or '')[:22]:<22} {r['health']['score']:>6} "
            f"{r['health']['grade']:>5} {r['concentration']['hhi_normalized']:>6.3f} "
            f"{r['concentration']['nakamoto_coefficient']:>4} "
            f"{r['miner_activity']['earning_ratio'] * 100:>5.0f}% "
            f"{r['miner_activity']['likely_dead_ratio'] * 100:>5.0f}% "
            f"{len(r['weight_copying'].get('flagged', [])):>7} {len(r['alerts']):>6}")
    return "\n".join(out)


def render_markdown(reports) -> str:
    parts = ["# Subnet Health & Incentive Audit",
             f"_Generated {datetime.now(timezone.utc).isoformat(timespec='seconds')} — "
             "read-only, public data, no wallet._", "",
             "| SN | Name | Health | Grade | HHI(norm) | Nakamoto | Earning miners | Likely dead | Flagged weight pairs |",
             "|---:|---|---:|:--:|---:|---:|---:|---:|---:|"]
    for r in sorted(reports, key=lambda x: -x["health"]["score"]):
        parts.append(
            f"| {r['netuid']} | {r['name'] or ''} | {r['health']['score']} | "
            f"{r['health']['grade']} | {r['concentration']['hhi_normalized']:.3f} | "
            f"{r['concentration']['nakamoto_coefficient']} | "
            f"{_pct(r['miner_activity']['earning_ratio'], 0)} | "
            f"{_pct(r['miner_activity']['likely_dead_ratio'], 0)} | "
            f"{len(r['weight_copying'].get('flagged', []))} |")
    for r in reports:
        parts += ["", f"## SN{r['netuid']} {r['name'] or ''}", "", "```",
                  render_text(r), "```"]
    parts += ["", "## Method & limits", "",
              "Health = transparent weighted components (see README). "
              "Weight-copying flags require near-identical relative shares beyond "
              "consensus convergence; similarity alone is not proof of copying, "
              "especially where few miners earn. 'Likely dead' miners are a triage "
              "list, not a verdict. This is an audit aid, not investment advice."]
    return "\n".join(parts) + "\n"


# --------------------------------------------------------------------------- #
# Static dashboard (single self-contained HTML file, no external assets)
# --------------------------------------------------------------------------- #
def _bar(label, value, maximum, suffix=""):
    pct = max(0.0, min(100.0, 100 * value / maximum)) if maximum else 0
    return (f'<div class="bar-row"><span>{html.escape(label)}</span>'
            f'<div class="bar"><i style="width:{pct:.1f}%"></i></div>'
            f'<b>{value}{suffix}</b></div>')


def render_dashboard(reports, title="Subnet Health & Incentive Auditor") -> str:
    cards = []
    for r in sorted(reports, key=lambda x: -x["health"]["score"]):
        h, c, a, e, w = (r["health"], r["concentration"], r["miner_activity"],
                         r["emissions"], r["weight_copying"])
        comp = "".join(_bar(k.replace("_", " "), v["points"], v["max"],
                            f"/{v['max']}") for k, v in h["components"].items())
        alerts = "".join(
            f'<li><span class="sev {html.escape(al["severity"])}">{html.escape(al["severity"])}</span> '
            f'{html.escape(al["message"])}</li>' for al in r["alerts"]) or "<li>No alerts.</li>"
        flagged = "".join(
            f"<tr><td>{f['validator_a']} ↔ {f['validator_b']}</td><td>{f['cosine']:.4f}</td>"
            f"<td>{f['l1']:.4f}</td><td>{html.escape(str(f['severity']))}</td></tr>"
            for f in w.get("flagged", [])) or '<tr><td colspan="4">No flagged pairs.</td></tr>'
        cards.append(f"""
<section class="card">
  <header><h2>SN{r['netuid']} · {html.escape(r['name'] or '')}</h2>
    <div class="score">{h['score']}<small>/100 {h['grade']}</small></div></header>
  <p class="meta">source {html.escape(str(r.get('source')))} · block {r.get('current_block')}
     · commit-reveal {r.get('commit_reveal')} · coverage {h['coverage_percent']}%</p>
  {comp}
  <div class="grid">
    <div><h3>Validator concentration</h3>
      <p>{c['validator_count']} validators · HHI(norm) {c['hhi_normalized']:.3f} ·
      effective {c['effective_validators']} · nakamoto {c['nakamoto_coefficient']}<br>
      top1 {_pct(c['top1_share'])} · top3 {_pct(c['top3_share'])} · top10 {_pct(c['top10_share'])}</p></div>
    <div><h3>Miner activity</h3>
      <p>{a['miner_count']} miners · earning {a['earning']} ({_pct(a['earning_ratio'], 0)}) ·
      likely dead {a['likely_dead']} ({_pct(a['likely_dead_ratio'], 0)}) ·
      new in immunity {a['new_within_immunity']}</p></div>
    <div><h3>Emission</h3>
      <p>{e['total']['emission_alpha']:.4f} alpha · {e['total']['emission_tao']:.6f} TAO ·
      ${e['total']['emission_usd']:.2f}<br>miner share {_pct(e['miner_share_of_emission'], 0)} ·
      owner {_pct(e['owner_share_of_emission'], 0)} · miner gini {e['miner_emission_gini']:.3f} ·
      top10 miners {_pct(e['miner_emission_top10_share'], 0)}</p></div>
    <div><h3>Weight independence</h3>
      <p>{w.get('validators_with_weights', 0)} validators with weights ·
      {w.get('rewarded_miners', 0)} rewarded miners · median pair cosine
      {w.get('median_pair_cosine')}</p>
      <table><tr><th>pair</th><th>cosine</th><th>L1</th><th>severity</th></tr>{flagged}</table></div>
  </div>
  <h3>Alerts</h3><ul class="alerts">{alerts}</ul>
</section>""")
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
 body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#0b1020;color:#e8ecf8;margin:0;padding:24px}}
 h1{{margin:0 0 4px}} .sub{{color:#9aa7c7;margin:0 0 20px}}
 .card{{background:#141b33;border:1px solid #26325c;border-radius:14px;padding:18px 20px;margin:0 0 18px}}
 .card header{{display:flex;justify-content:space-between;align-items:center}}
 .score{{font-size:34px;font-weight:700}} .score small{{font-size:14px;color:#9aa7c7}}
 .meta{{color:#9aa7c7;font-size:13px}} .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}}
 .bar-row{{display:grid;grid-template-columns:190px 1fr 70px;gap:10px;align-items:center;margin:4px 0;font-size:13px}}
 .bar{{background:#26325c;border-radius:6px;height:10px}} .bar i{{display:block;height:10px;border-radius:6px;background:#5eead4}}
 table{{border-collapse:collapse;font-size:13px}} td,th{{border-bottom:1px solid #26325c;padding:3px 8px;text-align:left}}
 .sev{{padding:1px 7px;border-radius:99px;font-size:11px;background:#334155}}
 .sev.critical,.sev.high{{background:#7f1d1d}} .sev.warn,.sev.medium{{background:#713f12}}
 footer{{color:#9aa7c7;font-size:13px;max-width:900px}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<p class="sub">Bittensor subnet incentive audit from public read-only data · generated {generated} ·
no wallet, no API key, no transactions.</p>
{''.join(cards)}
<footer><b>How to read this:</b> health is a transparent weighted score (components above).
Weight-copying flags require near-identical relative shares beyond consensus convergence —
similarity alone is not proof of copying, especially where few miners earn.
“Likely dead” miners are a triage list (zero emission + stale/no axon, immunity excluded),
not a verdict. Audit aid only, not investment advice.</footer>
</body></html>
"""


# --------------------------------------------------------------------------- #
# Alert sinks: JSONL file + optional Telegram (only if the user supplies a
# bot token/chat id via environment; nothing is registered by this tool)
# --------------------------------------------------------------------------- #
def write_alerts_jsonl(alerts, path) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with path.open("a", encoding="utf-8") as fh:
        for al in alerts:
            fh.write(json.dumps({"at": stamp, **al}, default=str) + "\n")
    return len(alerts)


def send_telegram(alerts, token=None, chat_id=None) -> bool:
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id or not alerts:
        return False
    text = "Subnet Health Auditor alerts\n" + "\n".join(
        f"[{a['severity']}] SN{a['netuid']} {a['subnet'] or ''}: {a['message']}"
        for a in alerts[:20])
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps({"chat_id": chat_id, "text": text}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status == 200
