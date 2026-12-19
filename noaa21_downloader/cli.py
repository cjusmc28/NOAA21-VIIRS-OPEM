from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import html.parser
import logging
import math
import random
import re
import shutil
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable


RDR_PATTERN = re.compile(
    r"^RNSCA-RVIRS_(?P<satellite>j02)_d(?P<date>\d{8})_t(?P<start>\d{7})_e(?P<end>\d{7})_b(?P<orbit>\d{5})_c(?P<created>\d{20}).*\.h5$",
    re.IGNORECASE,
)
HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"


class LinkParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def load_config(path: Path) -> dict:
    with path.open("rb") as handle:
        config = tomllib.load(handle)
    base = path.resolve().parent
    for key in ("cache_directory", "output_directory", "download_directory"):
        candidate = Path(config["paths"][key])
        config["paths"][key] = candidate if candidate.is_absolute() else base / candidate
    for key in ("cache_directory", "output_directory", "download_directory"):
        Path(config["paths"][key]).mkdir(parents=True, exist_ok=True)
    study = config["study"]
    start = date.fromisoformat(study["start_date"])
    end = date.fromisoformat(study["end_date"])
    if start > end:
        raise ValueError("Study start_date must not be after end_date")
    if not (-90 <= study["min_latitude"] < study["max_latitude"] <= 90):
        raise ValueError("Study latitude bounds are invalid")
    if not (-180 <= study["min_longitude"] < study["max_longitude"] <= 180):
        raise ValueError("Study longitude bounds are invalid")
    if study["development_cases"] <= 0 or study["development_cases"] > study["total_cases"]:
        raise ValueError("development_cases must be positive and no greater than total_cases")
    download = config["download"]
    if download["timeout_seconds"] <= 0 or download["retries"] <= 0 or download["chunk_megabytes"] <= 0:
        raise ValueError("Download timeout, retries, and chunk size must be positive")
    return config


def setup_logging(config: dict) -> None:
    output = Path(config["paths"]["output_directory"])
    output.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(output / "run.log", encoding="utf-8"), logging.StreamHandler()],
    )


def request(url: str, config: dict, headers: dict[str, str] | None = None):
    merged = {"User-Agent": config["download"]["user_agent"]}
    merged.update(headers or {})
    return urllib.request.urlopen(
        urllib.request.Request(url, headers=merged),
        timeout=config["download"]["timeout_seconds"],
    )


def remote_size(url: str, config: dict) -> int | None:
    headers = {"User-Agent": config["download"]["user_agent"]}
    try:
        probe = urllib.request.Request(url, headers=headers, method="HEAD")
        with urllib.request.urlopen(probe, timeout=config["download"]["timeout_seconds"]) as response:
            value = response.headers.get("Content-Length")
            return int(value) if value and value.isdigit() else None
    except (OSError, urllib.error.URLError, ValueError) as exc:
        logging.warning("Could not determine remote size for %s: %s", url, exc)
        return None


def list_bulk_files(config: dict, year: int) -> str:
    base = config["events"]["ncei_bulk_base_url"]
    with request(base, config) as response:
        page = response.read().decode("utf-8", "replace")
    matches = re.findall(rf'href="([^"]*StormEvents_details-ftp_v1\.0_d{year}_c\d{{8}}\.csv\.gz)"', page)
    if not matches:
        raise RuntimeError(f"No NCEI Storm Events details file found for {year}")
    return urllib.parse.urljoin(base, sorted(matches)[-1])


def download_file(url: str, destination: Path, config: dict) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and destination.stat().st_size > 0:
        return
    temporary = destination.with_suffix(destination.suffix + ".part")
    for attempt in range(1, config["download"]["retries"] + 1):
        try:
            with request(url, config) as response, temporary.open("wb") as output:
                shutil.copyfileobj(response, output, config["download"]["chunk_megabytes"] * 1024 * 1024)
            temporary.replace(destination)
            return
        except (OSError, urllib.error.URLError) as exc:
            logging.warning("Attempt %s failed for %s: %s", attempt, url, exc)
            if attempt == config["download"]["retries"]:
                raise
            time.sleep(2 ** (attempt - 1))


