# NOAA-21 VIIRS OPEM v0.3.1

The Onboard Processing Evaluation Model compares conventional delivery ordering with simulated AI-guided prioritization for constructed NOAA-21 VIIRS workloads. This snapshot includes the v0.3.1 implementation and the archived outputs for the dissertation's primary analysis.

## Reproduce the reported primary analysis

From the repository root, run with Python 3.11 or later:

```text
python reproduce_primary.py
```

This check uses the standard library and archived paired results. It compares the entire recalculated summary with the archived result. Expected values are 64 designated priority cases, a mean paired difference of −17.159 seconds (simulated AI-guided minus conventional), and a 95% queue-bootstrap interval of [−22.886, −11.597] seconds using 10,000 repetitions and seed 21021. The archived field `independent_clusters` counts resampled queues. Shared source granules connected those queues, so the interval is conditional on the resampling design and constructed workload.

## Reproduce the simulation

See [the original distribution documentation](DISTRIBUTION_README.md) and [Windows quick start](WINDOWS_QUICK_START.txt). The [granule list](reproduction/evaluation_granules.csv) records the 103 NOAA CLASS filenames, byte counts, and SHA-256 digests. Locate the corresponding NOAA-21 VIIRS Science RDR records in [NOAA CLASS](https://www.class.noaa.gov/) and verify the exact granules before use. The HDF5 files are external to this archive.

The [study provenance record](reproduction/study_provenance.json) records the expected digests for the frozen study configuration and locked evaluation case manifest. The frozen configuration matches the original digest. The public copy of the locked evaluation manifest omits local paths and CLASS order URLs, which are unnecessary for the simulation. Its digest differs from the original. The simulator reads source attributes from the manifest and can regenerate timing results without the HDF5 files. The root `study_config.toml` is the distribution example. Use the frozen configuration below.

```text
python -m pip install simpy==4.1.2
python -m opem simulate --manifest reproduction/evaluation_case_manifest.public.csv --config reproduction/frozen_study_config.toml --sample-role evaluation --output output/reproduced_paired_results.csv
python -m opem analyze --results output/reproduced_paired_results.csv --repetitions 10000 --seed 21021 --output output/reproduced_analysis.json
```

## Citation

Cornell Hall III. *NOAA-21 VIIRS Onboard Processing Evaluation Model (OPEM), v0.3.1: Dissertation analysis reproduction package.* Cite the GitHub release permalink once published.
