import csv
import tempfile
import unittest
from pathlib import Path

from opem.analysis import cluster_bootstrap
from opem.cli import main as opem_main
from opem.experiments import monte_carlo_power, sensitivity_analysis
from opem.manifest import build_manifest
from opem.model import Case, Scenario, construct_controlled_workload, read_cases, run_scenario
from noaa21_downloader.cli import INVENTORY_FIELDS, load_config, write_csv


def case(name, seconds, sensitive=False, queue="q1", size=10_000_000):
    return Case(name, name, f"2025-01-01T00:00:{seconds:02d}+00:00", size, queue, "evaluation", sensitive)


class ModelTests(unittest.TestCase):
    def test_controlled_workload_builds_balanced_deterministic_queues(self):
        cases = [case(f"C{i:02d}", i, queue=f"orbit-{i:02d}") for i in range(16)]
        first = construct_controlled_workload(cases, 8, 0.5, 21021, "2000-01-01T00:00:00Z")
        second = construct_controlled_workload(cases, 8, 0.5, 21021, "2000-01-01T00:00:00Z")
        self.assertEqual(first, second)
        queues = {}
        for item in first:
            queues.setdefault(item.queue_id, []).append(item)
        self.assertEqual(len(queues), 2)
        for group in queues.values():
            self.assertEqual(len(group), 8)
            self.assertEqual(sum(item.time_sensitive for item in group), 4)
            self.assertEqual(len({item.acquisition_utc for item in group}), 1)
            self.assertTrue(all(item.source_queue_id.startswith("orbit-") for item in group))

    def test_controlled_workload_rejects_incomplete_queue(self):
        with self.assertRaises(ValueError):
            construct_controlled_workload(
                [case(f"C{i}", i) for i in range(7)], 8, 0.5, 1, "2000-01-01T00:00:00Z")

    def test_simulate_cli_writes_workload_results_and_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.csv"
            fields = ["case_id", "source_id", "acquisition_utc", "size_bytes", "queue_id",
                      "sample_role", "time_sensitive"]
            with manifest.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields); writer.writeheader()
                for i in range(16):
                    writer.writerow({"case_id": f"D{i:02d}", "source_id": f"S{i:02d}",
                                     "acquisition_utc": f"2025-01-01T00:00:{i:02d}Z",
                                     "size_bytes": 1_000_000 + i, "queue_id": f"orbit-{i:02d}",
                                     "sample_role": "development", "time_sensitive": "true"})
            config = Path(__file__).resolve().parents[1] / "study_config.toml"
            output = root / "pilot.csv"
            result = opem_main(["simulate", "--manifest", str(manifest), "--config", str(config),
                                "--output", str(output), "--sample-role", "development"])
            self.assertEqual(result, 0)
            with output.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            workload = output.with_suffix(".workload.csv")
            with workload.open("r", encoding="utf-8-sig", newline="") as handle:
                workload_rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 32)
            self.assertEqual(len(workload_rows), 16)
            self.assertEqual(len({row["queue_id"] for row in workload_rows}), 2)
            self.assertEqual(sum(row["time_sensitive"] == "True" for row in workload_rows), 8)
            self.assertTrue(output.with_suffix(".audit.json").exists())

    def test_sensitivity_summarizes_each_error_rate(self):
        cases = construct_controlled_workload(
            [case(f"C{i:02d}", i, queue=f"orbit-{i:02d}") for i in range(16)],
            8, 0.5, 21021, "2000-01-01T00:00:00Z")
        scenario = Scenario("queued", 150.0, 30.0, 2.0, 8, 0.1, 21021)
        summaries, details = sensitivity_analysis(cases, scenario, [0.0, 0.1], 10, 21021)
        self.assertEqual(len(summaries), 2)
        self.assertEqual(len(details), 20)
        self.assertEqual(summaries[0]["mean_erroneous_demotion_rate"], 0.0)

    def test_power_assessment_reports_candidate_design(self):
        rows = []
        for queue, effects in (("q1", [-5, -10]), ("q2", [-15, -20]),
                               ("q3", [-8, -12]), ("q4", [-18, -22])):
            for effect in effects:
                rows.append({"sample_role": "development", "scenario": "queued",
                             "time_sensitive": "true", "paired_difference_seconds": str(effect),
                             "queue_id": queue})
        result = monte_carlo_power(rows, [96], 100, 199, 21021, 10.0)
        self.assertEqual(result[0]["design_cases"], 96)
        self.assertEqual(result[0]["controlled_clusters"], 12)
        self.assertTrue(0 <= result[0]["estimated_power"] <= 1)

    def test_ai_priority_advances_sensitive_case_in_queued_run(self):
        cases = [case("A", 0), case("B", 1, True)]
        scenario = Scenario("queued", 8.0, 0.0, 0.0, 8, 0.0, 1)
        rows = {r["case_id"]: r for r in run_scenario(cases, scenario)}
        self.assertEqual(rows["B"]["ai_guided_queue_position"], 1)
        self.assertEqual(rows["B"]["conventional_queue_position"], 2)
        self.assertLess(rows["B"]["paired_difference_seconds"], 0)

    def test_routine_no_queue_has_only_inference_cost(self):
        rows = run_scenario([case("A", 0, True)], Scenario("routine", 8.0, 0.0, 2.0, 1, 0.0, 1))
        self.assertAlmostEqual(rows[0]["paired_difference_seconds"], 2.0)

    def test_incomplete_case_is_retained(self):
        c = Case("A", "A", "2025-01-01T00:00:00+00:00", 100, "q", "evaluation", True, False)
        row = run_scenario([c], Scenario("routine", 8.0, 0.0, 0.0, 1, 0.0, 1))[0]
        self.assertFalse(row["ai_guided_complete_rdr"])
        self.assertEqual(str(row["paired_difference_seconds"]), "nan")

    def test_invalid_inference_falls_back(self):
        row = run_scenario([case("A", 0)], Scenario("routine", 8.0, 0.0, -1.0, 1, 0.0, 1))[0]
        self.assertTrue(row["fallback"])

    def test_duplicate_manifest_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "m.csv"
            fields = ["case_id", "source_id", "acquisition_utc", "size_bytes", "queue_id", "sample_role", "time_sensitive"]
            with p.open("w", newline="") as h:
                w = csv.DictWriter(h, fieldnames=fields); w.writeheader()
                w.writerows([dict(case_id="A", source_id="1", acquisition_utc="2025-01-01T00:00:00Z", size_bytes=1, queue_id="q", sample_role="evaluation", time_sensitive="true"), dict(case_id="A", source_id="2", acquisition_utc="2025-01-01T00:00:01Z", size_bytes=1, queue_id="q", sample_role="evaluation", time_sensitive="true")])
            with self.assertRaises(ValueError): read_cases(p)

    def test_cluster_bootstrap_reports_clusters(self):
        rows = []
        for q, diff in (("q1", -10), ("q2", -20)):
            rows.append({"sample_role":"evaluation", "scenario":"queued", "time_sensitive":"true", "paired_difference_seconds":str(diff), "queue_id":q, "ai_guided_complete_rdr":"true", "erroneous_demotion":"false"})
        result = cluster_bootstrap(rows, 1000, 1)
        self.assertEqual(result["independent_clusters"], 2)
        self.assertEqual(result["mean_paired_difference_seconds"], -15)

    def test_manifest_uses_explicit_case_linkage_not_row_position(self):
        filename = ("RNSCA-RVIRS_j02_d20240501_t1234567_e1240267_b01234_"
                    "c20240501130000000000_noaa_ops.h5")
        url = f"https://order.class.noaa.gov/downloads/public/test/001/{filename}"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / filename
            source.write_bytes(b"\x89HDF\r\n\x1a\n" + b"data")
            import hashlib
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            inventory = root / "inventory.csv"
            row = {field: "" for field in INVENTORY_FIELDS}
            row.update(case_ids="N21-002", sample_roles="development", filename=filename, url=url,
                       status="complete", local_path=str(source), sha256=digest)
            write_csv(inventory, INVENTORY_FIELDS, [row])
            cases = root / "cases.csv"
            with cases.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["case_id", "sample_role"]); writer.writeheader()
                writer.writerows([{"case_id": "N21-001", "sample_role": "development"},
                                  {"case_id": "N21-002", "sample_role": "development"}])
            config = load_config(Path(__file__).resolve().parents[1] / "config.toml")
            destination = root / "manifest.csv"
            build_manifest(inventory, cases, root, destination, config)
            with destination.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["case_id"], "N21-002")
            self.assertEqual(rows[0]["acquisition_utc"], "2024-05-01T12:34:56.700000+00:00")


if __name__ == "__main__":
    unittest.main()