def parse_event_time(row: dict[str, str]) -> datetime | None:
    raw = (row.get("BEGIN_DATE_TIME") or "").strip()
    zone_label = (row.get("CZ_TIMEZONE") or "").strip()
    offset_match = re.search(r"([+-]\d{1,2})$", zone_label)
    offset_hours = int(offset_match.group(1)) if offset_match else 0
    for pattern in ("%d-%b-%y %H:%M:%S", "%d-%b-%y %H:%M"):
        try:
            local_time = datetime.strptime(raw, pattern).replace(tzinfo=timezone(timedelta(hours=offset_hours)))
            return local_time.astimezone(timezone.utc)
        except ValueError:
            pass
    return None


def number(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def event_qualifies(row: dict[str, str], config: dict) -> bool:
    study = config["study"]
    event_config = config["events"]
    kind = (row.get("EVENT_TYPE") or "").strip()
    if kind not in event_config["types"]:
        return False
    lat = number(row.get("BEGIN_LAT"))
    lon = number(row.get("BEGIN_LON"))
    if lat is None or lon is None:
        return False
    if not (study["min_latitude"] <= lat <= study["max_latitude"]):
        return False
    if not (study["min_longitude"] <= lon <= study["max_longitude"]):
        return False
    when = parse_event_time(row)
    if when is None:
        return False
    if not (date.fromisoformat(study["start_date"]) <= when.date() <= date.fromisoformat(study["end_date"])):
        return False
    magnitude = number(row.get("MAGNITUDE"))
    if kind == "Hail" and (magnitude is None or magnitude < event_config["minimum_hail_inches"]):
        return False
    if kind == "Thunderstorm Wind" and (magnitude is None or magnitude < event_config["minimum_wind_knots"]):
        return False
    return True


EVENT_FIELDS = [
    "event_id", "episode_id", "event_type", "begin_utc", "event_timezone", "end_time_local", "state", "cz_name",
    "begin_latitude", "begin_longitude", "end_latitude", "end_longitude", "magnitude", "magnitude_type",
    "injuries_direct", "deaths_direct", "damage_property", "damage_crops", "source", "year", "month",
]


def build_events(config: dict) -> Path:
    cache = Path(config["paths"]["cache_directory"])
    output = Path(config["paths"]["output_directory"]) / "weather_events.csv"
    start_year = date.fromisoformat(config["study"]["start_date"]).year
    end_year = date.fromisoformat(config["study"]["end_date"]).year
    rows: list[dict[str, str]] = []
    for year in range(start_year, end_year + 1):
        url = list_bulk_files(config, year)
        archive = cache / Path(urllib.parse.urlparse(url).path).name
        logging.info("Obtaining Storm Events details for %s", year)
        download_file(url, archive, config)
        with gzip.open(archive, "rt", encoding="utf-8-sig", newline="") as handle:
            for raw in csv.DictReader(handle):
                if not event_qualifies(raw, config):
                    continue
                when = parse_event_time(raw)
                assert when is not None
                rows.append({
                    "event_id": raw.get("EVENT_ID", ""), "episode_id": raw.get("EPISODE_ID", ""),
                    "event_type": raw.get("EVENT_TYPE", ""), "begin_utc": when.isoformat(),
                    "event_timezone": raw.get("CZ_TIMEZONE", ""),
                    "end_time_local": raw.get("END_DATE_TIME", ""), "state": raw.get("STATE", ""),
                    "cz_name": raw.get("CZ_NAME", ""), "begin_latitude": raw.get("BEGIN_LAT", ""),
                    "begin_longitude": raw.get("BEGIN_LON", ""), "end_latitude": raw.get("END_LAT", ""),
                    "end_longitude": raw.get("END_LON", ""), "magnitude": raw.get("MAGNITUDE", ""),
                    "magnitude_type": raw.get("MAGNITUDE_TYPE", ""), "injuries_direct": raw.get("INJURIES_DIRECT", ""),
                    "deaths_direct": raw.get("DEATHS_DIRECT", ""), "damage_property": raw.get("DAMAGE_PROPERTY", ""),
                    "damage_crops": raw.get("DAMAGE_CROPS", ""), "source": raw.get("SOURCE", ""),
                    "year": str(when.year), "month": f"{when.month:02d}",
                })
    rows.sort(key=lambda item: (item["begin_utc"], item["event_id"]))
    write_csv(output, EVENT_FIELDS, rows)
    logging.info("Wrote %s qualifying events to %s", len(rows), output)
    return output


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, fields: list[str], rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def season_for_month(month: int) -> str:
    if month in (12, 1, 2):
        return "winter"
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    return "fall"


def solar_illumination(when: datetime, latitude: float, longitude: float) -> str:
    """Classify local solar illumination using the NOAA fractional-year approximation."""
    utc = when.astimezone(timezone.utc)
    day = utc.timetuple().tm_yday
    hour = utc.hour + utc.minute / 60 + utc.second / 3600
    gamma = 2 * math.pi / 365 * (day - 1 + (hour - 12) / 24)
    equation = 229.18 * (0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
                             - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma))
    declination = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
                   - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
                   - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))
    solar_minutes = (utc.hour * 60 + utc.minute + utc.second / 60 + equation + 4 * longitude) % 1440
    hour_angle = math.radians(solar_minutes / 4 - 180)
    latitude_radians = math.radians(latitude)
    cosine_zenith = (math.sin(latitude_radians) * math.sin(declination)
                      + math.cos(latitude_radians) * math.cos(declination) * math.cos(hour_angle))
    elevation = 90 - math.degrees(math.acos(max(-1.0, min(1.0, cosine_zenith))))
    return "day" if elevation >= -0.833 else "night"


