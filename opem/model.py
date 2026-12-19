from __future__ import annotations

import csv
import hashlib
import json
import math
import random
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import simpy


@dataclass(frozen=True)
class Case:
    case_id: str
    source_id: str
    acquisition_utc: str
    size_bytes: int
    queue_id: str
    sample_role: str
    time_sensitive: bool
    complete_source: bool = True
    source_path: str = ""
    source_sha256: str = ""
    source_acquisition_utc: str = ""
    source_queue_id: str = ""
    baseline_position: int = 0


@dataclass(frozen=True)
class Scenario:
    name: str
    transfer_rate_mbps: float
    ground_assembly_seconds: float
    inference_seconds: float
    queue_depth: int
    ranking_error_probability: float
    seed: int


def _truth(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y"}


def read_cases(path: Path) -> list[Case]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    required = {"case_id", "source_id", "acquisition_utc", "size_bytes", "queue_id", "sample_role", "time_sensitive"}
    if not rows or not required.issubset(rows[0]):
        raise ValueError(f"Manifest must contain: {', '.join(sorted(required))}")
    cases = [Case(
        case_id=r["case_id"], source_id=r["source_id"], acquisition_utc=r["acquisition_utc"],
        size_bytes=int(r["size_bytes"]), queue_id=r["queue_id"], sample_role=r["sample_role"],
        time_sensitive=_truth(r["time_sensitive"]), complete_source=_truth(r.get("complete_source", "true")),
        source_path=r.get("source_path", ""), source_sha256=r.get("source_sha256", ""),
        source_acquisition_utc=r.get("source_acquisition_utc", "") or r["acquisition_utc"],
        source_queue_id=r.get("source_queue_id", "") or r["queue_id"],
        baseline_position=int(r.get("baseline_position", "0") or 0),
    ) for r in rows]
    if len({c.case_id for c in cases}) != len(cases):
        raise ValueError("case_id values must be unique")
    return cases


def construct_controlled_workload(cases: list[Case], queue_depth: int, priority_fraction: float,
                                  seed: int, release_time_utc: str) -> list[Case]:
    """Create deterministic equivalent queues while preserving NOAA source provenance."""
    if queue_depth < 2:
        raise ValueError("Controlled queue depth must be at least two")
    if not 0 < priority_fraction < 1:
        raise ValueError("Priority fraction must be between zero and one")
    if not cases or len(cases) % queue_depth:
        raise ValueError(f"Case count must be a positive multiple of queue depth {queue_depth}")
    release = datetime.fromisoformat(release_time_utc.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    shuffled = sorted(cases, key=lambda c: c.case_id)
    random.Random(seed).shuffle(shuffled)
    priority_count = round(queue_depth * priority_fraction)
    if priority_count <= 0 or priority_count >= queue_depth:
        raise ValueError("Priority prevalence must produce both priority and routine payloads in every queue")
    result: list[Case] = []
    role = cases[0].sample_role
    if any(case.sample_role != role for case in cases):
        raise ValueError("Construct one controlled workload for one sample role at a time")
    for queue_index, start in enumerate(range(0, len(shuffled), queue_depth), start=1):
        block = shuffled[start:start + queue_depth]
        priority_positions = set(random.Random(f"{seed}:priority:{queue_index}").sample(range(queue_depth), priority_count))
        queue_id = f"workload-{role}-{queue_index:03d}"
        for position, case in enumerate(block, start=1):
            result.append(replace(
                case,
                acquisition_utc=release,
                queue_id=queue_id,
                time_sensitive=(position - 1) in priority_positions,
                source_acquisition_utc=case.source_acquisition_utc or case.acquisition_utc,
                source_queue_id=case.source_queue_id or case.queue_id,
                baseline_position=position,
            ))
    return result


def _acquisition_seconds(cases: list[Case]) -> dict[str, float]:
    parsed = {c.case_id: datetime.fromisoformat(c.acquisition_utc.replace("Z", "+00:00")).astimezone(timezone.utc) for c in cases}
    origin = min(parsed.values())
    return {k: (v - origin).total_seconds() for k, v in parsed.items()}


def _ordered(group: list[Case], approach: str, scenario: Scenario, rng: random.Random) -> tuple[list[Case], set[str], bool]:
    baseline = sorted(group, key=lambda c: (c.baseline_position, c.case_id))
    if approach == "conventional":
        return baseline, set(), False
    if not math.isfinite(scenario.inference_seconds) or scenario.inference_seconds < 0:
        return baseline, set(), True
    scored: list[tuple[int, str, Case]] = []
    demotions: set[str] = set()
    for case in baseline:
        predicted = case.time_sensitive
        if rng.random() < scenario.ranking_error_probability:
            predicted = not predicted
            if case.time_sensitive and not predicted:
                demotions.add(case.case_id)
        scored.append((0 if predicted else 1, case.baseline_position, case))
    return [x[2] for x in sorted(scored, key=lambda x: (x[0], x[1], x[2].case_id))], demotions, False


def run_scenario(cases: list[Case], scenario: Scenario) -> list[dict]:
    """Run paired deterministic queues. Times are modeled seconds, not measured flight performance."""
    if scenario.transfer_rate_mbps <= 0 or scenario.ground_assembly_seconds < 0:
        raise ValueError("Transfer rate must be positive and assembly time nonnegative")
    acquisition = _acquisition_seconds(cases)
    results: list[dict] = []
    groups: dict[str, list[Case]] = {}
    for case in cases:
        groups.setdefault(case.queue_id, []).append(case)
    for queue_id, group in sorted(groups.items()):
        if scenario.name == "routine":
            batches = [[c] for c in sorted(group, key=lambda c: (c.acquisition_utc, c.case_id))]
        else:
            depth = max(1, scenario.queue_depth)
            ordered_source = sorted(group, key=lambda c: (c.acquisition_utc, c.case_id))
            batches = [ordered_source[i:i + depth] for i in range(0, len(ordered_source), depth)]
        for batch_index, batch in enumerate(batches):
            paired: dict[str, dict[str, float | int | bool]] = {}
            for approach in ("conventional", "ai_guided"):
                rng = random.Random(f"{scenario.seed}:{scenario.name}:{queue_id}:{batch_index}:{approach}")
                order, demotions, fallback = _ordered(batch, approach, scenario, rng)
                origin = max(acquisition[c.case_id] for c in batch)
                env = simpy.Environment(initial_time=origin)
                if approach == "ai_guided" and not fallback:
                    env.run(until=env.timeout(scenario.inference_seconds))
                for position, case in enumerate(order, start=1):
                    transfer = (case.size_bytes * 8) / (scenario.transfer_rate_mbps * 1_000_000)
                    env.run(until=env.timeout(transfer))
                    complete = bool(case.complete_source)
                    available = env.now + scenario.ground_assembly_seconds if complete else math.nan
                    paired.setdefault(case.case_id, {})[f"{approach}_latency_seconds"] = available - acquisition[case.case_id] if complete else math.nan
                    paired[case.case_id][f"{approach}_queue_position"] = position
                    paired[case.case_id][f"{approach}_complete_rdr"] = complete
                    paired[case.case_id]["erroneous_demotion"] = case.case_id in demotions
                    paired[case.case_id]["fallback"] = fallback
            for case in batch:
                row = {"case_id": case.case_id, "source_id": case.source_id, "sample_role": case.sample_role,
                       "queue_id": queue_id, "scenario": scenario.name, "time_sensitive": case.time_sensitive,
                       "size_bytes": case.size_bytes, "baseline_position": case.baseline_position,
                       "source_acquisition_utc": case.source_acquisition_utc,
                       "source_queue_id": case.source_queue_id, **paired[case.case_id]}
                a = row["ai_guided_latency_seconds"]
                b = row["conventional_latency_seconds"]
                row["paired_difference_seconds"] = a - b if math.isfinite(a) and math.isfinite(b) else math.nan
                results.append(row)
    return results


def write_records(path: Path, rows: Iterable[dict]) -> None:
    rows = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        raise ValueError("No records to write")
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)
    temporary.replace(path)


def write_workload(path: Path, cases: Iterable[Case]) -> None:
    rows = [asdict(case) for case in cases]
    write_records(path, rows)


def audit_record(manifest: Path, config: Path, workload: Path, output: Path, command: list[str],
                 workload_parameters: dict) -> dict:
    def digest(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    return {"created_utc": datetime.now(timezone.utc).isoformat(), "manifest": str(manifest),
            "manifest_sha256": digest(manifest), "config": str(config), "config_sha256": digest(config),
            "workload": str(workload), "workload_sha256": digest(workload),
            "workload_parameters": workload_parameters,
            "output": str(output), "command": command, "model_version": "0.3.1"}


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)
