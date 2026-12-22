# Benchmarks

This document tracks `archetype check` performance across synthetic Python codebases of increasing size.
Run benchmarks manually with:

```bash
python benchmarks/run_benchmarks.py
```

## Results

| name | files | nodes | edges | parse ms | graph ms | graph / parse | rules ms | total ms |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scale-1 | 54 | 54 | 144 | 9.09 | 13.88 | 1.53 | 2.27 | 25.24 |
| scale-2 | 154 | 154 | 735 | 28.50 | 37.15 | 1.30 | 19.80 | 85.45 |
| scale-4 | 504 | 504 | 3964 | 108.90 | 130.75 | 1.20 | 28.41 | 268.05 |
| scale-10 | 1004 | 1004 | 9945 | 375.35 | 266.18 | 0.71 | 117.74 | 759.27 |
| scale-100 | 10004 | 10004 | 99945 | 3062.06 | 3817.64 | 1.25 | 1615.85 | 8495.55 |

## Timing Columns

- `parse ms`: Time to parse all Python files with `ast.parse`.
- `graph ms`: Time to build the import graph with `build_import_graph`.
- `graph / parse`: How many times longer the graph takes than parsing alone. The target is at most 1.5 at scale-10.
- `rules ms`: Time to execute `no_cycles`, `layers`, and `must_not_import` rules.
- `total ms`: Sum of parse, graph, and rules timing.

## Notes

- `parse ms` and `graph ms` are the fastest of three runs (a single run for scale-100), after every file has been read once.
- These numbers measure a **cold** run: `graph ms` calls `build_import_graph` directly, bypassing the import graph cache (see `archetype check --no-cache`). A real `archetype check` run on an unchanged project reuses the cached graph and is substantially faster than the `graph ms` figure above suggests; these results represent the worst case (first run, or after any file changes).
- Numbers vary run-to-run (background load, disk I/O for the synthetic project's temp files) by roughly 10-15% at this scale; treat this as an order-of-magnitude reference, not a precise regression baseline. Exact regression tracking is handled separately by `pytest -m benchmark` (`benchmarks/test_performance_regression.py`).

## Runtime Metadata

- Python: `3.11.9 (tags/v3.11.9:de54cf5, Apr  2 2024, 10:12:12) [MSC v.1938 64 bit (AMD64)]`
- Platform: `Windows-10-10.0.26300-SP0`
