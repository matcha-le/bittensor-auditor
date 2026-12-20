"""Core audit logic: pure functions over a normalized subnet snapshot.

No network, no wallet, no chain writes. Everything here is deterministic and
unit-tested with synthetic snapshots (see tests/test_analysis.py).

Snapshot schema (produced by auditor.client.normalize_* or loaded from
data/sample_snapshot.json):

    {
      "netuid": int, "name": str, "tempo": int|None,
      "activity_cutoff": int|None,        # blocks
      "immunity_period": int|None,        # blocks
      "current_block": int|None,
      "price_tao": float|None, "emission_percent": float|None,
      "commit_reveal": bool|None,
      "neurons": [ {uid, type, is_validator, is_owner, stake, vtrust,
                    incentive, emission, emission_tao, emission_usd,
                    emission_withheld, dividends, hotkey, name, ip,
                    last_update, block_at_registration, status} ],
      "weights": [ {uid, hotkey, name, stake, last_update,
                    entries: [{uid, weight, share}]} ],
    }
"""
from __future__ import annotations

import math
from itertools import combinations
from statistics import mean, median


# --------------------------------------------------------------------------- #
# Small numeric helpers
# --------------------------------------------------------------------------- #
def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def shares(values):
    total = sum(values)
    if total <= 0:
        return [0.0 for _ in values]
    return [v / total for v in values]


def hhi(values) -> float:
    """Herfindahl-Hirschman index of a distribution, 0..1."""
    return sum(s * s for s in shares(values))


def normalized_hhi(values) -> float:
    """HHI rescaled so 0 = perfectly equal, 1 = single holder."""
    n = len([v for v in values if v > 0])
    if n <= 1:
        return 1.0 if n == 1 else 0.0
    return _clamp((hhi(values) - 1.0 / n) / (1.0 - 1.0 / n))


def gini(values) -> float:
    xs = sorted(v for v in values if v >= 0)
    n = len(xs)
    if n == 0 or sum(xs) == 0:
        return 0.0
    cum = sum((i + 1) * x for i, x in enumerate(xs))
    return _clamp((2 * cum) / (n * sum(xs)) - (n + 1) / n)


def nakamoto(values, threshold: float = 0.5) -> int:
    """Smallest number of holders controlling > threshold of the total."""
    ss = sorted(shares(values), reverse=True)
    acc = 0.0
    for i, s in enumerate(ss, 1):
        acc += s
        if acc > threshold:
            return i
    return len(ss)


def top_share(values, k: int) -> float:
    return sum(sorted(shares(values), reverse=True)[:k])


def cosine(a: dict, b: dict) -> float:
    keys = set(a) | set(b)
    dot = sum(a.get(k, 0.0) * b.get(k, 0.0) for k in keys)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na == 0 or nb == 0:
        return 0.0
    return _clamp(dot / (na * nb))


def pearson(a: dict, b: dict) -> float:
    keys = sorted(set(a) | set(b))
    if len(keys) < 3:
        return 0.0
    xs = [a.get(k, 0.0) for k in keys]
    ys = [b.get(k, 0.0) for k in keys]
    mx, my = mean(xs), mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    if den == 0:
        return 0.0
    return max(-1.0, min(1.0, num / den))


def l1_distance(a: dict, b: dict) -> float:
    """L1 distance between two share vectors (0 = identical, 2 = disjoint)."""
    keys = set(a) | set(b)
    return sum(abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in keys)


def jaccard(a: dict, b: dict) -> float:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    return len(sa & sb) / len(sa | sb)


# --------------------------------------------------------------------------- #
# Weight-copying detection
# --------------------------------------------------------------------------- #
def weight_vectors(weights):
    """{validator_uid: {miner_uid: share}} with shares renormalized to sum 1."""
    out = {}
    for w in weights or []:
        entries = w.get("entries") or []
        total = sum(e.get("share") or 0.0 for e in entries)
        if total <= 0:  # fall back to raw u16 weights
            total = sum(e.get("weight") or 0 for e in entries)
            if total <= 0:
                continue
            out[w["uid"]] = {e["uid"]: (e.get("weight") or 0) / total
                             for e in entries if (e.get("weight") or 0) > 0}
        else:
            out[w["uid"]] = {e["uid"]: (e.get("share") or 0.0) / total
                             for e in entries if (e.get("share") or 0.0) > 0}
    return out