def select_cases(config: dict) -> Path:
    source = Path(config["paths"]["output_directory"]) / "weather_events.csv"
    if not source.exists():
        raise RuntimeError("Run the events command first")
    candidates = read_csv(source)
    total = config["study"]["total_cases"]
    if len(candidates) < total:
        raise RuntimeError(f"Only {len(candidates)} qualifying events are available; {total} are required")
    development = config["study"]["development_cases"]
    if total % 8 or development % 8:
        raise RuntimeError("Total and development case counts must be divisible by eight season-by-illumination strata")
    per_stratum = total // 8
    development_per_stratum = development // 8
    rng = random.Random(config["study"]["random_seed"])
    groups: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for row in candidates:
        when = datetime.fromisoformat(row["begin_utc"])
        row["season"] = season_for_month(when.month)
        row["illumination"] = solar_illumination(when, float(row["begin_latitude"]), float(row["begin_longitude"]))
        groups[(row["season"], row["illumination"])].append(row)
    for group in groups.values():
        rng.shuffle(group)
    expected = [(season, light) for season in ("winter", "spring", "summer", "fall") for light in ("day", "night")]
    for key in expected:
        if len(groups[key]) < per_stratum:
            raise RuntimeError(f"Stratum {key[0]}-{key[1]} has {len(groups[key])} cases; {per_stratum} are required")
    pilot = [row for key in expected for row in groups[key][:development_per_stratum]]
    evaluation = [row for key in expected for row in groups[key][development_per_stratum:per_stratum]]
    rng.shuffle(pilot)
    rng.shuffle(evaluation)
    selected = pilot + evaluation
    selected_fields = ["case_id", "sample_role", "season", "illumination", "class_search_start_utc", "class_search_end_utc"] + EVENT_FIELDS
    window = config["study"]["event_time_window_hours"]
    for index, row in enumerate(selected, start=1):
        when = datetime.fromisoformat(row["begin_utc"])
        row["case_id"] = f"N21-{index:03d}"
        row["sample_role"] = "development" if index <= development else "evaluation"
        row["class_search_start_utc"] = (when - timedelta(hours=window)).isoformat()
        row["class_search_end_utc"] = (when + timedelta(hours=window)).isoformat()
    destination = Path(config["paths"]["output_directory"]) / "selected_cases.csv"
    write_csv(destination, selected_fields, selected)
    plan_fields = ["case_id", "sample_role", "season", "illumination", "event_type", "event_id",
                   "class_search_start_utc", "class_search_end_utc", "begin_latitude", "begin_longitude",
                   "min_latitude", "max_latitude", "min_longitude", "max_longitude", "satellite", "product"]
    for row in selected:
        row.update(min_latitude=config["study"]["min_latitude"], max_latitude=config["study"]["max_latitude"],
                   min_longitude=config["study"]["min_longitude"], max_longitude=config["study"]["max_longitude"],
                   satellite=config["study"]["satellite"], product=config["study"]["product"])
    write_csv(destination.parent / "class_plan_development.csv", plan_fields,
              (row for row in selected if row["sample_role"] == "development"))
    write_csv(destination.parent / "class_plan_evaluation_LOCKED.csv", plan_fields,
              (row for row in selected if row["sample_role"] == "evaluation"))
    logging.info("Selected %s cases (%s development, %s evaluation)", len(selected), development, total - development)
    logging.info("Enforced %s total and %s development cases in each season-by-illumination stratum",
                 per_stratum, development_per_stratum)
    return destination


