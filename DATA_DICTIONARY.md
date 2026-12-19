# Core Data Dictionary

## CLASS inventory

| Field | Meaning |
| --- | --- |
| `case_ids` | One or more selected study case identifiers linked to the granule, separated by semicolons |
| `sample_roles` | Roles corresponding to `case_ids`, normally `development` or `evaluation` |
| `filename` | Native NOAA-21 VIIRS RDR filename |
| `url` | Completed NOAA CLASS order download URL |
| `expected_bytes` | Remote byte count when supplied by CLASS |
| `status` | `pending`, `failed`, or `complete` |
| `bytes` | Verified local byte count |
| `sha256` | SHA-256 integrity digest of the verified local file |
| `local_path` | Local HDF5 path |
| `error` | Most recent acquisition or validation error |

## Case manifest

| Field | Meaning |
| --- | --- |
| `case_id` | Stable study identifier, unique within the frozen manifest |
| `source_id` | Native NOAA-21 VIIRS source filename or identifier |
| `acquisition_utc` | Observed acquisition timestamp in UTC |
| `size_bytes` | Observed file size or explicitly documented proxy |
| `queue_id` | Source orbital identifier in the immutable manifest; controlled workload identifier in simulation outputs |
| `sample_role` | `development` or `evaluation` |
| `time_sensitive` | Controlled priority designation assigned before AI scoring in the workload artifact |
| `complete_source` | Whether the required complete source record is available |
| `source_path` | Local archival source path |
| `source_sha256` | SHA-256 integrity digest of the source file |
| `provenance` | NOAA CLASS order URL or other public source record |

## Paired results

`paired_difference_seconds` is AI-guided latency minus conventional latency. Negative values favor AI-guided ordering. A complete-RDR flag, queue position, fallback flag, and erroneous-demotion flag accompany each case. A missing latency caused by an incomplete record remains in the results as `nan`, and is not silently omitted from safeguard accounting.

The controlled workload artifact records the modeled queue, baseline position, priority assignment, common release time, original NOAA observation time, and original orbital identifier. These constructed values are scenario inputs and are not represented as observed NOAA operational behavior.
