from __future__ import annotations

import csv
import math
import random
import statistics
from pathlib import Path


def read_results(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def cluster_bootstrap(rows: list[dict[str, str]], repetitions: int, seed: int) -> dict:
    eligible = [r for r in rows if r["sample_role"] == "evaluation" and r["scenario"] == "queued"
                and r["time_sensitive"].lower() == "true" and r["paired_difference_seconds"].lower() != "nan"]
    clusters: dict[str, list[float]] = {}
    for r in eligible:
        clusters.setdefault(r["queue_id"], []).append(float(r["paired_difference_seconds"]))
    if len(clusters) < 2:
        raise ValueError("At least two independent queue clusters are required")
    keys = sorted(clusters)
    observed = statistics.fmean(x for values in clusters.values() for x in values)
    rng = random.Random(seed)
    estimates = []
    for _ in range(repetitions):
        sampled = [rng.choice(keys) for _ in keys]
        values = [x for key in sampled for x in clusters[key]]
        estimates.append(statistics.fmean(values))
    estimates.sort()
    def quantile(p: float) -> float:
        i = (len(estimates) - 1) * p; lo = int(i); hi = min(lo + 1, len(estimates) - 1)
        return estimates[lo] * (hi - i) + estimates[hi] * (i - lo)
    two_sided_p = min(1.0, 2 * min(sum(x <= 0 for x in estimates) / repetitions,
                                   sum(x >= 0 for x in estimates) / repetitions))
    return {"estimand": "mean AI-guided minus conventional latency, seconds",
            "mean_paired_difference_seconds": observed, "ci_95_lower": quantile(.025),
            "ci_95_upper": quantile(.975), "bootstrap_two_sided_p": two_sided_p,
            "eligible_cases": len(eligible), "independent_clusters": len(clusters),
            "bootstrap_repetitions": repetitions, "seed": seed,
            "complete_rdr_rate": sum(r["ai_guided_complete_rdr"].lower() == "true" for r in eligible) / len(eligible),
            "erroneous_demotion_rate": sum(r["erroneous_demotion"].lower() == "true" for r in eligible) / len(eligible)}