def crawl_order(root: str, config: dict) -> list[str]:
    root = root if root.endswith("/") else root + "/"
    allowed = urllib.parse.urlparse(root)
    if allowed.scheme != "https" or allowed.hostname != "order.class.noaa.gov" or not allowed.path.startswith("/public/"):
        raise ValueError("Use an HTTPS completed-order URL under https://order.class.noaa.gov/public/")
    queue = [root]
    visited: set[str] = set()
    files: set[str] = set()
    while queue:
        url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        with request(url, config) as response:
            content_type = response.headers.get_content_type()
            body = response.read()
        if content_type not in ("text/html", "text/plain"):
            if RDR_PATTERN.match(Path(urllib.parse.urlparse(url).path).name):
                files.add(url)
            continue
        parser = LinkParser()
        parser.feed(body.decode("utf-8", "replace"))
        for href in parser.links:
            absolute = urllib.parse.urljoin(url, href)
            parsed = urllib.parse.urlparse(absolute)
            if parsed.scheme not in ("http", "https") or parsed.netloc != allowed.netloc:
                continue
            name = Path(parsed.path.rstrip("/")).name
            if RDR_PATTERN.match(name):
                files.add(absolute)
            elif (parsed.path.startswith(allowed.path) and parsed.path.endswith("/")
                  and absolute not in visited and href not in ("../", "/")):
                queue.append(absolute)
    return sorted(files)


INVENTORY_FIELDS = [
    "case_ids", "sample_roles", "filename", "url", "satellite", "product", "observation_date", "start_utc",
    "end_utc", "orbit", "created_token", "expected_bytes", "status", "bytes", "sha256", "local_path",
    "last_attempt_utc", "error",
]


