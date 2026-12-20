# Subnet Health & Incentive Auditor

**Bittensor subnet incentive audit from public, read-only data — no wallet,
no API key, no transactions, zero dependencies (Python 3.10+ stdlib).**

Built for the **2026 Bittensor Global Hackathon, Track 2: Tools &
Infrastructure** (monitoring / analytics / performance evaluation).

Explorers show you a metagraph. This tool *audits* it: Is validator stake
concentrated? Are validators actually scoring independently, or submitting
near-identical weight vectors? How many registered miners are dead weight?
Where does emission really go? It answers with a transparent health score,
evidence-carrying alerts, a CLI for CI/cron, and a static dashboard you can
host anywhere.

![Health chart from the recorded snapshot](assets/demo-health-chart.png)

## Quick start (offline demo, 10 seconds)

```bash
git clone <this-repo> && cd bittensor-auditor
python3 -m auditor scan --sample          # rank 4 recorded subnets
python3 -m auditor audit --netuid 64 --sample
python3 -m auditor dashboard --sample --out dashboard/index.html
python3 -m unittest discover -s tests -v  # 16 synthetic + sample tests
```

No install step, no dependencies. `--sample` uses a real snapshot recorded
from the public API on 2026-12-20 (SN1 Apex, SN8 Vanta, SN64 Chutes,
SN120 Affine + the 142-subnet index), so the demo works with no network.

## Live mode

```bash
python3 -m auditor probe                          # which endpoints answer from here?
python3 -m auditor audit --netuid 8 --live        # any netuid
python3 -m auditor scan --live --top 10           # top 10 by emission share
python3 -m auditor scan --live --netuids 1,8,64,120 --md report.md --json report.json
python3 -m auditor weights --netuid 8 --live      # full pairwise weight audit as JSON
python3 -m auditor record --netuids 1,8,64,120    # refresh the offline snapshot
```

### Data sources (verified live 2026-12-20)

| Source | Use | Auth |
|---|---|---|
| `https://api.taoswap.org/v2/subnets/` | subnet index, emission share | none |
| `https://api.taoswap.org/v2/subnets/{netuid}/` | detail, hyperparameters (activity cutoff, immunity, tempo) | none |
| `https://api.taoswap.org/metagraph/{netuid}/` | neurons: stake, vtrust, incentive, emission, axon, last update | none |
| `https://api.taoswap.org/metagraph/{netuid}/weights/` | validator weight vectors | none |
| `https://api.taoswap.org/network-stats/` | network totals (probe) | none |
| `https://entrypoint-finney.opentensor.ai:443` | official Subtensor RPC (probe + experimental direct-storage weights reader) | none |

Honest note: from the build environment the Taoswap endpoints answered in
~1–2 s while the public Subtensor RPC timed out (`probe` shows this rather
than hiding it). The auditor therefore treats Taoswap — an indexer of the
same on-chain state — as primary, and ships an experimental
`client.rpc_weights()` that reads `SubtensorModule.Weights(netuid, uid)`
storage directly (twox128 prefix, SCALE `Vec<(u16,u16)>` decode, hasher
candidates validated against the max-upscaled-u16 convention) for operators
who prefer trusting only their own node. That path is unit-tested for its
decoding helpers but was **not** verified against a live node from the build
environment; it is not used by default.

## What it computes

### Health score (0–100, transparent components)

| Component | Max | Inputs |
|---|---:|---|
| Validator decentralization | 25 | normalized HHI of validator stake, Nakamoto coefficient |
| Miner activity | 25 | earning-miner ratio (sqrt-scaled), likely-dead ratio |
| Weight independence | 25 | largest near-identical weight cluster share, flagged-pair density |
| Emission distribution | 15 | miner emission Gini (earning miners), top-10 share, owner share |
| Validator liveness | 10 | mean vtrust, stale validators (>4 tempos) |

Missing data **renormalizes** the score and reports `coverage_percent`
instead of silently scoring 0 or 100. Every component prints its inputs.

### Weight-copying / shared-scoring detection

Pairwise over validator weight vectors: cosine, Pearson, L1 distance of
relative shares, Jaccard support overlap, and *excess similarity* over each
validator's similarity to the stake-weighted consensus. A pair is flagged
only when shares are near-identical (tiny L1) **and** the pair is closer to
each other than to consensus — because on subnets where few miners earn,
honest validators legitimately converge. Near-duplicate vectors are grouped
into **clusters** (one finding, not N(N−1)/2 accusations), and a
leave-one-out consensus ("median follower") check catches lazy
consensus-copying. Severity is downgraded when the rewarded-miner set is
tiny. Findings are phrased as *"shared scoring source, subnet-published
weights, or copying — investigate, not proof."*

