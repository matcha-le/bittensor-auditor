# Recorded sample snapshot

`sample_snapshot.json` is real public Bittensor chain state recorded on
2026-12-20 from the Taoswap API (https://api.taoswap.org, no API key) with:

    python3 -m auditor record --netuids 1,8,64,120

It contains SN1 Apex, SN8 Vanta, SN64 Chutes, SN120 Affine (metagraph,
validator weight vectors, hyperparameters; identities trimmed to names) plus
the 142-subnet index. Provenance and record timestamp are inside the JSON.
Refresh it any time with the `record` command; `--sample` mode and the tests
run fully offline against it.
