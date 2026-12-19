from __future__ import annotations

import csv
import hashlib
from datetime import datetime, timezone
from pathlib import Path

from noaa21_downloader.cli import parse_rdr_url, read_csv, write_csv


FIELDS = ["case_id", "source_id", "acquisition_utc", "size_bytes", "queue_id", "sample_role",
          "time_sensitive", "complete_source", "source_path", "source_sha256", "provenance"]


def build_manifest(inventory: Path, selected_cases: Path, download_directory: Path, destination: Path, config: dict) -> Path:
    inventory_rows = [r for r in read_csv(inventory) if r.get("status") == "complete"]
    cases = read_csv(selected_cases)
    cases_by_id = {row.get("case_id", ""): row for row in cases if row.get("case_id")}
    if len(cases_by_id) != len(cases):
        raise ValueError("Selected cases contain missing or duplicate case_id values")
    output = []
    seen_cases: set[str] = set()
    for item in inventory_rows:
        parsed = parse_rdr_url(item["url"], config)
        if not parsed:
            continue
        case_ids = [value for value in item.get("case_ids", "").split(";") if value]
        if not case_ids:
            raise ValueError(f"Downloaded granule is not linked to a case: {parsed['filename']}")
        source = Path(item.get("local_path") or (download_directory / parsed["filename"]))
        if not source.exists():
            raise ValueError(f"Completed inventory file is missing locally: {source}")
        digest_state = hashlib.sha256()
        with source.open("rb") as handle:
            while block := handle.read(4 * 1024 * 1024):
                digest_state.update(block)
        digest = digest_state.hexdigest()
        if item.get("sha256") and digest != item["sha256"]:
            raise ValueError(f"Checksum mismatch for completed granule: {parsed['filename']}")
        for case_id in case_ids:
            if case_id not in cases_by_id:
                raise ValueError(f"Inventory references unknown case_id {case_id}")
            if case_id in seen_cases:
                raise ValueError(f"Multiple completed granules are linked to case_id {case_id}")
            case = cases_by_id[case_id]
            output.append({"case_id": case_id, "source_id": parsed["filename"],
                "acquisition_utc": parsed["start_utc"], "size_bytes": source.stat().st_size,
                "queue_id": f"orbit-{parsed['orbit']}", "sample_role": case["sample_role"],
                "time_sensitive": "true", "complete_source": "true", "source_path": str(source),
                "source_sha256": digest, "provenance": item["url"]})
            seen_cases.add(case_id)
    if not output:
        raise ValueError("No completed downloaded RDR files were available for the manifest")
    write_csv(destination, FIELDS, output)
    return destination
