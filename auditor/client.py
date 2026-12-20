"""Data access: public, read-only, no API key, no wallet.

Primary source (verified live 2026-12-20 from the build environment):
  Taoswap API  https://api.taoswap.org   (free, no key; ~600 req/min anon
  on metagraph routes per its llms.txt)
    GET /v2/subnets/                    subnet list + emission share
    GET /v2/subnets/{netuid}/           detail + hyperparameters + neurons
    GET /metagraph/{netuid}/            full metagraph
    GET /metagraph/{netuid}/weights/    validator weight vectors
    GET /network-stats/                 network totals

Secondary / cross-check source:
  Subtensor public RPC https://entrypoint-finney.opentensor.ai:443
  (official Opentensor entrypoint; standard Substrate JSON-RPC).
  `probe` reports whether it answers from your network; the auditor never
  needs it because Taoswap mirrors the same on-chain state, and an
  experimental direct-storage weights reader is included for operators who
  prefer trusting only their own RPC (see rpc_weights).

Nothing here signs, sends transactions, or holds keys.
"""
from __future__ import annotations

import hashlib
import json
import struct
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

TAOSWAP_BASE = "https://api.taoswap.org"
SUBTENSOR_RPC = "https://entrypoint-finney.opentensor.ai:443"
USER_AGENT = "subnet-health-auditor/0.1 (+https://www.hackquest.io/hackathons/2026-Bittensor-Global-Hackathon)"
SAMPLE_PATH = Path(__file__).resolve().parent.parent / "data" / "sample_snapshot.json"


class DataError(RuntimeError):
    pass


def _get_json(url: str, timeout: float = 20.0):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise DataError(f"GET {url} failed: {e}") from e


def _post_json(url: str, payload: dict, timeout: float = 10.0):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise DataError(f"POST {url} failed: {e}") from e


# --------------------------------------------------------------------------- #
# Normalization: Taoswap payloads -> auditor snapshot schema
# --------------------------------------------------------------------------- #
def _neuron(n: dict) -> dict:
    identity = n.get("identity") or {}
    return {
        "uid": n.get("uid"), "type": n.get("type"),
        "is_validator": bool(n.get("is_validator")),
        "is_owner": bool(n.get("is_owner")),
        "stake": n.get("stake") or 0.0, "vtrust": n.get("vtrust"),
        "consensus": n.get("consensus"), "dividends": n.get("dividends"),
        "incentive": n.get("incentive") or 0.0,
        "emission": n.get("emission") or 0.0,
        "emission_tao": n.get("emission_tao") or 0.0,
        "emission_usd": n.get("emission_usd") or 0.0,
        "emission_withheld": n.get("emission_withheld") or 0.0,
        "hotkey": n.get("hotkey"), "coldkey": n.get("coldkey"),
        "name": identity.get("name"), "ip": n.get("ip"), "port": n.get("port"),
        "last_update": n.get("last_update"),
        "block_at_registration": n.get("block_at_registration"),
        "status": n.get("status"),
    }