def parse_rdr_url(url: str, config: dict) -> dict[str, str] | None:
    parsed_url = urllib.parse.urlparse(url)
    if parsed_url.scheme != "https" or parsed_url.hostname != "order.class.noaa.gov":
        return None
    name = urllib.parse.unquote(Path(parsed_url.path).name)
    match = RDR_PATTERN.match(name)
    if not match:
        return None
    values = match.groupdict()
    observed = datetime.strptime(values["date"] + values["start"], "%Y%m%d%H%M%S%f").replace(tzinfo=timezone.utc)
    study = config["study"]
    if not (date.fromisoformat(study["start_date"]) <= observed.date() <= date.fromisoformat(study["end_date"])):
        return None
    end = datetime.strptime(values["date"] + values["end"], "%Y%m%d%H%M%S%f").replace(tzinfo=timezone.utc)
    if end < observed:
        end += timedelta(days=1)
    local = Path(config["paths"]["download_directory"]) / values["date"][:4] / values["date"][4:6] / name
    return {
        "case_ids": "", "sample_roles": "", "filename": name, "url": url,
        "satellite": values["satellite"].lower(), "product": "RVIRS",
        "observation_date": values["date"], "start_utc": observed.isoformat(), "end_utc": end.isoformat(),
        "orbit": values["orbit"], "created_token": values["created"], "expected_bytes": "",
        "status": "pending", "bytes": "", "sha256": "", "local_path": str(local),
        "last_attempt_utc": "", "error": "",
    }


def selected_granules(config: dict) -> dict[str, dict[str, str]]:
    output = Path(config["paths"]["output_directory"])
    roles: dict[str, str] = {}
    selected_cases = output / "selected_cases.csv"
    if selected_cases.exists():
        roles = {row.get("case_id", ""): row.get("sample_role", "") for row in read_csv(selected_cases)}
    links: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for path in sorted(output.glob("class_selections*.csv")):
        for row in read_csv(path):
            filename = row.get("filename", "").strip()
            case_id = row.get("case_id", "").strip()
            if not filename or not case_id:
                continue
            role = row.get("sample_role", "").strip() or roles.get(case_id, "")
            links[filename].add((case_id, role))
    mapping: dict[str, dict[str, str]] = {}
    for filename, values in links.items():
        ordered = sorted(values)
        mapping[filename] = {
            "case_ids": ";".join(case_id for case_id, _ in ordered),
            "sample_roles": ";".join(role for _, role in ordered),
        }
    return mapping


