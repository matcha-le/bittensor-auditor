# Demo Video Script — Subnet Health & Incentive Auditor (≤3:00)

Format: screen recording of terminal + dashboard. **Voiceover is generated
(agent TTS) — the owner does not speak on camera.** Record at 1080p, terminal
font large, dark theme. Each scene lists: time, screen action (exact command),
voiceover line. Total spoken words ≈ 380 ≈ 2:30 at normal TTS pace.

Pre-record checklist:
- `cd bittensor-auditor`, clear terminal, test `python3 -m auditor scan --sample`
- Have `dashboard/index.html` ready to open in a browser tab
- Optional live segment only if network is good that day; sample mode is the
  safe default and the script says so honestly.

---

**[0:00–0:20] Hook**
Screen: title card / repo README top with health chart.
VO: "Explorers show you a Bittensor metagraph. They don't audit it. Are
validators scoring independently? How concentrated is stake? How many miners
are dead weight? This is the Subnet Health and Incentive Auditor — read-only,
no wallet, no API key, zero dependencies."

**[0:20–0:45] Scan**
Screen: run `python3 -m auditor scan --sample`.
VO: "One command ranks subnets by a transparent health score. This is a real
snapshot recorded from public chain data on December 20th, so the demo runs
offline. Vanta leads at 62. Apex and Chutes trail — and the columns already
hint why: earning miners, dead miners, flagged weight pairs."

**[0:45–1:20] Deep audit — the finding**
Screen: run `python3 -m auditor audit --netuid 64 --sample`, scroll slowly
to alerts. Highlight the identical-weight-cluster alert.
VO: "Deep-auditing Chutes: only 6 percent of miners earn anything, 94 percent
look dead or inactive — and here's the headline. Thirteen of fourteen voters,
93 percent, submit near-identical weight vectors. We group duplicates into
clusters instead of spraying accusations, and we say it plainly: shared
scoring source, subnet-published weights, or copying — investigate, not
proof. That honesty is built into the statistics: a pair is only flagged when
relative shares are near-identical beyond normal consensus convergence."

**[1:20–1:50] Concentration + emissions**
Screen: run `python3 -m auditor audit --netuid 8 --sample`, highlight
validators line, emission line, cluster alerts.
VO: "On Vanta, two validators control over half the stake, the top validator
holds 47 percent, and one miner takes about 90 percent of incentive — the
classic burn-UID pattern. Concentration, emission split, Gini, Nakamoto
coefficient: every number printed with its inputs. No black box."

**[1:50–2:15] Dashboard + alerts**
Screen: open `dashboard/index.html`, scroll one card. Cut to terminal:
`python3 -m auditor audit --netuid 64 --sample --fail-on critical; echo exit:$?`
VO: "The same audit renders as a single static dashboard file you can host
anywhere. Alerts export as JSON lines, watch mode runs under cron, and a
fail-on gate returns exit code 2 — so incentive integrity can block a CI
pipeline. Telegram delivery works if you supply your own bot token; the tool
registers nothing and holds no credentials."

**[2:15–2:45] Live + tests + close**
Screen: `python3 -m auditor probe` (show Taoswap OK lines), then
`python3 -m unittest discover -s tests` (16 tests OK).
VO: "Live mode reads the same public endpoints with no key — probe shows
exactly which endpoints answer from your network. Sixteen automated tests
cover exact weight copies, independent validators, consensus convergence that
must not be flagged, whale concentration, and dead-miner categories. Pure
Python standard library, strictly read-only — there is no signing code in
the repo. Subnet Health and Incentive Auditor: the audit layer Bittensor
operators were missing. Thank you."

---

End card (2:45–3:00, silent or short VO): repo URL + "Track 2 — Tools &
Infrastructure" + health chart image `assets/demo-health-chart.png`.

Recording notes for owner:
- Voiceover: generate TTS from the VO lines above (agent can produce the
  audio file), then mux over the screen recording; or play TTS while
  recording. No on-camera speaking needed.
- If live network is flaky on recording day, stay in `--sample` mode and keep
  the probe shot only if Taoswap lines show OK.
- Upload (YouTube unlisted or HackQuest-accepted host) and paste the link
  into the submission — owner step.
