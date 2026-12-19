# NOAA-21 VIIRS RDR Downloader and OPEM

This research package supports the approved public-archival-data workflow from case selection and NOAA CLASS acquisition through the paired NOAA-21 VIIRS Observation Prioritization Evaluation Model, OPEM. It does not connect to operational NOAA systems, use flight software, or claim measured onboard performance.

## What is included

- `noaa21_downloader`, obtains and filters NOAA Storm Events records, selects the provisional sample, inventories completed CLASS orders, resumes downloads, and records SHA-256 checksums.
- `opem`, builds the immutable source-case manifest, constructs controlled equivalent workload queues, applies conventional and simulated AI-guided ordering to identical cases, calculates release-to-complete-RDR availability latency, and performs cluster-aware bootstrap analysis.
- `tests`, verifies filename acceptance, time conversion, paired queue arithmetic, no-queue behavior, incomplete-case accounting, fallback behavior, deterministic analysis, and manifest integrity.

## Study defaults

- Satellite: NOAA-21 / JPSS-2 (`j02`)
- Product: VIIRS Science RDR (`RVIRS`, filenames beginning `RNSCA-RVIRS_j02_`)
- Study period: 2024-01-01 through 2025-12-31
- Region: 29.0 to 37.0 degrees north, 94.0 to 84.0 degrees west
- Planned cases: 160, with 32 development cases and 128 evaluation cases
- Random seed: 21021

## Why the workflow has two parts

NOAA's Storm Events bulk files can be downloaded and filtered automatically. Archived CLASS data may require an order through the CLASS search interface. After CLASS prepares an order, this program can inventory and download the order directory automatically.

## Windows quick start

Python 3.11 or later is required. Extract the ZIP into a short writable folder, preferably `C:\NOAA21_OPEM`. Avoid a deeply nested OneDrive location because Windows path-length handling can interfere with virtual environments, pip packages, and temporary download filenames. Open Command Prompt in the short folder and run:

```bat
setup_windows.bat
run_noaa21.bat --config config.toml events
run_noaa21.bat --config config.toml select
```

The setup script creates a private Windows virtual environment, installs the package and SimPy dependency, and runs the verification tests. It uses the Windows `py` launcher, so it is not affected by a stale `python.exe` alias in the WindowsApps directory.

PowerShell users can instead run:

```powershell
.\Setup-Windows.ps1
.\Invoke-NOAA21.ps1 --config config.toml events
.\Invoke-NOAA21.ps1 --config config.toml select
```

The `.bat` launchers are recommended if PowerShell script execution is restricted. Neither workflow requires activation commands or Bash.

### End-to-end study sequence

```bat
rem 1. Build the significant-weather catalog and select cases.
run_noaa21.bat --config config.toml events
run_noaa21.bat --config config.toml select

rem 2. After CLASS prepares the order, inventory the completed order directory.
run_noaa21.bat --config config.toml class-search-plan --limit 1
run_noaa21.bat --config config.toml class-search-plan

rem Load the reviewed selections into Microsoft Edge and stop at the CLASS cart.
run_noaa21.bat --config config.toml class-cart

rem 3. When CLASS prepares the order, double-click run_downloader.bat or run it
rem below. It prompts for the HTTPS order URL, inventories the order, downloads,
rem resumes interrupted files, verifies sizes, and calculates checksums.
run_downloader.bat

rem 5. Build the research manifest from completed, locally verified files.
run_opem.bat manifest --downloader-config config.toml

rem 6. Run the development pilot using controlled eight-payload queues.
run_opem.bat simulate --manifest study/development_case_manifest.csv --sample-role development --output study/results/development_paired_results.csv

rem 7. Conduct the prespecified confirmatory analysis.
run_opem.bat analyze --repetitions 10000
```

The simulation requires an explicit sample role. Development and evaluation records are never mixed in one controlled workload. The supplied workload configuration deterministically shuffles cases into eight-payload queues, assigns four priority and four routine payloads per queue, and normalizes every payload in a queue to a common modeled release time. Original NOAA observation time and orbit remain in the workload and results as provenance.

## Recommended CLASS order settings

1. Open the CLASS `JPSS VIIRS RDR (VIIRS_RDR)` search.
2. Select `VIIRS Science RDR (RVIRS)`.
3. Select satellite `NOAA-21`, represented by `j02` in filenames.
4. Search the required dates and geographic bounds.
5. Request native HDF5 files without changing their names.
6. When CLASS sends the completed-order HTTPS link, run `run_downloader.bat` and paste the link when prompted.

For large searches, split orders into manageable date blocks. CLASS order links expire, so run the inventory and download commands promptly.

## Windows launchers

- `run_downloader.bat` is the user-friendly completed-order workflow. Double-click it, paste the CLASS HTTPS order URL, and it inventories, downloads, resumes, verifies, and checksums the order.
- `run_noaa21.bat` is the advanced command launcher for `events`, `select`, `class-search-plan`, `class-cart`, `class-inventory`, `download`, and `validate`.
- `run_opem.bat` runs the OPEM manifest, simulation, and analysis commands.
- PowerShell equivalents are `Run-Downloader.ps1`, `Invoke-NOAA21.ps1`, and `Run-OPEM.ps1`.

## Commands

### `events`

Downloads NCEI Storm Events detail files for the configured years, filters the configured event types and bounding box, converts each event's reported local time to UTC using its Storm Events time-zone field, and writes `output/weather_events.csv`.

### `select`