def consensus_vector(vectors: dict, stakes: dict, exclude_uid=None) -> dict:
    """Stake-weighted mean weight vector (optionally leave-one-out)."""
    acc, total_stake = {}, 0.0
    for uid, vec in vectors.items():
        if uid == exclude_uid:
            continue
        s = stakes.get(uid, 0.0) or 0.0
        if s <= 0:
            s = 1.0  # unknown stake: equal weight rather than dropping signal
        total_stake += s
        for miner, share in vec.items():
            acc[miner] = acc.get(miner, 0.0) + s * share
    if total_stake == 0:
        return {}
    return {k: v / total_stake for k, v in acc.items()}


def detect_weight_copying(weights, stakes=None) -> dict:
    """Pairwise validator weight-similarity audit.

    Honest-statistics note: on subnets where only a handful of miners earn
    anything, *every* honest validator's vector looks alike (they all point
    at the same few miners). Raw cosine therefore cannot be the flag on its
    own. A pair is only flagged when the vectors are near-identical in
    relative shares (tiny L1) AND more similar to each other than either is
    to the stake-weighted consensus, or when they are exact/near duplicates.
    Severity is downgraded when the rewarded-miner set is tiny, and every
    finding carries the numbers so a human can judge.
    """
    vectors = weight_vectors(weights)
    stakes = stakes or {w["uid"]: w.get("stake") or 0.0 for w in weights or []}
    names = {w["uid"]: w.get("name") for w in weights or []}
    if len(vectors) < 2:
        return {"available": False, "reason": "fewer than 2 validator weight vectors",
                "pairs": [], "flagged": [], "median_follower": [],
                "rewarded_miners": 0, "validators_with_weights": len(vectors)}

    rewarded = set()
    for vec in vectors.values():
        rewarded |= set(vec)
    consensus = consensus_vector(vectors, stakes)
    sim_to_consensus = {uid: cosine(vec, consensus) for uid, vec in vectors.items()}

    pairs = []
    for a, b in combinations(sorted(vectors), 2):
        va, vb = vectors[a], vectors[b]
        cos = cosine(va, vb)
        l1 = l1_distance(va, vb)
        jac = jaccard(va, vb)
        excess = cos - max(sim_to_consensus[a], sim_to_consensus[b])
        severity, reason = None, None
        if cos >= 0.9995 and l1 <= 0.01 and jac >= 0.9:
            severity, reason = "critical", "near-exact duplicate weight vector"
        elif cos >= 0.999 and l1 <= 0.02 and jac >= 0.85 and excess > 0.0005:
            severity, reason = "high", "near-identical shares, closer to each other than to consensus"
        elif cos >= 0.995 and l1 <= 0.05 and jac >= 0.8 and excess > 0.002:
            severity, reason = "medium", "very similar shares beyond consensus convergence"
        # Tiny rewarded set => convergence is expected, not evidence.
        if severity and len(rewarded) < 8 and severity != "critical":
            severity = "low"
            reason = (reason or "") + f" (downgraded: only {len(rewarded)} rewarded miners, convergence expected)"
        pairs.append({
            "validator_a": a, "validator_b": b,
            "name_a": names.get(a), "name_b": names.get(b),
            "cosine": round(cos, 6), "pearson": round(pearson(va, vb), 6),
            "l1": round(l1, 6), "jaccard": round(jac, 4),
            "excess_over_consensus": round(excess, 6),
            "severity": severity, "reason": reason,
        })
    pairs.sort(key=lambda p: -p["cosine"])

    # Lazy-validator / median-follower check: similarity to the leave-one-out
    # consensus. Following consensus is not proof of copying (commit-reveal
    # exists precisely to make it hard), so this is reported as context and
    # only flagged at near-duplicate level.
    followers = []
    for uid, vec in sorted(vectors.items()):
        loo = consensus_vector(vectors, stakes, exclude_uid=uid)
        cos = cosine(vec, loo)
        l1 = l1_distance(vec, loo)
        followers.append({
            "validator": uid, "name": names.get(uid),
            "cosine_to_loo_consensus": round(cos, 6), "l1_to_loo_consensus": round(l1, 6),
            "flagged": bool(cos >= 0.9995 and l1 <= 0.01 and len(rewarded) >= 8),
        })
    followers.sort(key=lambda f: -f["cosine_to_loo_consensus"])

    # Cluster near-duplicate vectors (union-find over critical/high pairs):
    # one shared-scoring cluster is one finding, not N(N-1)/2 accusations.
    parent = {uid: uid for uid in vectors}
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    for pr in pairs:
        if pr["severity"] in ("critical", "high"):
            ra, rb = find(pr["validator_a"]), find(pr["validator_b"])
            if ra != rb:
                parent[rb] = ra
    groups = {}
    for uid in vectors:
        groups.setdefault(find(uid), []).append(uid)
    clusters = [{"validators": sorted(m), "size": len(m),
                 "share_of_voters": round(len(m) / len(vectors), 4)}
                for m in groups.values() if len(m) >= 2]
    clusters.sort(key=lambda c: -c["size"])

    return {
        "available": True,
        "identical_clusters": clusters,
        "largest_cluster_share": clusters[0]["share_of_voters"] if clusters else 0.0,
        "validators_with_weights": len(vectors),
        "rewarded_miners": len(rewarded),
        "median_pair_cosine": round(median([p["cosine"] for p in pairs]), 6) if pairs else None,
        "pairs": pairs,
        "flagged": [p for p in pairs if p["severity"] in ("critical", "high", "medium")],
        "median_follower": followers,
    }


