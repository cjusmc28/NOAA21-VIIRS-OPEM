import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from noaa21_downloader.cli import (INVENTORY_FIELDS, build_inventory, crawl_order, download_inventory,
                                   has_hdf5_signature, load_config, parse_event_time, parse_rdr_url,
                                   read_csv, season_for_month, solar_illumination, write_csv)


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1]
        self.config = load_config(self.root / "config.toml")

    def test_noaa21_rvirs_filename_is_accepted(self):
        url = ("https://order.class.noaa.gov/public/test/"
               "RNSCA-RVIRS_j02_d20240501_t1234567_e1240267_b01234_"
               "c20240501130000000000_noaa_ops.h5")
        row = parse_rdr_url(url, self.config)
        self.assertIsNotNone(row)
        self.assertEqual(row["satellite"], "j02")
        self.assertEqual(row["product"], "RVIRS")
        self.assertEqual(row["orbit"], "01234")

    def test_noaa20_is_rejected(self):
        url = ("https://order.class.noaa.gov/public/test/"
               "RNSCA-RVIRS_j01_d20240501_t1234567_e1240267_b01234_"
               "c20240501130000000000_noaa_ops.h5")
        self.assertIsNone(parse_rdr_url(url, self.config))

    def test_non_class_host_is_rejected(self):
        url = ("https://example.com/RNSCA-RVIRS_j02_d20240501_t1234567_e1240267_b01234_"
               "c20240501130000000000_noaa_ops.h5")
        self.assertIsNone(parse_rdr_url(url, self.config))

    def test_date_outside_study_is_rejected(self):
        url = ("https://order.class.noaa.gov/public/test/"
               "RNSCA-RVIRS_j02_d20230101_t1234567_e1240267_b01234_"
               "c20230101130000000000_noaa_ops.h5")
        self.assertIsNone(parse_rdr_url(url, self.config))

    def test_class_download_links_outside_public_directory_are_accepted(self):
        filename = ("RNSCA-RVIRS_j02_d20240501_t1234567_e1240267_b01234_"
                    "c20240501130000000000_noaa_ops.h5")
        pages = {
            "https://order.class.noaa.gov/public/test/": '<a href="001/">001/</a>',
            "https://order.class.noaa.gov/public/test/001/":
                f'<a href="/downloads/public/test/001/{filename}">{filename}</a>',
        }

        class Headers:
            @staticmethod
            def get_content_type():
                return "text/html"

        class Response:
            headers = Headers()

            def __init__(self, body):
                self.body = body.encode()

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self):
                return self.body

        with patch("noaa21_downloader.cli.request", side_effect=lambda url, config: Response(pages[url])):
            urls = crawl_order("https://order.class.noaa.gov/public/test/", self.config)
        self.assertEqual(urls, [f"https://order.class.noaa.gov/downloads/public/test/001/{filename}"])

    def test_hdf5_signature_is_required(self):
        with tempfile.TemporaryDirectory() as directory:
            valid = Path(directory) / "valid.h5"
            invalid = Path(directory) / "invalid.h5"
            valid.write_bytes(b"\x89HDF\r\n\x1a\n" + b"x" * 32)
            invalid.write_text("HTML error page", encoding="utf-8")
            self.assertTrue(has_hdf5_signature(valid))
            self.assertFalse(has_hdf5_signature(invalid))

    def test_inventory_links_filename_to_case_and_merges_existing_rows(self):
        filename = ("RNSCA-RVIRS_j02_d20240501_t1234567_e1240267_b01234_"
                    "c20240501130000000000_noaa_ops.h5")
        url = f"https://order.class.noaa.gov/downloads/public/test/001/{filename}"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = {**self.config, "paths": {
                "cache_directory": root / "cache", "output_directory": root / "output",
                "download_directory": root / "data"}}
            (root / "output").mkdir()
            fields = ["case_id", "sample_role", "filename"]
            with (root / "output" / "class_selections_development.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields); writer.writeheader()
                writer.writerow({"case_id": "N21-001", "sample_role": "development", "filename": filename})
                writer.writerow({"case_id": "N21-002", "sample_role": "development", "filename": filename})
            with patch("noaa21_downloader.cli.crawl_order", return_value=[url]), \
                 patch("noaa21_downloader.cli.remote_size", return_value=123):
                inventory = build_inventory(config, "https://order.class.noaa.gov/public/test/", None)
            with inventory.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["case_ids"], "N21-001;N21-002")
            self.assertEqual(rows[0]["expected_bytes"], "123")

    def test_download_rejects_html_and_returns_failure(self):
        filename = ("RNSCA-RVIRS_j02_d20240501_t1234567_e1240267_b01234_"
                    "c20240501130000000000_noaa_ops.h5")

        class Response(io.BytesIO):
            status = 200
            headers = {"Content-Type": "text/html", "Content-Length": "18"}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()
                return False

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output"; output.mkdir()
            data = root / "data"; data.mkdir()
            config = {**self.config,
                      "paths": {"cache_directory": root / "cache", "output_directory": output,
                                "download_directory": data},
                      "download": {**self.config["download"], "retries": 1}}
            row = {field: "" for field in INVENTORY_FIELDS}
            row.update(filename=filename,
                       url=f"https://order.class.noaa.gov/downloads/public/test/001/{filename}",
                       local_path=str(data / filename), status="pending")
            inventory = output / "class_inventory.csv"
            write_csv(inventory, INVENTORY_FIELDS, [row])
            with patch("noaa21_downloader.cli.request", return_value=Response(b"<html>Error</html>")):
                with self.assertRaises(RuntimeError):
                    download_inventory(config)
            saved = read_csv(inventory)
            self.assertEqual(saved[0]["status"], "failed")
            self.assertFalse((data / filename).exists())

    def test_download_accepts_verified_hdf5_and_records_checksum(self):
        filename = ("RNSCA-RVIRS_j02_d20240501_t1234567_e1240267_b01234_"
                    "c20240501130000000000_noaa_ops.h5")
        content = b"\x89HDF\r\n\x1a\n" + b"verified-data"

        class Response(io.BytesIO):
            status = 200

            def __init__(self, body):
                super().__init__(body)
                self.headers = {"Content-Type": "application/x-hdf5", "Content-Length": str(len(body))}

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()
                return False

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "output"; output.mkdir()
            data = root / "data"; data.mkdir()
            config = {**self.config,
                      "paths": {"cache_directory": root / "cache", "output_directory": output,
                                "download_directory": data},
                      "download": {**self.config["download"], "retries": 1}}
            row = {field: "" for field in INVENTORY_FIELDS}
            row.update(filename=filename,
                       url=f"https://order.class.noaa.gov/downloads/public/test/001/{filename}",
                       expected_bytes=str(len(content)), local_path=str(data / filename), status="pending")
            inventory = output / "class_inventory.csv"
            write_csv(inventory, INVENTORY_FIELDS, [row])
            with patch("noaa21_downloader.cli.request", return_value=Response(content)):
                download_inventory(config)
            saved = read_csv(inventory)[0]
            self.assertEqual(saved["status"], "complete")
            self.assertEqual(saved["bytes"], str(len(content)))
            self.assertEqual(len(saved["sha256"]), 64)

    def test_storm_event_local_time_converts_to_utc(self):
        result = parse_event_time({"BEGIN_DATE_TIME": "01-May-24 12:30:00", "CZ_TIMEZONE": "CST-6"})
        self.assertEqual(result.isoformat(), "2024-05-01T18:30:00+00:00")

    def test_season_mapping(self):
        self.assertEqual(season_for_month(2), "winter")
        self.assertEqual(season_for_month(7), "summer")

    def test_solar_illumination(self):
        from datetime import datetime, timezone
        self.assertEqual(solar_illumination(datetime(2025, 6, 21, 17, tzinfo=timezone.utc), 35, -90), "day")
        self.assertEqual(solar_illumination(datetime(2025, 6, 21, 5, tzinfo=timezone.utc), 35, -90), "night")


if __name__ == "__main__":
    unittest.main()
