"""P1 performance denominators. Include failed attempts, separate control costs."""

from collections import Counter
from math import ceil
from statistics import mean


def percentile(values, quantile):
    return sorted(values)[ceil(len(values) * quantile) - 1] if values else None


def tokens(row, kind):
    usage = row.get("usage") or {}
    fields = {
        "in": ("prompt_tokens", "input_tokens"),
        "out": ("completion_tokens", "output_tokens"),
    }
    return next((usage[key] for key in fields[kind] if key in usage), None)


def thinking_retries(requests):
    """Measure only retries which actually requested Thinking, including failures."""
    rows = [r for r in requests if r["attempt"] > 1 and r.get("thinking") is True]
    counts = [
        ((r.get("usage") or {}).get("completion_tokens_details") or {}).get(
            "reasoning_tokens"
        )
        for r in rows
    ]
    return {
        "attempts": len(rows),
        "triggers": Counter(r["retry_reason"] for r in rows),
        "valid": sum("error" not in r for r in rows),
        "empty": sum(r.get("returned") == 0 for r in rows),
        "seconds": sum(r["seconds"] for r in rows),
        "reasoning_reported": sum(n is not None for n in counts),
        "reasoning_nonzero": sum(bool(n) for n in counts),
        "reasoning_tokens": sum(n or 0 for n in counts),
    }


def performance(requests):
    latencies = [r["seconds"] for r in requests]
    last = {(r["source"], r["batch"]): r for r in requests}
    seconds = sum(latencies)
    count = sum(r["count"] for r in last.values())
    chars = sum(r["chars"] for r in last.values())
    output = sum(r.get("returned", 0) for r in requests)
    timings = [r["timings"] for r in requests if r.get("timings")]
    result = {
        "calls": len(last),
        "attempts": len(requests),
        "retries": len(requests) - len(last),
        "errors": Counter(r["error"] for r in requests if "error" in r),
        "failures": sum("error" in r for r in last.values()),
        "empty": sum(r.get("returned") == 0 for r in last.values()),
        "seconds": seconds,
        "p50": percentile(latencies, 0.5),
        "p95": percentile(latencies, 0.95),
        "maximum": max(latencies, default=None),
        "items": count,
        "chars": chars,
        "returned": output,
        "items_per_s": count / seconds if seconds else None,
        "chars_per_s": chars / seconds if seconds else None,
        "requests_with_usage": sum(bool(r.get("usage")) for r in requests),
    }
    for kind in ("in", "out"):
        values = [tokens(r, kind) for r in requests if tokens(r, kind) is not None]
        result[kind + "_tokens"] = sum(values) if values else None
    for k in ("prompt", "predicted"):
        valid = [t for t in timings if t.get(k + "_ms") and k + "_n" in t]
        if valid:
            result[k + "_tok_s"] = (
                1000
                * sum(t[k + "_n"] for t in valid)
                / sum(t[k + "_ms"] for t in valid)
            )
    return result


def hardware(samples, requests):
    # Filter out setup, teardown, gaps and controls. Measure whole-host readings.
    records = [
        s
        for s in samples
        if s.get("gpus")
        and s["phase"] == "run"
        and any(r["at"] <= s["at"] <= r["at"] + r["seconds"] for r in requests)
    ]
    if not records:
        return {"samples": 0}

    def stats(v):
        return {"avg": mean(v), "peak": max(v)}

    devices = {}
    for gpu in records[0]["gpus"]:
        key = gpu["index"]
        rows = [g for s in records for g in s["gpus"] if g["index"] == key]
        devices[key] = {
            "name": gpu["name"],
            "utilization": stats([g["util"] for g in rows]),
            "vram_mib": stats([g["mem_used"] / (1024**2) for g in rows]),
            "watts": stats([g["power"] for g in rows]),
        }
    watts = stats([sum(g["power"] for g in s["gpus"]) for s in records])
    return {
        "samples": len(records),
        "devices": devices,
        "gpu_watts": watts,
        "cpu_percent": stats([s["cpu_pct"] for s in records]),
        "ram_gib": stats([s["ram_bytes"] / (1024**3) for s in records]),
        "gpu_wh_estimate": watts["avg"] * sum(r["seconds"] for r in requests) / 3600,
    }


def collect(requests, telemetry, selected):
    result = {}
    for stage in ("qwen", "decider", "pending", "control"):
        rows = [r for r in requests if r["stage"] == stage and r["source"] in selected]
        if not rows:
            continue
        result[stage] = performance(rows)
        if stage == "qwen":
            result[stage]["qwen_host"] = hardware(telemetry, rows)
    result["supplement_seconds"] = sum(
        result.get(k, {}).get("seconds", 0) for k in ("qwen", "decider")
    )
    return result