# --------------------------------------------------------------------------- #
# Concentration, dead miners, emissions
# --------------------------------------------------------------------------- #
def validator_concentration(neurons) -> dict:
    vals = [n for n in neurons if n.get("is_validator")]
    stakes = [n.get("stake") or 0.0 for n in vals]
    total = sum(stakes)
    ranked = sorted(vals, key=lambda n: -(n.get("stake") or 0.0))
    return {
        "validator_count": len(vals),
        "total_validator_stake": round(total, 4),
        "hhi": round(hhi(stakes), 6),
        "hhi_normalized": round(normalized_hhi(stakes), 6),
        "effective_validators": round(1.0 / hhi(stakes), 2) if hhi(stakes) > 0 else 0.0,
        "nakamoto_coefficient": nakamoto(stakes),
        "top1_share": round(top_share(stakes, 1), 6),
        "top3_share": round(top_share(stakes, 3), 6),
        "top10_share": round(top_share(stakes, 10), 6),
        "stake_gini": round(gini(stakes), 6),
        "top_validators": [
            {"uid": n["uid"], "name": n.get("name"), "hotkey": n.get("hotkey"),
             "stake": round(n.get("stake") or 0.0, 4),
             "share": round((n.get("stake") or 0.0) / total, 6) if total else 0.0,
             "vtrust": n.get("vtrust"), "last_update_blocks": n.get("last_update")}
            for n in ranked[:10]
        ],
    }


def miner_activity(snapshot) -> dict:
    neurons = snapshot.get("neurons") or []
    miners = [n for n in neurons if not n.get("is_validator") and not n.get("is_owner")]
    current = snapshot.get("current_block")
    immunity = snapshot.get("immunity_period") or 0
    cutoff = snapshot.get("activity_cutoff")

    earning, zero_recent, stale, no_axon_zero, immune_new = [], [], [], [], []
    for n in miners:
        incentive = n.get("incentive") or 0.0
        emission = n.get("emission") or 0.0
        last = n.get("last_update")
        registered = n.get("block_at_registration")
        is_new = bool(current and registered and immunity
                      and current - registered < immunity)
        if incentive > 0 or emission > 0:
            earning.append(n)
        elif is_new:
            immune_new.append(n)
        elif cutoff and last is not None and last > cutoff:
            stale.append(n)
        elif not n.get("ip"):
            no_axon_zero.append(n)
        else:
            zero_recent.append(n)

    dead = stale + no_axon_zero
    total = len(miners)
    return {
        "miner_count": total,
        "earning": len(earning),
        "earning_ratio": round(len(earning) / total, 6) if total else 0.0,
        "zero_emission_recent": len(zero_recent),
        "stale_beyond_activity_cutoff": len(stale),
        "no_axon_zero_emission": len(no_axon_zero),
        "new_within_immunity": len(immune_new),
        "likely_dead": len(dead),
        "likely_dead_ratio": round(len(dead) / total, 6) if total else 0.0,
        "activity_cutoff_blocks": cutoff,
        "dead_uid_sample": [n["uid"] for n in dead[:25]],
        "note": ("'Likely dead' = zero incentive/emission and (stale beyond the "
                 "subnet activity cutoff or no registered axon), excluding "
                 "miners still inside their immunity period. A miner can be "
                 "alive but simply unrewarded; treat as a triage list."),
    }