def normalize_subnet(detail: dict, metagraph: dict, weights_payload: dict,
                     source: str) -> dict:
    neurons = [_neuron(n) for n in (metagraph.get("neurons") or detail.get("neurons") or [])]
    hyper = detail.get("hyperparameters") or {}
    current_block = max((n.get("updated_at_block") or 0
                         for n in (metagraph.get("neurons") or [])), default=None) or None
    weights = []
    for v in (weights_payload or {}).get("voters") or []:
        identity = v.get("identity") or {}
        weights.append({
            "uid": v.get("uid"), "hotkey": v.get("hotkey"),
            "name": identity.get("name"), "stake": v.get("stake") or 0.0,
            "last_update": v.get("last_update"),
            "entries": [{"uid": e.get("uid"), "weight": e.get("weight"),
                         "share": e.get("share")}
                        for e in v.get("entries") or []],
        })
    subnet_meta = (weights_payload or {}).get("subnet") or {}
    return {
        "netuid": detail.get("id"), "name": detail.get("name"),
        "symbol": detail.get("symbol"), "tempo": detail.get("tempo"),
        "activity_cutoff": hyper.get("activity_cutoff"),
        "immunity_period": hyper.get("immunity_period"),
        "current_block": current_block,
        "price_tao": detail.get("price"),
        "emission_percent": detail.get("emission_percent"),
        "emission_value": detail.get("emission_value"),
        "active_miners_reported": detail.get("active_miners"),
        "commit_reveal": subnet_meta.get("commit_reveal"),
        "neurons": neurons, "weights": weights,
        "source": source,
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def fetch_subnet(netuid: int, base: str = TAOSWAP_BASE) -> dict:
    detail = _get_json(f"{base}/v2/subnets/{netuid}/")
    metagraph = _get_json(f"{base}/metagraph/{netuid}/")
    try:
        weights = _get_json(f"{base}/metagraph/{netuid}/weights/")
    except DataError:
        weights = {"voters": []}  # copying check reports itself unavailable
    return normalize_subnet(detail, metagraph, weights,
                            source=f"live:{base} netuid={netuid}")


def fetch_subnet_index(base: str = TAOSWAP_BASE) -> list:
    payload = _get_json(f"{base}/v2/subnets/")
    rows = []
    for s in payload.get("results") or []:
        rows.append({
            "netuid": s.get("id"), "name": s.get("name"),
            "price_tao": s.get("price"),
            "emission_percent": s.get("emission_percent"),
            "active_miners_reported": s.get("active_miners"),
            "tempo": s.get("tempo"),
        })
    return rows


def load_sample(path: Path = SAMPLE_PATH) -> dict:
    if not Path(path).exists():
        raise DataError(f"sample snapshot not found: {path} "
                        "(run `python -m auditor record` while online)")
    return json.loads(Path(path).read_text())


def sample_subnet(sample: dict, netuid: int) -> dict:
    for s in sample.get("subnets") or []:
        if s.get("netuid") == netuid:
            return s
    raise DataError(f"netuid {netuid} not in sample snapshot "
                    f"(has {[s.get('netuid') for s in sample.get('subnets') or []]}); "
                    "use --live or record a new snapshot")


# --------------------------------------------------------------------------- #
# Endpoint probe (honest reachability report)
# --------------------------------------------------------------------------- #
def probe(timeout: float = 8.0) -> list:
    results = []
    checks = [
        ("taoswap network-stats", lambda: _get_json(f"{TAOSWAP_BASE}/network-stats/", timeout)),
        ("taoswap subnet list", lambda: _get_json(f"{TAOSWAP_BASE}/v2/subnets/", timeout)),
        ("taoswap metagraph SN1", lambda: _get_json(f"{TAOSWAP_BASE}/metagraph/1/", timeout)),
        ("taoswap weights SN1", lambda: _get_json(f"{TAOSWAP_BASE}/metagraph/1/weights/", timeout)),
        ("subtensor RPC system_chain", lambda: _post_json(
            SUBTENSOR_RPC, {"jsonrpc": "2.0", "id": 1, "method": "system_chain",
                            "params": []}, timeout)),
        ("subtensor RPC chain_getHeader", lambda: _post_json(
            SUBTENSOR_RPC, {"jsonrpc": "2.0", "id": 1, "method": "chain_getHeader",
                            "params": []}, timeout)),
    ]
    for name, fn in checks:
        start = time.monotonic()
        try:
            payload = fn()
            detail = ""
            if isinstance(payload, dict) and "result" in payload:
                detail = str(payload["result"])[:80]
            elif isinstance(payload, dict):
                detail = f"keys={list(payload)[:5]}"
            results.append({"endpoint": name, "ok": True,
                            "ms": round((time.monotonic() - start) * 1000), "detail": detail})
        except DataError as e:
            results.append({"endpoint": name, "ok": False,
                            "ms": round((time.monotonic() - start) * 1000), "detail": str(e)})
    return results


# --------------------------------------------------------------------------- #
# Experimental: read Weights storage directly from a Subtensor RPC.
# Storage: SubtensorModule.Weights: DoubleMap<(netuid, uid), Vec<(u16,u16)>>
# (per the generated storage docs at guides.learnbittensor.org). The hasher
# combination is not assumed: candidates are tried and a decode is only
# accepted if every destination UID is in range and the max-upscaled u16
# convention holds (largest weight == 65535). Unverified against a live node
# from the build environment (public RPC timed out there); treat as
# operator-optional, the Taoswap path above is the verified one.
# --------------------------------------------------------------------------- #
_MASK = (1 << 64) - 1
_P = (11400714785074694791, 14029467366897019727, 1609587929392839161,
      9650029242287828579, 2870177450012600261)


def _rol(x, r):
    return ((x << r) | (x >> (64 - r))) & _MASK


def _xxh64(data: bytes, seed: int = 0) -> int:
    p1, p2, p3, p4, p5 = _P

    def rnd(acc, val):
        return (_rol((acc + val * p2) & _MASK, 31) * p1) & _MASK

    n, i = len(data), 0
    if n >= 32:
        v = [(seed + p1 + p2) & _MASK, (seed + p2) & _MASK, seed & _MASK, (seed - p1) & _MASK]
        while i + 32 <= n:
            for j in range(4):
                v[j] = rnd(v[j], struct.unpack_from("<Q", data, i + 8 * j)[0])
            i += 32
        h = (_rol(v[0], 1) + _rol(v[1], 7) + _rol(v[2], 12) + _rol(v[3], 18)) & _MASK
        for x in v:
            h ^= rnd(0, x)
            h = (h * p1 + p4) & _MASK
    else:
        h = (seed + p5) & _MASK
    h = (h + n) & _MASK
    while i + 8 <= n:
        h ^= rnd(0, struct.unpack_from("<Q", data, i)[0])
        h = (_rol(h, 27) * p1 + p4) & _MASK
        i += 8
    if i + 4 <= n:
        h ^= (struct.unpack_from("<I", data, i)[0] * p1) & _MASK
        h = (_rol(h, 23) * p2 + p3) & _MASK
        i += 4
    while i < n:
        h ^= (data[i] * p5) & _MASK
        h = (_rol(h, 11) * p1) & _MASK
        i += 1
    h ^= h >> 33; h = h * p2 & _MASK; h ^= h >> 29; h = h * p3 & _MASK; h ^= h >> 32
    return h


def twox128(data: bytes) -> bytes:
    return struct.pack("<Q", _xxh64(data, 0)) + struct.pack("<Q", _xxh64(data, 1))


def _hash_concat(kind: str, scale: bytes) -> bytes:
    if kind == "blake2_128_concat":
        return hashlib.blake2b(scale, digest_size=16).digest() + scale
    if kind == "twox64_concat":
        return struct.pack("<Q", _xxh64(scale, 0)) + scale
    if kind == "identity":
        return scale
    raise ValueError(kind)


def weights_storage_key(netuid: int, uid: int,
                        hasher1: str = "blake2_128_concat",
                        hasher2: str = "blake2_128_concat") -> str:
    prefix = twox128(b"SubtensorModule") + twox128(b"Weights")
    key = (prefix + _hash_concat(hasher1, struct.pack("<H", netuid))
           + _hash_concat(hasher2, struct.pack("<H", uid)))
    return "0x" + key.hex()


def decode_scale_weights(hex_value: str):
    """Decode SCALE Vec<(u16, u16)>; returns list[(dest_uid, weight)] or None."""
    try:
        raw = bytes.fromhex(hex_value.removeprefix("0x"))
    except ValueError:
        return None
    if not raw:
        return None
    first = raw[0] & 0b11
    if first == 0:
        length, offset = raw[0] >> 2, 1
    elif first == 1 and len(raw) >= 2:
        length, offset = struct.unpack_from("<H", raw, 0)[0] >> 2, 2
    elif first == 2 and len(raw) >= 4:
        length, offset = struct.unpack_from("<I", raw, 0)[0] >> 2, 4
    else:
        return None
    if len(raw) < offset + length * 4:
        return None
    return [struct.unpack_from("<HH", raw, offset + 4 * i) for i in range(length)]


def rpc_weights(netuid: int, validator_uids, max_uid: int,
                rpc_url: str = SUBTENSOR_RPC, timeout: float = 10.0):
    """Best-effort direct-RPC weight vectors. Raises DataError if the RPC is
    unreachable or no hasher candidate yields a plausible decode."""
    out = []
    for uid in validator_uids:
        found = None
        for h1 in ("blake2_128_concat", "twox64_concat", "identity"):
            for h2 in ("blake2_128_concat", "twox64_concat", "identity"):
                key = weights_storage_key(netuid, uid, h1, h2)
                resp = _post_json(rpc_url, {"jsonrpc": "2.0", "id": 1,
                                            "method": "state_getStorage",
                                            "params": [key]}, timeout)
                value = resp.get("result")
                if not value:
                    continue
                decoded = decode_scale_weights(value)
                if (decoded and all(d <= max_uid for d, _ in decoded)
                        and max(w for _, w in decoded) == 65535):
                    total = sum(w for _, w in decoded)
                    found = {"uid": uid, "hotkey": None, "name": None, "stake": 0.0,
                             "last_update": None,
                             "entries": [{"uid": d, "weight": w, "share": w / total}
                                         for d, w in decoded]}
                    break
            if found:
                break
        if found:
            out.append(found)
    if not out:
        raise DataError("no plausible Weights decode from RPC "
                        "(unreachable, empty, or hasher mismatch)")
    return out
