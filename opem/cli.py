from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from noaa21_downloader.cli import load_config
from .analysis import cluster_bootstrap, read_results
from .experiments import monte_carlo_power, sensitivity_analysis
from .manifest import build_manifest
from .model import (Scenario, audit_record, construct_controlled_workload, read_cases, run_scenario,
                    write_json, write_records, write_workload)


def model_config(path: Path) -> dict:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="opem", description="NOAA-21 VIIRS paired prioritization evaluation")
    sub = parser.add_subparsers(dest="command", required=True)
    manifest = sub.add_parser("manifest"); manifest.add_argument("--downloader-config", type=Path, default=Path("config.toml")); manifest.add_argument("--inventory", type=Path, default=Path("output/class_inventory.csv")); manifest.add_argument("--selected-cases", type=Path, default=Path("output/selected_cases.csv")); manifest.add_argument("--output", type=Path, default=Path("study/case_manifest.csv"))
    simulate = sub.add_parser("simulate"); simulate.add_argument("--manifest", type=Path, default=Path("study/case_manifest.csv")); simulate.add_argument("--config", type=Path, default=Path("study_config.toml")); simulate.add_argument("--output", type=Path, default=Path("study/results/paired_results.csv")); simulate.add_argument("--sample-role", choices=("development", "evaluation"), default="evaluation")
    analyze = sub.add_parser("analyze"); analyze.add_argument("--results", type=Path, default=Path("study/results/paired_results.csv")); analyze.add_argument("--repetitions", type=int, default=10000); analyze.add_argument("--seed", type=int, default=21021); analyze.add_argument("--output", type=Path, default=Path("study/results/confirmatory_analysis.json"))
    sensitivity = sub.add_parser("sensitivity"); sensitivity.add_argument("--manifest", type=Path, default=Path("study/development_case_manifest.csv")); sensitivity.add_argument("--config", type=Path, default=Path("study_config.toml")); sensitivity.add_argument("--sample-role", choices=("development", "evaluation"), default="development"); sensitivity.add_argument("--error-rates", default="0,0.05,0.10,0.20"); sensitivity.add_argument("--repetitions", type=int, default=1000); sensitivity.add_argument("--seed", type=int, default=21021); sensitivity.add_argument("--output", type=Path, default=Path("study/results/pilot_sensitivity.json"))
    power = sub.add_parser("power"); power.add_argument("--pilot-results", type=Path, default=Path("study/results/development_paired_results.csv")); power.add_argument("--designs", default="96,128,160,192"); power.add_argument("--studies", type=int, default=10000); power.add_argument("--bootstrap-repetitions", type=int, default=499); power.add_argument("--seed", type=int, default=21021); power.add_argument("--practical-threshold-seconds", type=float, required=True); power.add_argument("--output", type=Path, default=Path("study/results/power_assessment.json"))
    args = parser.parse_args(argv)
    if args.command == "manifest":
        config = load_config(args.downloader_config)
        build_manifest(args.inventory, args.selected_cases, Path(config["paths"]["download_directory"]), args.output, config)
    elif args.command == "simulate":
        cfg = model_config(args.config)
        source_cases = [c for c in read_cases(args.manifest) if c.sample_role == args.sample_role]
        workload_cfg = cfg["workload"]
        if cfg["queued"]["queue_depth"] != workload_cfg["queue_depth"]:
            raise ValueError("queued.queue_depth must match workload.queue_depth")
        cases = construct_controlled_workload(
            source_cases, workload_cfg["queue_depth"], workload_cfg["priority_fraction"],
            workload_cfg["seed"], workload_cfg["release_time_utc"])
        queue_count = len({case.queue_id for case in cases})
        if queue_count < 2:
            raise ValueError("At least two controlled multi-case queues are required")
        workload_path = args.output.with_suffix(".workload.csv")
        write_workload(workload_path, cases)
        rows = []
        for name in ("routine", "queued"):
            s = cfg[name]; rows.extend(run_scenario(cases, Scenario(name=name, **s)))
        write_records(args.output, rows)
        write_json(args.output.with_suffix(".audit.json"), audit_record(
            args.manifest, args.config, workload_path, args.output, sys.argv, workload_cfg))
    elif args.command == "analyze":
        if args.repetitions < 1000: raise ValueError("Use at least 1,000 bootstrap repetitions")
        result = cluster_bootstrap(read_results(args.results), args.repetitions, args.seed)
        write_json(args.output, result); print(json.dumps(result, indent=2))
    elif args.command == "sensitivity":
        cfg = model_config(args.config)
        source_cases = [case for case in read_cases(args.manifest) if case.sample_role == args.sample_role]
        workload_cfg = cfg["workload"]
        cases = construct_controlled_workload(source_cases, workload_cfg["queue_depth"],
                                              workload_cfg["priority_fraction"], workload_cfg["seed"],
                                              workload_cfg["release_time_utc"])
        rates = [float(value.strip()) for value in args.error_rates.split(",") if value.strip()]
        summaries, details = sensitivity_analysis(cases, Scenario(name="queued", **cfg["queued"]),
                                                  rates, args.repetitions, args.seed)
        write_json(args.output, {"created_utc": datetime.now(timezone.utc).isoformat(),
                                 "manifest": str(args.manifest), "manifest_sha256": file_digest(args.manifest),
                                 "config": str(args.config), "config_sha256": file_digest(args.config),
                                 "sample_role": args.sample_role, "summaries": summaries})
        write_records(args.output.with_suffix(".replications.csv"), details)
        print(json.dumps(summaries, indent=2))
    else:
        designs = [int(value.strip()) for value in args.designs.split(",") if value.strip()]
        result = monte_carlo_power(read_results(args.pilot_results), designs, args.studies,
                                   args.bootstrap_repetitions, args.seed,
                                   args.practical_threshold_seconds)
        write_json(args.output, {"created_utc": datetime.now(timezone.utc).isoformat(),
                                 "pilot_results": str(args.pilot_results),
                                 "pilot_results_sha256": file_digest(args.pilot_results),
                                 "simulated_studies_per_design": args.studies,
                                 "cluster_bootstrap_repetitions": args.bootstrap_repetitions,
                                 "practical_threshold_seconds": abs(args.practical_threshold_seconds),
                                 "designs": result})
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