def emission_summary(snapshot) -> dict:
    neurons = snapshot.get("neurons") or []

    def agg(rows):
        return {
            "count": len(rows),
            "emission_alpha": round(sum(n.get("emission") or 0.0 for n in rows), 6),
            "emission_tao": round(sum(n.get("emission_tao") or 0.0 for n in rows), 8),
            "emission_usd": round(sum(n.get("emission_usd") or 0.0 for n in rows), 4),
            "withheld_alpha": round(sum(n.get("emission_withheld") or 0.0 for n in rows), 6),
        }

    vals = [n for n in neurons if n.get("is_validator")]
    owners = [n for n in neurons if n.get("is_owner")]
    miners = [n for n in neurons if not n.get("is_validator") and not n.get("is_owner")]
    total_alpha = sum(n.get("emission") or 0.0 for n in neurons)
    miner_emissions = [n.get("emission") or 0.0 for n in miners]
    top_miners = sorted(miners, key=lambda n: -(n.get("emission") or 0.0))[:10]
    return {
        "subnet_emission_percent": snapshot.get("emission_percent"),
        "price_tao_per_alpha": snapshot.get("price_tao"),
        "total": agg(neurons),
        "validators": agg(vals), "miners": agg(miners), "owner": agg(owners),
        "miner_share_of_emission": round(
            sum(miner_emissions) / total_alpha, 6) if total_alpha else 0.0,
        "owner_share_of_emission": round(
            sum(n.get("emission") or 0.0 for n in owners) / total_alpha, 6) if total_alpha else 0.0,
        "miner_emission_gini": round(gini([x for x in miner_emissions if x > 0]), 6),
        "miner_emission_gini_all_slots": round(gini(miner_emissions), 6),
        "miner_emission_top10_share": round(top_share(miner_emissions, 10), 6),
        "dominant_miner": ({"uid": top_miners[0]["uid"],
                            "incentive": top_miners[0].get("incentive"),
                            "note": "incentive >50% often indicates a burn/sink UID"}
                           if top_miners and (top_miners[0].get("incentive") or 0) > 0.5 else None),
        "top_miners": [
            {"uid": n["uid"], "name": n.get("name"),
             "emission_alpha": round(n.get("emission") or 0.0, 6),
             "incentive": n.get("incentive")}
            for n in top_miners if (n.get("emission") or 0.0) > 0
        ],
    }


def validator_liveness(snapshot) -> dict:
    vals = [n for n in snapshot.get("neurons") or [] if n.get("is_validator")]
    tempo = snapshot.get("tempo") or 360
    vtrusts = [n["vtrust"] for n in vals if n.get("vtrust") is not None]
    stale = [n for n in vals if (n.get("last_update") or 0) > max(tempo * 4, 1000)]
    return {
        "validator_count": len(vals),
        "mean_vtrust": round(mean(vtrusts), 6) if vtrusts else None,
        "min_vtrust": round(min(vtrusts), 6) if vtrusts else None,
        "stale_validators": [{"uid": n["uid"], "name": n.get("name"),
                              "last_update_blocks": n.get("last_update")} for n in stale],
        "tempo_blocks": tempo,
    }


