from __future__ import annotations

import csv
import html
import http.cookiejar
import json
import logging
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .cli import write_csv


SEARCH_URL = "https://www.class.noaa.gov/search/VIIRS_RDR"
USER_AGENT = "NOAA21-VIIRS-OPEM-Research/0.3.1"

CANDIDATE_FIELDS = [
    "case_id", "event_id", "event_type", "event_latitude", "event_longitude", "inventory_id",
    "uuid", "satellite", "datatype", "observation_start_utc", "observation_end_utc", "filename",
    "orbit", "detail_url", "nw_latitude", "nw_longitude", "ne_latitude", "ne_longitude",
    "se_latitude", "se_longitude", "sw_latitude", "sw_longitude", "contains_event",
    "event_time_offset_seconds", "selected", "selection_reason", "search_status", "searched_utc", "error",
]


def _strip(value: str) -> str:
    value = re.sub(r"<wbr\s*/?>", "", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    return " ".join(html.unescape(value).split())


def parse_result_rows(document: str, base_url: str = "https://www.class.noaa.gov") -> list[dict[str, str]]:
    rows = []
    for block in re.findall(r"<tr>\s*(.*?)\s*</tr>", document, flags=re.I | re.S):
        detail = re.search(r'href="(/details/VIIRS_RDR/[^\"]+)"', block, flags=re.I)
        uuid = re.search(r'name="items\[\d+\]\.uuid" value="([^"]+)"', block, flags=re.I)
        if not detail or not uuid:
            continue
        cells = [_strip(cell) for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", block, flags=re.I | re.S)]
        if len(cells) < 9:
            continue
        rows.append({
            "inventory_id": cells[2], "uuid": uuid.group(1), "satellite": cells[3], "datatype": cells[4],
            "observation_start_utc": cells[5], "observation_end_utc": cells[6], "filename": cells[7],
            "orbit": cells[8], "detail_url": urllib.parse.urljoin(base_url, detail.group(1)),
        })
    return rows


def parse_footprint(document: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for corner in ("nw", "ne", "se", "sw"):
        for axis in ("latitude", "longitude"):
            match = re.search(rf'name="{corner}_{axis}"\s+type="hidden"\s+value="([^"]+)"', document, re.I)
            if not match:
                raise ValueError(f"Missing {corner}_{axis} in CLASS detail page")
            values[f"{corner}_{axis}"] = match.group(1)
    return values


def point_in_polygon(latitude: float, longitude: float, footprint: dict[str, str]) -> bool:
    polygon = [(float(footprint[f"{c}_longitude"]), float(footprint[f"{c}_latitude"]))
               for c in ("nw", "ne", "se", "sw")]
    inside = False
    j = len(polygon) - 1
    for i, (xi, yi) in enumerate(polygon):
        xj, yj = polygon[j]
        intersects = ((yi > latitude) != (yj > latitude)) and (
            longitude < (xj - xi) * (latitude - yi) / ((yj - yi) or 1e-15) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


class ClassSession:
    def __init__(self, timeout: int = 120):
        self.timeout = timeout
        jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def get(self, url: str) -> str:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with self.opener.open(request, timeout=self.timeout) as response:
            return response.read().decode("iso-8859-1", "replace")

    def search(self, case: dict[str, str]) -> list[dict[str, str]]:
        page = self.get(SEARCH_URL)
        csrf = re.search(r'name="_csrf" value="([^"]+)"', page)
        if not csrf:
            raise RuntimeError("CLASS search token was not found")
        start = datetime.fromisoformat(case["class_search_start_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
        end = datetime.fromisoformat(case["class_search_end_utc"].replace("Z", "+00:00")).astimezone(timezone.utc)
        fields = [
            ("_csrf", csrf.group(1)), ("datatypeFamily", "VIIRS_RDR"),
            ("nlat", case["max_latitude"]), ("wlon", case["min_longitude"]),
            ("elon", case["max_longitude"]), ("slat", case["min_latitude"]), ("minDiff", "0.0"),
            ("maxSearchDays", "366"), ("startDate", start.strftime("%Y-%m-%d")),
            ("startTime", start.strftime("%H:%M:%S")), ("endDate", end.strftime("%Y-%m-%d")),
            ("endTime", end.strftime("%H:%M:%S")), ("betweenThrough", "T"),
            ("criteria[Datatype]", "VIIRSSCRDR"), ("_criteria[Datatype]", "on"),
            ("criteria[Satellite]", "J02"), ("_criteria[Satellite]", "1"), ("searchMode", "search"),
        ]
        request = urllib.request.Request(SEARCH_URL, data=urllib.parse.urlencode(fields).encode(),
                                         headers={"Content-Type": "application/x-www-form-urlencoded",
                                                  "User-Agent": USER_AGENT})
        with self.opener.open(request, timeout=self.timeout) as response:
            results = response.read().decode("iso-8859-1", "replace")
        rows = parse_result_rows(results)
        for row in rows:
            row.update(parse_footprint(self.get(row["detail_url"])))
        return rows


def automate_plan(plan: Path, output: Path, limit: int | None = None, delay_seconds: float = 1.0) -> Path:
    with plan.open("r", encoding="utf-8-sig", newline="") as handle:
        cases = list(csv.DictReader(handle))
    if limit is not None:
        cases = cases[:limit]
    completed: set[str] = set()
    rows: list[dict[str, str]] = []
    if output.exists():
        with output.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        completed = {r["case_id"] for r in rows if r.get("search_status") == "complete"}
    session = ClassSession()
    for index, case in enumerate(cases, start=1):
        if case["case_id"] in completed:
            logging.info("Skipping completed CLASS search %s", case["case_id"])
            continue
        logging.info("Searching CLASS for %s (%s of %s)", case["case_id"], index, len(cases))
        case_rows: list[dict[str, str]] = []
        try:
            found = session.search(case)
            lat, lon = float(case["begin_latitude"]), float(case["begin_longitude"])
            for item in found:
                observation_start = datetime.fromisoformat(item["observation_start_utc"].replace(" ", "T") + "+00:00")
                observation_end = datetime.fromisoformat(item["observation_end_utc"].replace(" ", "T") + "+00:00")
                event_time = (datetime.fromisoformat(case["class_search_start_utc"].replace("Z", "+00:00"))
                              + (datetime.fromisoformat(case["class_search_end_utc"].replace("Z", "+00:00"))
                                 - datetime.fromisoformat(case["class_search_start_utc"].replace("Z", "+00:00"))) / 2)
                midpoint = observation_start + (observation_end - observation_start) / 2
                offset = abs((midpoint - event_time).total_seconds())
                item.update(case_id=case["case_id"], event_id=case["event_id"], event_type=case["event_type"],
                            event_latitude=case["begin_latitude"], event_longitude=case["begin_longitude"],
                            contains_event=str(point_in_polygon(lat, lon, item)).lower(), search_status="complete",
                            event_time_offset_seconds=f"{offset:.3f}", selected="false", selection_reason="",
                            searched_utc=datetime.now(timezone.utc).isoformat(), error="")
                case_rows.append(item)
            eligible = [r for r in case_rows if r["contains_event"] == "true"]
            if eligible:
                chosen = min(eligible, key=lambda r: (float(r["event_time_offset_seconds"]), r["filename"]))
                chosen["selected"] = "true"
                chosen["selection_reason"] = "Footprint contains event; closest observation midpoint to event time"
            if not found:
                case_rows.append({"case_id": case["case_id"], "event_id": case["event_id"],
                                  "event_type": case["event_type"], "event_latitude": case["begin_latitude"],
                                  "event_longitude": case["begin_longitude"], "contains_event": "false",
                                  "search_status": "complete", "searched_utc": datetime.now(timezone.utc).isoformat(),
                                  "error": "No CLASS results"})
        except Exception as exc:
            logging.exception("CLASS search failed for %s", case["case_id"])
            case_rows.append({"case_id": case["case_id"], "event_id": case.get("event_id", ""),
                              "event_type": case.get("event_type", ""), "event_latitude": case.get("begin_latitude", ""),
                              "event_longitude": case.get("begin_longitude", ""), "contains_event": "false",
                              "search_status": "failed", "searched_utc": datetime.now(timezone.utc).isoformat(),
                              "error": str(exc)})
        rows = [r for r in rows if r.get("case_id") != case["case_id"]] + case_rows
        write_csv(output, CANDIDATE_FIELDS, rows)
        selections = output.with_name(output.stem.replace("candidates", "selections") + output.suffix)
        write_csv(selections, CANDIDATE_FIELDS,
                  (r for r in rows if r.get("selected") == "true" and r.get("search_status") == "complete"))
        if delay_seconds and index < len(cases):
            time.sleep(delay_seconds)
    audit = {"created_utc": datetime.now(timezone.utc).isoformat(), "source_plan": str(plan),
             "cases_requested": len(cases), "cases_completed": len({r["case_id"] for r in rows if r.get("search_status") == "complete"}),
             "candidate_records": len([r for r in rows if r.get("inventory_id")]),
             "selected_records": len([r for r in rows if r.get("selected") == "true"]),
             "selection_rule": "footprint contains event; choose closest observation midpoint to event time",
             "final_order_submitted": False}
    output.with_suffix(".audit.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    failed = sorted({r["case_id"] for r in rows if r.get("search_status") == "failed"})
    if failed:
        raise RuntimeError(
            f"CLASS search failed for {len(failed)} cases. Progress was saved; rerun the command to resume."
        )
    return output
