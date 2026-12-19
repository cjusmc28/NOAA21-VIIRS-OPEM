"""Recompute and verify the dissertation's archived primary analysis."""
import json
from pathlib import Path
from opem.analysis import cluster_bootstrap, read_results

data = Path(__file__).resolve().parent / "reproduction"
results = read_results(data / "evaluation_paired_results.csv")
actual = cluster_bootstrap(results, repetitions=10000, seed=21021)
expected = json.loads((data / "confirmatory_analysis.json").read_text(encoding="utf-8-sig"))
if actual != expected:
    raise SystemExit("Recomputed results differ from the archived analysis.")
print(json.dumps(actual, indent=2))
