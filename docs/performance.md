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
| scale-1 | 54 | 144 | 9 ms | 14 ms | 2 ms | 25 ms |
| scale-2 | 154 | 735 | 29 ms | 37 ms | 20 ms | 85 ms |
| scale-4 | 504 | 3,964 | 109 ms | 131 ms | 28 ms | 268 ms |
| scale-10 | 1,004 | 9,945 | 375 ms | 266 ms | 118 ms | 759 ms |
| scale-100 | 10,004 | 99,945 | 3.06 s | 3.82 s | 1.62 s | 8.50 s |

*Parse* is the time to read and parse every file with Python's own `ast.parse`, as a yardstick. Building the graph includes parsing, and takes about as long as parsing alone.

Measured with Python 3.11 on Windows 11. The rules were `no_cycles`, `layers` and `must_not_import`. Times vary between runs, sometimes by half on a busy machine: treat these as orders of magnitude, not exact figures.

## What makes it faster

- **The cache.** These numbers are the worst case: a first run, or a run after files changed. An unchanged project reuses the cached graph from `.archetype_cache/` instead of rebuilding it. See [Caching](concepts.md#caching).

    Loading the graph for the same codebases, built fresh and read from the cache:

    | Codebase | Built fresh | From cache |
    | :--- | ---: | ---: |
    | scale-1 | 32 ms | 17 ms |
    | scale-2 | 85 ms | 41 ms |
    | scale-4 | 427 ms | 287 ms |
    | scale-10 | 620 ms | 316 ms |

    A fresh build here also checks every file for changes and writes the cache, so it takes longer than in the table above. Archetype still checks every file before it trusts the cache, so a cached load is up to about twice as fast, not free.
- **Workers.** Rules run in parallel threads. Raise `workers` in [configuration](configuration.md#workers) when you have many rules or slow custom checks.
- **Excluding code you don't check.** Generated and vendored code still has to be parsed. [Exclude it](excluding-code.md) to leave it out of the graph.

## Run the benchmarks yourself

From a clone of the repository:

```bash
python benchmarks/run_benchmarks.py
```

Regression tracking runs separately, with `pytest -m benchmark`. The raw results and notes are in [`BENCHMARKS.md`](https://github.com/MossabArektout/archetype-py/blob/main/BENCHMARKS.md).