# --------------------------------------------------------------------------- #
# Health score + alerts
# --------------------------------------------------------------------------- #
def health_score(snapshot, concentration, activity, emissions, copying, liveness) -> dict:
    """Transparent 0-100 score. Every component is reported with its inputs;
    missing data renormalizes weights and lowers `coverage` instead of
    silently scoring zero or perfect."""
    components = {}

    # 25 pts: validator decentralization (normalized HHI + nakamoto)
    nh = concentration["hhi_normalized"]
    nak = concentration["nakamoto_coefficient"]
    components["validator_decentralization"] = {
        "points": round(25 * _clamp(0.7 * (1 - nh) + 0.3 * _clamp(nak / 8)), 2),
        "max": 25, "inputs": {"hhi_normalized": nh, "nakamoto": nak}}

    # 25 pts: miner activity (earning ratio, dead ratio penalty)
    components["miner_activity"] = {
        "points": round(25 * _clamp(0.75 * _clamp((activity["earning_ratio"] / 0.5) ** 0.5)
                                    + 0.25 * (1 - activity["likely_dead_ratio"])), 2),
        "max": 25, "inputs": {"earning_ratio": activity["earning_ratio"],
                              "likely_dead_ratio": activity["likely_dead_ratio"]}}

    # 25 pts: weight independence (only when weight vectors are available)
    if copying.get("available"):
        flagged = copying["flagged"]
        cluster_share = copying.get("largest_cluster_share", 0.0)
        density = len(flagged) / max(1, len(copying["pairs"]))
        components["weight_independence"] = {
            "points": round(25 * _clamp(1 - 0.75 * cluster_share - 0.25 * density), 2),
            "max": 25, "inputs": {"flagged_pairs": len(flagged),
                                  "pairs_checked": len(copying["pairs"]),
                                  "largest_identical_cluster_share": cluster_share,
                                  "rewarded_miners": copying["rewarded_miners"]}}

    # 15 pts: emission distribution (miner gini + top10 share + owner share)
    components["emission_distribution"] = {
        "points": round(15 * _clamp(0.5 * (1 - emissions["miner_emission_gini"])
                                    + 0.3 * (1 - emissions["miner_emission_top10_share"])
                                    + 0.2 * (1 - _clamp(emissions["owner_share_of_emission"] / 0.5))), 2),
        "max": 15, "inputs": {"miner_emission_gini": emissions["miner_emission_gini"],
                              "miner_top10_share": emissions["miner_emission_top10_share"],
                              "owner_share": emissions["owner_share_of_emission"]}}

    # 10 pts: validator liveness / vtrust
    mv = liveness["mean_vtrust"]
    if mv is not None:
        stale_ratio = len(liveness["stale_validators"]) / max(1, liveness["validator_count"])
        components["validator_liveness"] = {
            "points": round(10 * _clamp(0.7 * mv + 0.3 * (1 - stale_ratio)), 2),
            "max": 10, "inputs": {"mean_vtrust": mv, "stale_validators": len(liveness["stale_validators"])}}

    got = sum(c["points"] for c in components.values())
    possible = sum(c["max"] for c in components.values())
    score = round(100 * got / possible, 1) if possible else 0.0
    grade = ("A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55
             else "D" if score >= 40 else "F")
    return {"score": score, "grade": grade, "coverage_percent": possible,
            "components": components,
            "method": "weighted components, renormalized over available data; see README"}


DEFAULT_THRESHOLDS = {
    "hhi_normalized_warn": 0.25, "hhi_normalized_critical": 0.45,
    "nakamoto_warn": 3, "top1_share_warn": 0.34,
    "dead_ratio_warn": 0.5, "dead_ratio_critical": 0.8,
    "earning_ratio_warn": 0.1,
    "owner_share_warn": 0.34, "miner_top10_share_warn": 0.9,
    "mean_vtrust_warn": 0.8, "health_score_warn": 55,
}


