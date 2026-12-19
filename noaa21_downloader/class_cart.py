from __future__ import annotations

import csv
import logging
from pathlib import Path


SEARCH_URL = "https://www.class.noaa.gov/search/VIIRS_RDR/name"
CART_URL = "https://www.class.noaa.gov/shopping_cart"


def load_cart(selections: Path, profile: Path, limit: int | None = None) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is not installed. Run setup_windows.bat again.") from exc
    with selections.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if limit is not None:
        rows = rows[:limit]
    if not rows:
        raise RuntimeError("The selections file contains no granules")
    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        try:
            context = playwright.chromium.launch_persistent_context(
                str(profile), channel="msedge", headless=False, viewport={"width": 1400, "height": 900}
            )
        except Exception as exc:
            raise RuntimeError("Microsoft Edge could not be started. Confirm that Edge is installed.") from exc
        page = context.pages[0] if context.pages else context.new_page()
        for index, row in enumerate(rows, start=1):
            filename = row["filename"]
            logging.info("Adding %s to CLASS cart (%s of %s)", row["case_id"], index, len(rows))
            page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=120_000)
            page.locator("#datasetNameSearch").fill(filename)
            page.locator("#searchButton").click()
            page.wait_for_url("**/results/VIIRS_RDR/**", timeout=120_000)
            page.wait_for_load_state("domcontentloaded")
            result_rows = page.locator("#rform table.class_table tr").filter(has_text=row["inventory_id"])
            if result_rows.count() != 1:
                raise RuntimeError(f"Expected one CLASS result for {row['case_id']} inventory {row['inventory_id']}; found {result_rows.count()}")
            checkbox = result_rows.locator("input.item-checkbox")
            if not checkbox.is_checked():
                checkbox.check()
                with page.expect_navigation(wait_until="domcontentloaded", timeout=120_000):
                    page.locator("button[name='update_action']").click()
            else:
                logging.info("%s is already present in the CLASS cart", row["case_id"])
        page.goto(CART_URL, wait_until="domcontentloaded", timeout=120_000)
        logging.info("CLASS cart loaded with the selected development granules")
        print("\nReview the CLASS cart in Microsoft Edge. Do not close this PowerShell window yet.")
        print("Complete the order in Edge, or return here and press Enter to close the automated browser.")
        input()
        context.close()