Real example from the recorded snapshot: on SN64, 13 of 14 voters (93%)
submit near-identical vectors; on SN8, a 7-validator cluster (44%) does.
That may be legitimate (a shared scoring service) — but it is exactly the
centralization an operator should see in one line, not discover by eyeballing
an explorer.

### Validator concentration
HHI + normalized HHI, effective validator count (1/HHI), Nakamoto
coefficient, top-1/3/10 stake share, stake Gini, top-validator table.

### Dead / inactive miners
Categories: earning · zero-emission-but-recent · stale beyond the subnet's
on-chain `activity_cutoff` · no registered axon + zero emission · new miners
still inside `immunity_period` (excluded from "dead"). Output is a triage
list with a UID sample — a miner can be alive but unrewarded.

### Emission summary
Alpha/TAO/USD totals split by validators/miners/owner, miner share, owner
share, withheld emission, miner Gini + top-10 share, top miners, and a
dominant-miner flag (incentive >50% often indicates a burn/sink UID, e.g.
SN8 UID 117 at ~90% in the snapshot).

### Alerts, watch mode, CI gate

```bash
python3 -m auditor watch --netuids 1,8,64 --live --interval 3600 --iterations 24 \
    --alerts-file alerts.jsonl
python3 -m auditor audit --netuid 64 --live --fail-on critical   # exit 2 in CI
python3 -m auditor audit --netuid 8 --live --config examples/thresholds.json
```

Alerts are severity-ranked, evidence-carrying, dedupe-keyed, appended as
JSONL. Telegram delivery is optional and only activates if **you** supply
`TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` environment variables and pass
`--telegram`; the tool registers nothing and contains no credentials.

## Demo output (recorded snapshot, 2026-12-20)

```text
$ python3 -m auditor scan --sample
  SN name                   health grade  HHI-n  nak  earn%  dead% flagged alerts
   8 Vanta                    62.2     C  0.263    2    41%    59%      22      8
 120 Affine                   58.9     C  1.000    1    62%    36%       0      3
  64 Chutes                   42.6     D  0.163    2     6%    94%      78      7
   1 Apex                     41.3     D  0.580    1     1%    99%      11     10
```

Static dashboard: open `dashboard/index.html` (regenerate any time with the
`dashboard` command; single self-contained file, no external assets, works
from `file://` or any static host).

## Architecture

```text
auditor/
  client.py    public data access + normalization; probe; experimental RPC
               storage reader (twox128/xxhash64 + SCALE decode, stdlib only)
  analysis.py  pure audit logic: concentration, dead miners, emissions,
               weight-copying clusters, health score, alerts. No I/O.
  report.py    terminal / Markdown / static-HTML rendering; alert sinks
               (JSONL file, optional user-supplied Telegram)
  cli.py       audit · scan · weights · probe · record · dashboard · watch
data/sample_snapshot.json   recorded real snapshot for offline demo/tests
tests/test_analysis.py      synthetic cases: exact weight copy, independent
                            validators, consensus convergence (not flagged),
                            whale concentration, dead-miner categories,
                            health/coverage, SCALE + twox vectors, CLI smoke
```

Design choices: stdlib-only so it runs anywhere Python does (validator
boxes, CI, a laptop); analysis is pure functions over a normalized snapshot
so other indexers/RPCs can be adapted in `client.py` without touching the
audit logic; everything is read-only by construction — there is no signing
code in the repo at all.

## Limitations (honest)

- **Similarity ≠ proof of copying.** Shared scoring services and
  subnet-published canonical weights produce identical vectors legitimately.
  The tool surfaces clusters with evidence; humans judge intent. Commit-reveal
  status is reported because it changes how copying could happen.
- **Snapshot, not history.** One epoch's weights can coincide; repeated
  `watch` runs / recorded snapshots over time are the way to confirm a
  pattern. No historical backfill is included.
- **Indexer trust.** Default data comes from the Taoswap indexer mirroring
  chain state; cross-check critical findings on an explorer or your own
  subtensor node (experimental direct-RPC reader included, unverified live
  from the build environment — see above).
- **Health score is a heuristic**, calibrated so components are comparable,
  not an official metric. Thresholds are configurable; inputs are always
  printed so you can disagree with the score and still use the evidence.
- **"Likely dead" is triage.** Zero emission + stale/no-axon can also mean a
  miner between registrations or deliberately idle.
- Emission USD values inherit the indexer's price feed at snapshot time.
- Not investment advice. Subnet names/identities are third-party on-chain
  text, printed escaped in HTML.

## Roadmap

Historical weight-cluster tracking across epochs · bond-matrix analysis ·
per-validator copy-lag timing (who sets weights first after reveal) ·
direct-RPC metagraph reader verified against a local subtensor node ·
alert webhooks (generic) · subnet-owner report cards for deregistration risk.

## License

MIT. Data: public Bittensor chain state via the Taoswap API (no key);
recorded snapshot provenance is inside `data/sample_snapshot.json`.