Selects a deterministic, seasonally distributed set of cases and assigns the first configured number to development and the rest to evaluation. It writes `output/selected_cases.csv`.

The selection is deterministic for a fixed input catalog, configuration, and random seed. Each event receives a `case_id` and retains its NOAA event and episode identifiers.

### `class-inventory`

Reads a completed CLASS HTTPS directory, follows directory links beneath it, and retains only NOAA-21 VIIRS Science RDR HDF5 files from 2024–2025. It writes `output/class_inventory.csv`.

If directory listing is unavailable, save the CLASS file URLs, one per line, and use `--url-list path/to/urls.txt` instead of `--order-url`.

### `class-search-plan`

Submits read-only searches to the public CLASS VIIRS RDR catalog for every case in the development plan, retrieves the four-corner footprint for each returned granule, and identifies granules containing the event coordinate. It writes a complete candidate audit file and a smaller selections file. Searches resume safely after interruption. The command does not log in, alter a CLASS cart, or submit an order.

### `class-cart`

Opens Microsoft Edge with a dedicated persistent CLASS profile, searches every exact selected filename, and loads the matching inventory record into the cart. It stops on the cart page for researcher review and manual order submission. The command does not enter credentials or submit an order.

### `download`

Downloads every pending file in `output/class_inventory.csv`. Partial files use the `.part` suffix and resume when the server supports byte ranges. Completed files receive a SHA-256 checksum. The inventory is updated after every attempt so interrupted work can continue.

The acquisition workflow merges later CLASS orders into the existing inventory by filename, preserves completed records, links selected granules to their case IDs, checks available disk space, rejects HTML or non-HDF5 responses, verifies expected byte counts and HDF5 signatures, recalculates SHA-256 checksums, and returns an error if any file remains incomplete. A successful run prints an auditable completion summary.

## Research outputs

| File | Purpose |
| --- | --- |
| `weather_events.csv` | Filtered NOAA significant-weather event catalog |
| `selected_cases.csv` | Reproducible 160-case development/evaluation selection |
| `class_inventory.csv` | Download status, byte size, checksum, URL, and parsed RDR metadata |
| `run.log` | Timestamped processing and error log |
| `study/case_manifest.csv` | Versionable manifest linking cases to verified RDR files and provenance |
| `study/results/paired_results.csv` | Case-level conventional and AI-guided timing records |
| `study/results/paired_results.audit.json` | Input checksums, command, timestamp, and model version |
| `study/results/confirmatory_analysis.json` | Primary estimand, cluster-aware 95% interval, p value, and safeguards |
| `study/results/pilot_sensitivity.json` | Sensitivity summaries across prespecified ranking-error probabilities |
| `study/results/pilot_sensitivity.replications.csv` | Repetition-level sensitivity results and seeds |
| `study/results/power_assessment.json` | Monte Carlo power results for candidate evaluation sample sizes |

## Pilot sensitivity analysis

Run the fixed development workload across 0%, 5%, 10%, and 20% ranking-error conditions. Queue construction remains unchanged while the ranking-error seed varies across repetitions.

```bat
run_opem.bat sensitivity --manifest study/development_case_manifest.csv --config study_config.toml --sample-role development --error-rates 0,0.05,0.10,0.20 --repetitions 1000 --seed 21021 --output study/results/pilot_sensitivity.json
```

The output reports the distribution of mean paired latency effects, probability of mean benefit, erroneous-demotion rate, priority-payload harm rate, and worst priority delay.

## Monte Carlo sample-size assessment

After defining the smallest practically meaningful latency difference, run at least 10,000 simulated studies for the 96, 128, 160, and 192-case designs. The assessment models independent controlled-queue effects using the development pilot mean and standard deviation, then applies cluster-level bootstrap intervals within each simulated study.

```bat
run_opem.bat power --pilot-results study/results/development_paired_results.csv --designs 96,128,160,192 --studies 10000 --bootstrap-repetitions 499 --seed 21021 --practical-threshold-seconds YOUR_THRESHOLD --output study/results/power_assessment.json
```

The normal cluster-effect distribution is a pilot-based simulation assumption and must be reported as a limitation. Replace `YOUR_THRESHOLD` only after the practical threshold is justified and frozen.

## Protocol freeze gates

Before confirmatory evaluation, replace or formally accept every numerical value in `study_config.toml`, define the smallest practically meaningful paired latency difference in seconds, set the acceptable erroneous-demotion limit, confirm the independent clustering rule, complete the 32-case pilot and Monte Carlo sample-size assessment, and archive checksums of the frozen manifest and configuration. Values in the supplied configuration are clearly labeled researcher-defined assumptions and are not presented as NOAA system measurements.

Do not interpret computer runtime, CLASS download time, file creation time, or archive timestamps as flight-to-IDPS latency. OPEM produces modeled predeployment estimates at a common ground interface.

## Important methodological limitation

A Storm Events coordinate and a VIIRS RDR filename alone do not prove that an event is inside the instrument swath. The program creates a defensible event catalog and download record, but final event-to-granule matching should use RDR geolocation/ephemeris metadata or an associated geolocation product. The inventory includes observation start and end times to support that later matching step.

## Configuration

Edit `config.toml` to change dates, bounds, event types, sample sizes, paths, time windows, or download behavior. Longitudes west of Greenwich are negative.

## Data-use notes

Retain the generated manifests with the dissertation research records. Do not place CLASS credentials in this project or in `config.toml`; the downloader uses completed public order links and does not store account credentials.

