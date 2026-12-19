from __future__ import annotations

import math
import random
import statistics
from dataclasses import replace

from .model import Case, Scenario, run_scenario


def quantile(values: list[float], probability: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] * (upper - position) + ordered[upper] * (position - lower)


def sensitivity_analysis(cases: list[Case], scenario: Scenario, error_rates: list[float],
                         repetitions: int, seed: int) -> tuple[list[dict], list[dict]]:
    if repetitions < 1:
        raise ValueError("Sensitivity repetitions must be positive")
    summaries: list[dict] = []
    details: list[dict] = []
    for rate in error_rates:
        if not 0 <= rate <= 1:
            raise ValueError("Ranking-error rates must be between zero and one")
        means: list[float] = []
        demotion_rates: list[float] = []
        harm_rates: list[float] = []
        worst_delays: list[float] = []
        for repetition in range(repetitions):
            run = replace(scenario, ranking_error_probability=rate, seed=seed + repetition)
            rows = run_scenario(cases, run)
            eligible = [row for row in rows if row["time_sensitive"] and
                        math.isfinite(float(row["paired_difference_seconds"]))]
            differences = [float(row["paired_difference_seconds"]) for row in eligible]
            mean = statistics.fmean(differences)
            demotion = sum(bool(row["erroneous_demotion"]) for row in eligible) / len(eligible)
            harm = sum(value > 0 for value in differences) / len(differences)
            worst = max(differences)
            means.append(mean); demotion_rates.append(demotion); harm_rates.append(harm); worst_delays.append(worst)
            details.append({"ranking_error_probability": rate, "repetition": repetition + 1,
                            "seed": seed + repetition, "mean_paired_difference_seconds": mean,
                            "erroneous_demotion_rate": demotion, "priority_harm_rate": harm,
                            "worst_priority_delay_seconds": worst})
        summaries.append({
            "ranking_error_probability": rate,
            "repetitions": repetitions,
            "mean_paired_difference_seconds": statistics.fmean(means),
            "simulation_interval_95_lower": quantile(means, 0.025),
            "simulation_interval_95_upper": quantile(means, 0.975),
            "probability_mean_benefit": sum(value < 0 for value in means) / repetitions,
            "mean_erroneous_demotion_rate": statistics.fmean(demotion_rates),
            "mean_priority_harm_rate": statistics.fmean(harm_rates),
            "mean_worst_priority_delay_seconds": statistics.fmean(worst_delays),
            "maximum_worst_priority_delay_seconds": max(worst_delays),
        })
    return summaries, details


def monte_carlo_power(pilot_rows: list[dict[str, str]], designs: list[int], studies: int,
                      bootstrap_repetitions: int, seed: int,
                      practical_threshold_seconds: float) -> list[dict]:
    if studies < 100:
        raise ValueError("Use at least 100 simulated studies")
    if bootstrap_repetitions < 199:
        raise ValueError("Use at least 199 cluster-bootstrap repetitions")
    eligible = [row for row in pilot_rows if row["sample_role"] == "development" and
                row["scenario"] == "queued" and row["time_sensitive"].lower() == "true" and
                row["paired_difference_seconds"].lower() != "nan"]
    clusters: dict[str, list[float]] = {}
    for row in eligible:
        clusters.setdefault(row["queue_id"], []).append(float(row["paired_difference_seconds"]))
    cluster_effects = [statistics.fmean(values) for values in clusters.values()]
    if len(cluster_effects) < 3:
        raise ValueError("At least three pilot clusters are required for power estimation")
    pilot_mean = statistics.fmean(cluster_effects)
    pilot_sd = statistics.stdev(cluster_effects)
    results: list[dict] = []
    for design in designs:
        if design <= 0 or design % 8:
            raise ValueError("Every candidate sample size must be a positive multiple of eight")
        cluster_count = design // 8
        rng = random.Random(f"{seed}:power:{design}")
        significant = 0
        practical = 0
        means: list[float] = []
        for _ in range(studies):
            simulated = [rng.gauss(pilot_mean, pilot_sd) for _ in range(cluster_count)]
            observed = statistics.fmean(simulated)
            means.append(observed)
            estimates = []
            for _ in range(bootstrap_repetitions):
                estimates.append(statistics.fmean(rng.choice(simulated) for _ in range(cluster_count)))
            upper = quantile(estimates, 0.975)
            significant += upper < 0
            practical += observed <= -abs(practical_threshold_seconds)
        power = significant / studies
        results.append({
            "design_cases": design,
            "controlled_clusters": cluster_count,
            "simulated_studies": studies,
            "cluster_bootstrap_repetitions": bootstrap_repetitions,
            "estimated_power": power,
            "monte_carlo_standard_error": math.sqrt(power * (1 - power) / studies),
            "practical_threshold_seconds": abs(practical_threshold_seconds),
            "probability_meeting_practical_threshold": practical / studies,
            "mean_simulated_effect_seconds": statistics.fmean(means),
            "pilot_cluster_mean_seconds": pilot_mean,
            "pilot_cluster_sd_seconds": pilot_sd,
            "distribution_assumption": "Normal cluster effects parameterized from development pilot",
            "seed": seed,
        })
    return results
