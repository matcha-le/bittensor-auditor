"""Synthetic tests: weight-copying, concentration, dead miners, emissions,
health score, SCALE/twox helpers, sample snapshot, CLI smoke.

Run: python -m unittest discover -s tests -v   (stdlib only)
"""
import json
import struct
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from auditor import client
from auditor.analysis import (audit_subnet, cosine, detect_weight_copying,
                              gini, hhi, miner_activity, nakamoto,
                              normalized_hhi, validator_concentration)


def weights(uid, shares, stake=1000.0, start=100):
    return {"uid": uid, "hotkey": f"5Fake{uid}", "name": f"val{uid}",
            "stake": stake, "last_update": 10,
            "entries": [{"uid": start + i, "weight": int(s * 65535), "share": s}
                        for i, s in enumerate(shares)]}


def neuron(uid, *, validator=False, owner=False, stake=0.0, incentive=0.0,
           emission=0.0, ip="1.2.3.4", last_update=10, registered=0,
           vtrust=0.95):
    return {"uid": uid, "type": "validator" if validator else "miner",
            "is_validator": validator, "is_owner": owner, "stake": stake,
            "vtrust": vtrust if validator else 0.0, "incentive": incentive,
            "emission": emission, "emission_tao": emission * 0.01,
            "emission_usd": emission * 2.0, "emission_withheld": 0.0,
            "hotkey": f"5Fake{uid}", "name": None, "ip": ip,
            "last_update": last_update, "block_at_registration": registered,
            "status": "ACTIVE"}


def snapshot(neurons, w=None, **kw):
    base = {"netuid": 999, "name": "Synthetic", "tempo": 360,
            "activity_cutoff": 5000, "immunity_period": 5000,
            "current_block": 100000, "price_tao": 0.01,
            "emission_percent": 1.0, "commit_reveal": True,
            "neurons": neurons, "weights": w or [], "source": "synthetic"}
    base.update(kw)
    return base


class TestWeightCopying(unittest.TestCase):
    def test_exact_copy_flagged_critical_and_clustered(self):
        vec = [0.4, 0.25, 0.15, 0.1, 0.05, 0.03, 0.02]
        w = [weights(1, vec), weights(2, list(vec)),
             weights(3, [0.05, 0.1, 0.4, 0.2, 0.15, 0.06, 0.04]),
             weights(4, [0.02, 0.03, 0.05, 0.1, 0.15, 0.25, 0.4])]
        r = detect_weight_copying(w)
        pair = [p for p in r["pairs"] if {p["validator_a"], p["validator_b"]} == {1, 2}][0]
        self.assertEqual(pair["severity"], "critical")
        self.assertAlmostEqual(pair["cosine"], 1.0, places=6)
        self.assertEqual(r["identical_clusters"][0]["validators"], [1, 2])

    def test_independent_validators_not_flagged(self):
        w = [weights(1, [0.7, 0.2, 0.1, 0, 0, 0, 0, 0]),
             weights(2, [0, 0, 0.1, 0.2, 0.7, 0, 0, 0]),
             weights(3, [0, 0, 0, 0, 0.1, 0.2, 0.7, 0]),
             weights(4, [0.25, 0, 0.25, 0, 0.25, 0, 0.25, 0])]
        r = detect_weight_copying(w)
        self.assertEqual(r["flagged"], [])
        self.assertEqual(r["identical_clusters"], [])

    def test_consensus_convergence_not_critical(self):
        # Similar taste, clearly different relative shares: honest convergence.
        w = [weights(1, [0.50, 0.30, 0.20, 0.0, 0.0, 0.0, 0.0, 0.0]),
             weights(2, [0.34, 0.33, 0.33, 0.0, 0.0, 0.0, 0.0, 0.0]),
             weights(3, [0.60, 0.20, 0.10, 0.10, 0.0, 0.0, 0.0, 0.0]),
             weights(4, [0.45, 0.25, 0.15, 0.15, 0.0, 0.0, 0.0, 0.0])]
        r = detect_weight_copying(w)
        self.assertFalse(any(p["severity"] == "critical" for p in r["pairs"]))

    def test_tiny_rewarded_set_downgrades(self):
        vec = [0.6, 0.3, 0.1]
        w = [weights(1, vec), weights(2, [0.61, 0.29, 0.10]),
             weights(3, [0.2, 0.3, 0.5])]
        r = detect_weight_copying(w)
        self.assertFalse(any(p["severity"] in ("high", "medium") for p in r["pairs"]))

    def test_unavailable_with_one_validator(self):
        r = detect_weight_copying([weights(1, [1.0])])
        self.assertFalse(r["available"])


