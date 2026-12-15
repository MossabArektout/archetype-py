# Benchmarks

This document tracks `archetype check` performance across synthetic Python codebases of increasing size.
Run benchmarks manually with:

```bash
python benchmarks/run_benchmarks.py
```

## Results

| name | files | nodes | edges | parse ms | graph ms | rules ms | total ms |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| scale-1 | 54 | 54 | 144 | 2.33 | 9.32 | 1.93 | 13.59 |
| scale-2 | 154 | 154 | 735 | 7.22 | 34.07 | 3.81 | 45.10 |
| scale-4 | 504 | 504 | 3964 | 27.23 | 111.22 | 16.33 | 154.78 |
| scale-10 | 1004 | 1004 | 9945 | 56.95 | 250.09 | 39.18 | 346.22 |
| scale-100 | 10004 | 10004 | 99945 | 582.80 | 3406.83 | 845.96 | 4835.60 |

## Timing Columns

- `parse ms`: Time to parse all Python files with `ast.parse`.
- `graph ms`: Time to build the import graph with `build_import_graph`.
- `rules ms`: Time to execute `no_cycles`, `layers`, and `must_not_import` rules.
- `total ms`: Sum of parse, graph, and rules timing.

## Notes

- These numbers measure a **cold** run: `graph ms` calls `build_import_graph` directly, bypassing the import graph cache (see `archetype check --no-cache`). A real `archetype check` run on an unchanged project reuses the cached graph and is substantially faster than the `graph ms` figure above suggests; these results represent the worst case (first run, or after any file changes).
- Numbers vary run-to-run (background load, disk I/O for the synthetic project's temp files) by roughly 10-15% at this scale; treat this as an order-of-magnitude reference, not a precise regression baseline. Exact regression tracking is handled separately by `pytest -m benchmark` (`benchmarks/test_performance_regression.py`).

## Runtime Metadata

- Python: `3.11.6 (main, Nov 29 2023, 04:19:53) [GCC 12.2.0]`
- Platform: `Linux-6.1.190+-x86_64-with-glibc2.36`