def build_inventory(config: dict, order_url: str | None, url_list: Path | None) -> Path:
    if order_url:
        urls = crawl_order(order_url, config)
    elif url_list:
        urls = [line.strip() for line in url_list.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    else:
        raise RuntimeError("Provide --order-url or --url-list")
    destination = Path(config["paths"]["output_directory"]) / "class_inventory.csv"
    existing_rows = read_csv(destination) if destination.exists() else []
    existing = {row.get("filename", ""): row for row in existing_rows if row.get("filename")}
    linkage = selected_granules(config)
    discovered: list[dict[str, str]] = []
    for url in urls:
        parsed = parse_rdr_url(url, config)
        if parsed:
            prior = existing.get(parsed["filename"], {})
            row = {**parsed, **prior}
            row["url"] = url
            row["local_path"] = parsed["local_path"]
            link = linkage.get(parsed["filename"])
            if link:
                row.update(link)
            size = remote_size(url, config)
            if size is not None:
                row["expected_bytes"] = str(size)
            discovered.append(row)
    if not discovered:
        raise RuntimeError(
            "The CLASS order contained zero matching NOAA-21 VIIRS Science RDR files. "
            "Confirm that the completed HTTPS order URL is correct and has not expired."
        )
    merged = {row.get("filename", ""): row for row in existing_rows if row.get("filename")}
    for row in discovered:
        merged[row["filename"]] = row
    rows = list(merged.values())
    rows.sort(key=lambda row: (row["start_utc"], row["filename"]))
    write_csv(destination, INVENTORY_FIELDS, rows)
    expected = sum(int(row["expected_bytes"]) for row in discovered if row.get("expected_bytes", "").isdigit())
    logging.info("Discovered %s files in this order; inventory now contains %s files", len(discovered), len(rows))
    if expected:
        logging.info("Expected size for this order: %s bytes (%.2f GiB)", expected, expected / (1024 ** 3))
    unlinked = [row["filename"] for row in discovered if not row.get("case_ids")]
    if unlinked:
        logging.warning("%s inventoried files are not linked to selected case IDs", len(unlinked))
    return destination


def sha256(path: Path, chunk_size: int) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(chunk_size):
            digest.update(block)
    return digest.hexdigest()


def has_hdf5_signature(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < len(HDF5_SIGNATURE):
        return False
    with path.open("rb") as handle:
        for offset in (0, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536):
            if offset + len(HDF5_SIGNATURE) > path.stat().st_size:
                break
            handle.seek(offset)
            if handle.read(len(HDF5_SIGNATURE)) == HDF5_SIGNATURE:
                return True
    return False


def validate_download(path: Path, expected_bytes: int | None) -> None:
    if not path.exists() or path.stat().st_size == 0:
        raise ValueError("Downloaded file is empty")
    if expected_bytes is not None and path.stat().st_size != expected_bytes:
        raise ValueError(f"Size mismatch: received {path.stat().st_size}, expected {expected_bytes}")
    if not has_hdf5_signature(path):
        raise ValueError("Downloaded content is not a valid HDF5 file")


def download_inventory(config: dict) -> Path:
    inventory = Path(config["paths"]["output_directory"]) / "class_inventory.csv"
    if not inventory.exists():
        raise RuntimeError("Run class-inventory first")
    rows = read_csv(inventory)
    if not rows:
        raise RuntimeError("The CLASS inventory is empty. Run class-inventory with a valid completed order first")
    chunk = config["download"]["chunk_megabytes"] * 1024 * 1024
    downloaded_bytes = 0
    for row in rows:
        destination = Path(row["local_path"])
        expected = int(row["expected_bytes"]) if row.get("expected_bytes", "").isdigit() else None
        if destination.exists():
            try:
                validate_download(destination, expected)
                actual_digest = sha256(destination, chunk)
                if row.get("sha256") and actual_digest != row["sha256"]:
                    raise ValueError("Stored SHA-256 checksum does not match the local file")
                row.update(status="complete", bytes=str(destination.stat().st_size), sha256=actual_digest, error="")
                continue
            except ValueError as exc:
                logging.warning("Re-downloading invalid local file %s: %s", row["filename"], exc)
                row.update(status="pending", error=str(exc))
        partial = destination.with_suffix(destination.suffix + ".part")
        destination.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(1, config["download"]["retries"] + 1):
            try:
                if partial.exists() and expected is not None and partial.stat().st_size == expected:
                    validate_download(partial, expected)
                    partial.replace(destination)
                    digest = sha256(destination, chunk)
                    row.update(status="complete", bytes=str(expected), sha256=digest, error="")
                    break
                offset = partial.stat().st_size if partial.exists() else 0
                headers = {"Range": f"bytes={offset}-"} if offset else {}
                with request(row["url"], config, headers) as response:
                    content_type = (response.headers.get("Content-Type") or "").lower()
                    if any(kind in content_type for kind in ("text/html", "text/plain", "application/json")):
                        raise ValueError(f"CLASS returned unexpected content type {content_type}")
                    append = offset > 0 and response.status == 206
                    mode = "ab" if append else "wb"
                    content_length = response.headers.get("Content-Length")
                    required = int(content_length) if content_length and content_length.isdigit() else 0
                    free = shutil.disk_usage(destination.parent).free
                    if required and free < required + 64 * 1024 * 1024:
                        raise OSError(f"Insufficient disk space: {free} bytes free, {required} bytes required")
                    content_range = response.headers.get("Content-Range") or ""
                    total_match = re.search(r"/(\d+)$", content_range)
                    if total_match:
                        expected = int(total_match.group(1))
                        row["expected_bytes"] = str(expected)
                    elif not append and required:
                        expected = required
                        row["expected_bytes"] = str(expected)
                    with partial.open(mode) as output:
                        shutil.copyfileobj(response, output, chunk)
                validate_download(partial, expected)
                partial.replace(destination)
                size = destination.stat().st_size
                downloaded_bytes += size
                row.update(status="complete", bytes=str(size), sha256=sha256(destination, chunk), error="")
                logging.info("Downloaded %s", row["filename"])
                break
            except (OSError, urllib.error.URLError, ValueError) as exc:
                row.update(status="failed", error=str(exc))
                logging.warning("Attempt %s failed for %s: %s", attempt, row["filename"], exc)
                if "not a valid HDF5" in str(exc) or "unexpected content type" in str(exc):
                    partial.unlink(missing_ok=True)
                if attempt < config["download"]["retries"]:
                    time.sleep(2 ** (attempt - 1))
            finally:
                row["last_attempt_utc"] = datetime.now(timezone.utc).isoformat()
                write_csv(inventory, INVENTORY_FIELDS, rows)
    write_csv(inventory, INVENTORY_FIELDS, rows)
    failed = [row for row in rows if row.get("status") != "complete"]
    completed = len(rows) - len(failed)
    logging.info("Download summary: %s complete, %s failed or pending, %.2f GiB downloaded this run",
                 completed, len(failed), downloaded_bytes / (1024 ** 3))
    if failed:
        raise RuntimeError(f"{len(failed)} inventory files are not complete; run the downloader again to resume")
    return inventory


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="NOAA-21 VIIRS RDR research downloader")
    result.add_argument("--config", type=Path, default=Path("config.toml"))
    commands = result.add_subparsers(dest="command", required=True)
    commands.add_parser("events", help="Build the significant-weather event catalog")
    commands.add_parser("select", help="Select reproducible development and evaluation cases")
    class_search = commands.add_parser("class-search-plan", help="Search CLASS and identify granules containing each event")
    class_search.add_argument("--plan", type=Path, default=Path("output/class_plan_development.csv"))
    class_search.add_argument("--output", type=Path, default=Path("output/class_candidates_development.csv"))
    class_search.add_argument("--limit", type=int)
    class_search.add_argument("--delay-seconds", type=float, default=1.0)
    class_cart = commands.add_parser("class-cart", help="Load selected granules into a reviewable CLASS cart in Edge")
    class_cart.add_argument("--selections", type=Path, default=Path("output/class_selections_development.csv"))
    class_cart.add_argument("--profile", type=Path, default=Path("output/class_browser_profile"))
    class_cart.add_argument("--limit", type=int)
    inventory = commands.add_parser("class-inventory", help="Inventory a completed CLASS order")
    source = inventory.add_mutually_exclusive_group(required=True)
    source.add_argument("--order-url")
    source.add_argument("--url-list", type=Path)
    commands.add_parser("download", help="Download and checksum inventoried RDR files")
    commands.add_parser("validate", help="Validate configuration and print study settings")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        config = load_config(args.config)
        setup_logging(config)
        if args.command == "events":
            build_events(config)
        elif args.command == "select":
            select_cases(config)
        elif args.command == "class-search-plan":
            from .class_search import automate_plan
            automate_plan(args.plan, args.output, args.limit, args.delay_seconds)
        elif args.command == "class-cart":
            from .class_cart import load_cart
            load_cart(args.selections, args.profile, args.limit)
        elif args.command == "class-inventory":
            build_inventory(config, args.order_url, args.url_list)
        elif args.command == "download":
            download_inventory(config)
        elif args.command == "validate":
            study = config["study"]
            print(f"NOAA-21 VIIRS RDR | {study['start_date']} to {study['end_date']} | "
                  f"lat {study['min_latitude']}..{study['max_latitude']} | "
                  f"lon {study['min_longitude']}..{study['max_longitude']} | "
                  f"cases {study['total_cases']}")
        return 0
    except Exception as exc:
        logging.exception("Command failed: %s", exc)
        return 1