class TestConcentration(unittest.TestCase):
    def test_equal_stake(self):
        self.assertAlmostEqual(normalized_hhi([100] * 10), 0.0)
        self.assertEqual(nakamoto([100] * 10), 6)

    def test_whale_dominance(self):
        neurons = [neuron(1, validator=True, stake=9000),
                   neuron(2, validator=True, stake=500),
                   neuron(3, validator=True, stake=500)]
        c = validator_concentration(neurons)
        self.assertGreater(c["hhi_normalized"], 0.7)
        self.assertEqual(c["nakamoto_coefficient"], 1)
        self.assertAlmostEqual(c["top1_share"], 0.9)
        report = audit_subnet(snapshot(neurons))
        self.assertTrue(any(a["code"] == "validator_concentration"
                            and a["severity"] == "critical"
                            for a in report["alerts"]))

    def test_hhi_gini_bounds(self):
        self.assertAlmostEqual(hhi([1, 1, 1, 1]), 0.25)
        self.assertAlmostEqual(gini([5, 5, 5]), 0.0)
        self.assertGreater(gini([0, 0, 0, 100]), 0.7)


class TestDeadMiners(unittest.TestCase):
    def test_categories(self):
        neurons = [
            neuron(1, incentive=0.5, emission=10),                  # earning
            neuron(2, last_update=99999),                           # stale
            neuron(3, ip=None),                                     # no axon, zero
            neuron(4, registered=99000, ip=None, last_update=9999),  # immune new
            neuron(5),                                              # zero but recent
            neuron(6, validator=True, stake=1000),                  # not a miner
        ]
        a = miner_activity(snapshot(neurons))
        self.assertEqual(a["miner_count"], 5)
        self.assertEqual(a["earning"], 1)
        self.assertEqual(a["stale_beyond_activity_cutoff"], 1)
        self.assertEqual(a["no_axon_zero_emission"], 1)
        self.assertEqual(a["new_within_immunity"], 1)
        self.assertEqual(a["likely_dead"], 2)
        self.assertEqual(sorted(a["dead_uid_sample"]), [2, 3])


class TestHealthAndEmissions(unittest.TestCase):
    def healthy(self):
        neurons = [neuron(i, validator=True, stake=1000) for i in range(10)]
        neurons += [neuron(100 + i, incentive=0.1, emission=10.0)
                    for i in range(50)]
        neurons.append(neuron(0, owner=True, emission=5.0))
        w = [weights(i, [0.2, 0.15, 0.15, 0.1, 0.1, 0.1, 0.1, 0.1],
                     start=100 + i) for i in range(10)]
        return snapshot(neurons, w)

    def test_healthy_subnet_scores_high_no_critical(self):
        r = audit_subnet(self.healthy())
        self.assertGreaterEqual(r["health"]["score"], 70)
        self.assertEqual(r["health"]["coverage_percent"], 100)
        self.assertFalse(any(a["severity"] == "critical" for a in r["alerts"]))
        self.assertAlmostEqual(r["emissions"]["miner_share_of_emission"],
                               500 / 505, places=3)

    def test_missing_weights_renormalizes_coverage(self):
        snap = self.healthy()
        snap["weights"] = []
        r = audit_subnet(snap)
        self.assertEqual(r["health"]["coverage_percent"], 75)
        self.assertFalse(r["weight_copying"]["available"])

    def test_cosine_basics(self):
        self.assertAlmostEqual(cosine({1: 1.0}, {1: 2.0}), 1.0)
        self.assertAlmostEqual(cosine({1: 1.0}, {2: 1.0}), 0.0)


class TestScaleHelpers(unittest.TestCase):
    def test_twox128_known_vector(self):
        # twox128("System") is the well-known Substrate storage prefix.
        self.assertEqual(client.twox128(b"System").hex(),
                         "26aa394eea5630e07c48ae0c9558cef7")

    def test_decode_scale_weights(self):
        entries = [(3, 65535), (7, 1000), (9, 42)]
        raw = bytes([len(entries) << 2]) + b"".join(
            struct.pack("<HH", d, w) for d, w in entries)
        self.assertEqual(client.decode_scale_weights("0x" + raw.hex()), entries)
        self.assertIsNone(client.decode_scale_weights("0xzz"))
        self.assertIsNone(client.decode_scale_weights("0x"))


class TestSampleAndCli(unittest.TestCase):
    def test_sample_snapshot_audits_offline(self):
        sample = client.load_sample()
        self.assertGreaterEqual(len(sample["subnets"]), 1)
        for snap in sample["subnets"]:
            r = audit_subnet(snap)
            self.assertTrue(0 <= r["health"]["score"] <= 100)
            self.assertGreater(r["concentration"]["validator_count"], 0)

    def test_cli_scan_sample_and_fail_on(self):
        root = Path(__file__).resolve().parent.parent
        ok = subprocess.run([sys.executable, "-m", "auditor", "scan", "--sample"],
                            cwd=root, capture_output=True, text=True, timeout=60)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("health", ok.stdout)
        gate = subprocess.run(
            [sys.executable, "-m", "auditor", "audit", "--netuid", "64",
             "--sample", "--fail-on", "critical"],
            cwd=root, capture_output=True, text=True, timeout=60)
        self.assertEqual(gate.returncode, 2)  # SN64 sample has critical alerts


if __name__ == "__main__":
    unittest.main()
