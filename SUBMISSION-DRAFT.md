# HackQuest Submission Draft — 2026 Bittensor Global Hackathon

> Draft only. Account registration, team creation, repo publication and the
> actual submit are done by the project owner in the browser. Nothing here
> has been submitted. Verify prize split / deadline on the HackQuest page at
> submit time (vetting notes: deadline 19 Jan 2027 22:59 WIB; Track 2 pool
> $3,000 USDC).

## Project name
Subnet Health & Incentive Auditor

## Track
Track 2 — Tools & Infrastructure (monitoring & analytics / performance evaluation)

## One-liner
A zero-dependency, read-only auditor that turns public Bittensor metagraph,
weight and emission data into a transparent subnet health score, weight-copying
cluster detection, validator-concentration and dead-miner analysis, alerts,
and a static dashboard — no wallet, no API key.

## Overview (paste-ready)
Explorers show a metagraph; they don't audit it. Subnet Health & Incentive
Auditor reads public on-chain state (metagraph, validator weight vectors,
emissions, subnet hyperparameters) and answers the questions operators,
validators, miners and delegators actually ask:

- **Are validators scoring independently?** Pairwise weight-vector analysis
  (cosine, Pearson, L1 of relative shares, support Jaccard, excess similarity
  over the stake-weighted consensus) groups near-identical vectors into
  clusters and runs a leave-one-out "median follower" check. In our recorded
  2026-12-20 snapshot, 13 of 14 voters on SN64 (93%) and a 7-validator cluster
  on SN8 (44%) submit near-identical weights — surfaced in one line with
  evidence, phrased honestly as "shared scoring source, subnet-published
  weights, or copying — investigate, not proof."
- **How concentrated is validator stake?** Normalized HHI, effective
  validator count, Nakamoto coefficient, top-1/3/10 share, stake Gini.
- **How many miners are dead weight?** Earning vs zero-emission vs stale
  beyond the subnet's on-chain activity cutoff vs no-axon, with new miners
  inside their immunity period excluded.
- **Where does emission go?** Alpha/TAO/USD split across
  validators/miners/owner, miner Gini and top-10 share, withheld emission,
  dominant/burn-UID flag.
- **One transparent health score (0–100)** from five printed components,
  renormalized over available data with a coverage percentage — never a
  black box.

Deliverables: a CLI (`audit`, `scan`, `weights`, `probe`, `record`,
`dashboard`, `watch`) with JSON/Markdown export, JSONL alerts, an optional
user-supplied Telegram sink, and a CI exit-code gate; a single-file static
HTML dashboard; a recorded real snapshot so the demo runs offline; and 16
automated tests over synthetic weight-copying, concentration and dead-miner
cases. Pure Python stdlib — runs on a validator box, in CI, or on a laptop
with no install step. Strictly read-only: there is no signing code in the
repo, no wallet, no API key, no transactions.

## Short pitch / go-to-market
Every subnet team, validator and delegator needs incentive-integrity
monitoring, and today they eyeball explorers. This is the audit layer:
subnet owners get a report card before deregistration risk bites, validators
prove independent scoring (or catch a broken shared scorer), delegators see
concentration before staking. Free open-source core; natural extensions are
historical cluster tracking across epochs, copy-lag timing after
commit-reveal, bond-matrix analysis, and hosted alerting for teams that
don't want to run cron. Zero-dependency and read-only makes it trivially
adoptable in existing validator/CI infrastructure.

## Deliverables checklist (HackQuest requirements)
- [x] Project overview + track selection — this document
- [x] Open-source repo with setup instructions + technical docs — `README.md`
      (repo publication: owner step)
- [x] Working prototype/PoC — CLI + dashboard, live mode verified against
      public endpoints 2026-12-20; offline recorded snapshot included
- [x] Demo video / live walkthrough — script in `DEMO-SCRIPT.md` (≤3 min,
      agent voiceover; recording/upload: owner step)
- [x] Short pitch — above
- [x] Tests — `python3 -m unittest discover -s tests -v` (16 tests)
- [ ] HackQuest account/team registration + submit — owner, browser
- [ ] Public GitHub repo URL — owner (push this folder)
- [ ] Demo video file/URL — record per script, upload, paste link

## Honest limitations (include in submission; judges respect this)
Similarity is not proof of copying (shared scoring services are legitimate);
single-snapshot analysis, history via repeated watch/record runs; default
data via the Taoswap public indexer with an experimental direct-RPC storage
reader included (decoding unit-tested, not live-verified from the build
environment because the public RPC timed out there — `probe` shows endpoint
reachability honestly); health score is a documented heuristic with printed
inputs and configurable thresholds.

## Suggested tags
monitoring, analytics, validator-tools, incentive-audit, weight-copying,
metagraph, dashboard, cli, read-only