def build_alerts(snapshot, report, thresholds=None) -> list:
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    netuid, name = snapshot.get("netuid"), snapshot.get("name")
    alerts = []

    def add(severity, code, message, evidence):
        alerts.append({"severity": severity, "code": code, "netuid": netuid,
                       "subnet": name, "message": message, "evidence": evidence,
                       "dedupe_key": f"{netuid}:{code}"})

    c = report["concentration"]
    if c["hhi_normalized"] >= t["hhi_normalized_critical"]:
        add("critical", "validator_concentration",
            f"Validator stake highly concentrated (normalized HHI {c['hhi_normalized']:.3f})", c)
    elif c["hhi_normalized"] >= t["hhi_normalized_warn"]:
        add("warn", "validator_concentration",
            f"Validator stake concentrated (normalized HHI {c['hhi_normalized']:.3f})", c)
    if c["nakamoto_coefficient"] <= t["nakamoto_warn"] and c["validator_count"] > 3:
        add("warn", "low_nakamoto",
            f"Only {c['nakamoto_coefficient']} validator(s) control >50% of stake", c)
    if c["top1_share"] >= t["top1_share_warn"]:
        add("warn", "top_validator_dominance",
            f"Top validator holds {c['top1_share']:.1%} of validator stake", c)

    a = report["miner_activity"]
    if a["likely_dead_ratio"] >= t["dead_ratio_critical"]:
        add("critical", "dead_miners",
            f"{a['likely_dead_ratio']:.0%} of miners look dead/inactive", a)
    elif a["likely_dead_ratio"] >= t["dead_ratio_warn"]:
        add("warn", "dead_miners",
            f"{a['likely_dead_ratio']:.0%} of miners look dead/inactive", a)
    if a["miner_count"] and a["earning_ratio"] < t["earning_ratio_warn"]:
        add("warn", "few_earning_miners",
            f"Only {a['earning_ratio']:.0%} of miners earn incentive/emission", a)

    wc = report["weight_copying"]
    for cl in wc.get("identical_clusters", []):
        sev = "critical" if cl["share_of_voters"] >= 0.5 else "high"
        add(sev, "identical_weight_cluster",
            f"{cl['size']} validators ({cl['share_of_voters']:.0%} of voters) submit "
            f"near-identical weight vectors {cl['validators'][:12]}"
            f"{'...' if cl['size'] > 12 else ''} — shared scoring source, "
            "subnet-published weights, or copying; investigate, not proof", cl)
    clustered = {u for cl in wc.get("identical_clusters", []) for u in cl["validators"]}
    for f in wc.get("flagged", []):
        if f["validator_a"] not in clustered or f["validator_b"] not in clustered:
            add(f["severity"], "weight_copying",
                f"Validators {f['validator_a']} & {f['validator_b']}: {f['reason']} "
                f"(cosine {f['cosine']:.4f}, L1 {f['l1']:.4f})", f)
    followers = [f for f in wc.get("median_follower", [])
                 if f["flagged"] and f["validator"] not in clustered]
    for f in followers:
        add("high", "median_follower",
            f"Validator {f['validator']} weight vector is a near-duplicate of "
            f"the leave-one-out consensus (cosine {f['cosine_to_loo_consensus']:.4f})", f)

    e = report["emissions"]
    if e["owner_share_of_emission"] >= t["owner_share_warn"]:
        add("warn", "owner_emission_share",
            f"Subnet owner takes {e['owner_share_of_emission']:.0%} of emission", e)
    if e["miner_emission_top10_share"] >= t["miner_top10_share_warn"] and a["earning"] > 10:
        add("warn", "miner_emission_concentration",
            f"Top 10 miners take {e['miner_emission_top10_share']:.0%} of miner emission", e)

    lv = report["validator_liveness"]
    if lv["mean_vtrust"] is not None and lv["mean_vtrust"] < t["mean_vtrust_warn"]:
        add("warn", "low_vtrust", f"Mean validator vtrust {lv['mean_vtrust']:.3f}", lv)
    if lv["stale_validators"]:
        add("warn", "stale_validators",
            f"{len(lv['stale_validators'])} validator(s) stale beyond 4 tempos", lv)

    h = report["health"]
    if h["score"] < t["health_score_warn"]:
        add("warn", "low_health_score", f"Health score {h['score']} ({h['grade']})", h)
    order = {"critical": 0, "high": 1, "warn": 2, "medium": 2, "low": 3}
    return sorted(alerts, key=lambda x: order.get(x["severity"], 9))


def audit_subnet(snapshot, thresholds=None) -> dict:
    concentration = validator_concentration(snapshot.get("neurons") or [])
    activity = miner_activity(snapshot)
    emissions = emission_summary(snapshot)
    copying = detect_weight_copying(snapshot.get("weights") or [])
    liveness = validator_liveness(snapshot)
    health = health_score(snapshot, concentration, activity, emissions, copying, liveness)
    report = {
        "netuid": snapshot.get("netuid"), "name": snapshot.get("name"),
        "source": snapshot.get("source"), "recorded_at": snapshot.get("recorded_at"),
        "current_block": snapshot.get("current_block"),
        "commit_reveal": snapshot.get("commit_reveal"),
        "health": health, "concentration": concentration,
        "miner_activity": activity, "emissions": emissions,
        "weight_copying": copying, "validator_liveness": liveness,
    }
    report["alerts"] = build_alerts(snapshot, report, thresholds)
    return report
