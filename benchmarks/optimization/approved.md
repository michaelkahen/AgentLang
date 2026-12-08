# Preparation reuse, compiler correctness, and streaming

This update implements the local work from the final AgentLang discussion. It does not claim a 100× end-to-end gain. A warm artifact lookup, a new Python process, a workload algorithm, and model generation are separate measurements.

## What changed

- `run` lowers without pretty-printing and compiles the resulting Python once. Statement rewrites retain their physical line spans, so a later Python statement reports its original line. The emitted source remains readable and standalone; it has its own line numbers. This is not a full source map for rewritten expressions.
- Helper resolution uses compiled names to skip irrelevant scope analysis, Python's public symbol table to filter lexical references, and public disassembly on CPython 3.10–3.14 when execution order affects an assigned or imported name. Other interpreters keep conservative fallbacks. This fixes assigned/imported helper over-injection without suppressing a fallback on an earlier or conditionally unbound use. Python escape spellings for legacy `|`, `p`, and `j` are [documented](../../docs/language.md#python-names-and-ambiguous-spellings).
- `compile file.ag [-o out.py]` now has a fast dispatch path and indexes installed helper source without parsing the helper module. For repeated launches, use [existing standalone Python output](../../docs/language.md#compilation); for trusted same-process reuse, use the [opt-in preparation API](../../docs/language.md#reuse-in-one-process). No daemon, implicit cache, or serialized bytecode is used.
- `itercsvrows` and `iterjsonl` are [separate streaming file APIs](../../docs/language.md#streaming-files), not replacements for `csvrows` or `readjson`. CSV uses a header-specialized dictionary builder only for full-width rows with 2–8 columns, at most 1,024 header characters, and a regular file of at least 64 KiB on CPython. The builder interpolates only ASCII-escaped string literals and bounded integer indices. Other rows and files retain the generic path. JSON serialization, hashing, and top-N helpers lazily bind the public standard-library callables; they do not cache results.
- The [KNN](recipes/knn_grid.ag) and [movie credits](recipes/movie_credits.ag) recipes keep the original archived submissions untouched. KNN computes stable top-five ranks once per sample/metric, then reuses their prefixes; tie ordering, zero-distance votes and first-winner grid order stay unchanged. Movie credits caches only immutable derived values in per-run, 1,024-entry caches. Do not use a global result cache on `parsevalue` or `readjson`.
- No speculative syntax, private tokenizer or symbol-table APIs, approximate mean, implicit fusion, `map(itemgetter)` replacement, automatic descending sort rewrite, or speculative `parsevalue` literal shortcut shipped. Those either need better evidence or would change observable behavior. Combining the field and statement scans also remains gated on end-to-end gains and diagnostic parity. The [held-out request factorial](../patterns/generation/README.md#held-out-request-factorial) was dry-run only; no new token, cache-billing, adoption, or generation-latency conclusions follow from it.

## Local measurements

[Raw measurements and p50/p95 per cell](results/approved.json). Apple M1, macOS 14.8.2, x86-64 CPython 3.12.4, 13 randomized measured rounds after two warmups, baseline `89b0808`. p95 uses nearest rank (the largest sample with 13 rounds). These are exploratory single-host measurements, not a tail-latency guarantee. Before/after launch arms use the same installed interpreter and staged packages; the filesystem can be warm. The AOT launch excludes code emission. Both Python and the program still run on every launch.

| `paid_total.ag` mode | Baseline wall p50 / p95 (ms) | Current wall p50 / p95 (ms) | AOT wall p50 / p95 (ms) |
| --- | ---: | ---: | ---: |
| `run`, normal | 57.34 / 61.48 | 54.62 / 67.12 | 41.78 / 48.56 |
| `run`, `-S` | 54.90 / 57.33 | 51.30 / 53.09 | 40.63 / 41.89 |
| `compile … -o …`, normal | 69.93 / 84.65 | 54.96 / 66.83 | — |
| `compile … -o …`, `-S` | 67.61 / 74.03 | 52.92 / 58.03 | — |

The raw launches include process CPU and peak RSS. The `run` median fell modestly, but the normal-startup tail did not improve in this sample. Across 38 fixed source files, summed median in-memory preparation CPU was essentially unchanged (69.06 → 69.31 ms); the isolated backend prototype's gain did not transfer to the full corpus here. On a tiny pipeline, median wall time was 0.38 µs for a warm `cache.prepare` lookup vs. 78.96 µs for uncached preparation. Neither figure includes executing the script: fresh-globals execution added a median 1.47 µs. The raw p95 wall samples for this microbenchmark were noisy. For 80 prepare+execute operations with one key, median CPU was 5.55 ms without the cache vs. 0.20 ms with it; for a larger reduction it was 46.51 vs. 33.78 ms. With 80 unique keys the cache showed no reliable benefit: for the larger case, 46.02 vs. 46.81 ms. Use the cache only when there is reuse.

| Workload fixture | Archived prepared CPU p50 / p95 (ms) | Recipe prepared CPU p50 / p95 (ms) |
| --- | ---: | ---: |
| KNN, profile | 117.54 / 118.11 | 28.79 / 29.51 |
| Movie credits, profile with repeated cells | 127.87 / 135.29 | 23.89 / 35.56 |
| Movie credits, unique-cell profile | 131.05 / 136.32 | 139.89 / 148.67 |

On `base`, `edges`, `audit`, `profile`, and the unique-cell movie control, both implementations matched the independent oracle and produced byte-identical stdout in CLI, standalone, and prepared execution. For the unique-cell control, a distinct suffix of valid whitespace changes each cache key without changing its decoded or invalid meaning. The recipe was also slightly slower on the three small movie fixtures. The raw report includes fresh-process wall, CPU, and RSS as well as prepared execution. These algorithmic results are not language speedups.

| 100,000 records | Materialized RSS p50 / p95 (MiB) | Streaming RSS p50 / p95 (MiB) | Materialized → streaming CPU p50 (ms) |
| --- | ---: | ---: | ---: |
| CSV, 8 columns | 88.32 / 88.49 | 12.52 / 12.69 | 247.87 → 191.52 |
| JSON array vs. JSON Lines | 40.89 / 41.13 | 12.69 / 12.75 | 119.11 → 242.96 |

Counting streams isolated file-read costs. On the large cases, in-process traced peak allocations went from 67.23 MB to 0.072 MB for CSV and 26.50 MB to 0.023 MB for JSON; this is `tracemalloc`, not process RSS. JSON Lines trades CPU for lower memory and requires the corresponding file format. Small files have little RSS benefit. The CSV specialization reduced median materialized CPU at 8,192 rows from 12.16 to 7.06 ms (2 columns) and from 20.61 to 14.85 ms (8 columns). The 16-row and 32-column fallback cells both showed slight regressions. A standalone `csvrows` probe grew from 829 to 2,116 bytes, including its generic fallback. The paid-total probe grew from 430 to 544 bytes. The report includes all sizes and raw samples, not just wins.

## Verification and reproduction

Run from the repository root with the baseline revision available. The following checks do not call a model:

```sh
export PYTHONDONTWRITEBYTECODE=1
python -m unittest discover -s tests
python -m unittest benchmarks.long.workloads.test_cases benchmarks.patterns.evaluation.test_cases
python -m benchmarks.optimization.frontend --check-only
python -m benchmarks.optimization.pipelines --checks-only
python -m benchmarks.optimization.approved --recipes-only --rounds 1
python -m benchmarks.optimization.approved --rounds 13 > /tmp/agentlang-local-results.json
python -m benchmarks.patterns.generation.factorial --out /tmp/agentlang-factorial-plan
```

| CPython | Unit tests run (skipped) | Workload tests passed | Frontend cases | Pipeline comparisons |
| --- | ---: | ---: | ---: | ---: |
| 3.10.22 | 68 (5) | 8 | 3,402 | 2,097,152 |
| 3.11.18 | 68 (5) | 8 | 3,402 | 2,097,152 |
| 3.12.4 | 68 (2) | 8 | 3,402 | 2,097,152 |
| 3.13.18 | 68 (2) | 8 | 3,402 | 2,097,152 |
| 3.14.10 | 68 (0) | 8 | 3,402 | 2,097,152 |

Each frontend replay compares the historical scan and verifies that both current lowering paths agree on acceptance and, for valid inputs, AST and short-stage count. Every pipeline replay includes 52,166 matching exception cases. The nine recipe fixture cells have the same stdout hashes across all five interpreters. The unit suite also covers bindings and scope edge cases, original CLI traceback lines, compile argument handling, LRU identity and invalidation, generator closures and errors, exact mean behavior, and streaming CSV/JSONL contracts. The factorial dry run was a complete 30-trial preregistration; its repair and usage-accounting paths were verified with scripted responses, not live inference.

On 3.12.4 the archived generation verifier replayed 32 of 32 singleton trial sequences and the batch verifier replayed 16 of 16 accepted programs. The codec check agreed on 5,128 parse inputs and 1,024 serializer inputs. These are all local replays. With the optional `[bench]` extra installed, repeat them with:

```sh
python -m benchmarks.patterns.generation.verify \
  benchmarks/patterns/generation/observations/results.json --out /tmp/agentlang-archive-audit.json
python -m benchmarks.patterns.batch.verify --out /tmp/agentlang-batch-audit.json
python -m benchmarks.optimization.codecs > /tmp/agentlang-codecs.json
```
