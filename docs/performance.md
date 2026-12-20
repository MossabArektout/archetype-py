---
seo_title: 'Performance and Benchmarks | archetype'
description: >-
  How fast archetype checks Python architecture rules: benchmarks, what makes it fast, and how to run the benchmarks yourself.
---

# Performance

archetype parses source files without importing them, builds the import graph once, and caches it. Rules only read the graph, so most of the time goes into building it.

## Benchmarks

Cold runs on synthetic codebases of increasing size, with the cache bypassed:

| Codebase | Files | Imports | Parse | Build graph | Run rules | Total |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| scale-1 | 54 | 144 | 13 ms | 62 ms | 3 ms | 78 ms |
| scale-2 | 154 | 735 | 30 ms | 212 ms | 5 ms | 248 ms |
| scale-4 | 504 | 3,964 | 113 ms | 1,032 ms | 24 ms | 1.17 s |
| scale-10 | 1,004 | 9,945 | 345 ms | 2,505 ms | 58 ms | 2.91 s |

Measured with Python 3.14 on Windows 11. The rules were `no_cycles`, `layers` and `must_not_import`. Expect 10–15% variation between runs: treat these as orders of magnitude, not exact figures.

## What makes it faster

- **The cache.** These numbers are the worst case: a first run, or a run after files changed. An unchanged project reuses the cached graph from `.archetype_cache/` instead of rebuilding it. See [Caching](concepts.md#caching).

    Loading the graph for the same codebases, built fresh and read from the cache:

    | Codebase | Built fresh | From cache |
    | :--- | ---: | ---: |
    | scale-1 | 149 ms | 65 ms |
    | scale-2 | 530 ms | 151 ms |
    | scale-4 | 2.13 s | 569 ms |
    | scale-10 | 4.47 s | 1.04 s |

    Measured with Python 3.11 on Windows 11, so the absolute times differ from the table above; the ratio is the point. Archetype still checks every file for changes before it trusts the cache, so a cached load is about 3 to 4 times faster, not free.
- **Workers.** Rules run in parallel threads. Raise `workers` in [configuration](configuration.md#workers) when you have many rules or slow custom checks.
- **Excluding code you don't check.** Generated and vendored code still has to be parsed. [Exclude it](excluding-code.md) to leave it out of the graph.

## Run the benchmarks yourself

From a clone of the repository:

```bash
python benchmarks/run_benchmarks.py
```

Regression tracking runs separately, with `pytest -m benchmark`. The raw results and notes are in [`BENCHMARKS.md`](https://github.com/MossabArektout/archetype-py/blob/main/BENCHMARKS.md).
