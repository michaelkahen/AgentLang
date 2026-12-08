# Language reference

AgentLang accepts Python statements and expressions. A pipeline starts at the outer level of an assignment, a return, or an output statement. Each stage takes the previous result as input. Inside a stage expression, `_` is the current item.

```text
def mean_goal(rows, state):
    return rows:w _["state"] == state:a float(_["usd_goal_real"])
```

## Pipeline stages

The compact and long spellings produce the same operations. A compact stage starts with a colon. The full name can follow a pipe or a colon.

| Compact | Long | Result |
| --- | --- | --- |
| `:w EXPR` | `\| where EXPR` | Yield items satisfying the expression. |
| `:m EXPR` | `\| map EXPR` | Yield the expression for each item. |
| `:f EXPR` | `\| flat EXPR` | Yield each element of the iterable returned for each item. |
| `:n` | `\| count` | Count the items. |
| `:u` | `\| sum` | Sum the items. An optional expression transforms each item first. |
| `:a` | `\| mean` | Apply `statistics.mean` (not `fmean`), optionally after transforming each item. |
| `:s` | `\| sort` | Return a stably sorted list. An optional expression supplies the key. |
| `:c N` | `\| common N` | Return up to N value/count pairs using `Counter.most_common`. |
| `:h` | `\| first` | Take the next item. Empty input raises `StopIteration`. |
| `:l` | `\| list` | Materialize the iterable as a list. |
| `:k EXPR`, `:x EXPR` | `\| min EXPR`, `\| max EXPR` | Select the first lowest- or highest-ranked item. Omit the expression to compare items directly. |
| `:t N, EXPR` | `\| top N, EXPR` | Take up to N lowest-ranked items in stable order. N is a nonnegative integer. The comma and key expression are optional. |

Filter, map, and flat-map are lazy. Collect the result with `:l` before JSON serialization or to iterate over it more than once. Assign a pipeline to a variable before using its result inside a larger expression. Use parentheses for Python bitwise expressions inside a stage. Python slices, dictionary literals, strings, and comments can contain colons.

## Working with records

`obj$field` means `obj["field"]`. Lookups can be chained or used in comprehensions, assignment targets, and pipeline expressions. The key must be an identifier touching the dollar sign on both sides (`row$person$name`). Use ordinary subscripts for dynamic keys, non-identifier keys, or integer indices. Inside formatted-string expressions, the shorthand requires Python 3.12 or later.

`obj?field` calls `obj.get("field")` once. For a dictionary, a missing key returns `None`. The receiver must supply a `get` method. Use `row.get("count", 0)` for an explicit default. Both `?` and `$` touch the receiver and the identifier key, and accept keyword spellings. In a chain such as `order$customer?email`, each operator applies to the preceding result.

`d{a,b}` constructs `{"a": a, "b": b}`. Mix local variables with computed fields using `name=expression`. For example, `d{total,orders=len(rows)}` expands to `{"total": total, "orders": len(rows)}`. Entries evaluate from left to right. Field names follow Python's variable naming rules. Use ordinary dictionary syntax for dynamic keys and unpacking.

```text
rows = r()
best = rows:x _$score
ids = rows:t 3, -_$score
top_ids = ids:m _$id:l
j d{best,top_ids}
```

## Lists and tuples of strings

Write `$[team name score]` for `["team", "name", "score"]` and `$(queued running)` for `("queued", "running")`. Words are literal strings, so they need no variable bindings. Separate them with whitespace. Each word must be a valid identifier spelling. Python keywords and Unicode identifiers are allowed, and their exact spelling, order and duplicates are preserved.

`$[]` and `$()` produce empty collections. `$(done)` produces a one-element tuple. A word list creates a fresh list each time it is evaluated. Use quoted strings in ordinary Python collections for elements containing punctuation or spaces.

```text
rows = r():s (_$team, _$name)
columns = $[team name score]
j [[row[key] for key in columns] for row in rows]
```

The example sorts the records by team and then by name, and emits each record's values in the requested column order. [Runnable script](../examples/terse/score_table.ag)

## Input, output and shared functions

| Compact | Long | Behavior |
| --- | --- | --- |
| `r()`, `r(path)` | `readjson()`, `readjson(path)` | Parse standard input or a UTF-8 JSON file. |
| `c(path)` | `csvrows(path)` | Read a UTF-8 CSV into a list of dictionaries using the header as keys. Blank rows are skipped, missing cells become `None`, and extra cells are collected under the `None` key. |
| `wj(x)` | `writejson(x)` | Print one value using Python's default JSON formatting. |
| `p expr` | `emit expr` | Print the result of an expression or pipeline. |
| `j expr` | `jsonout expr` | Print the result as JSON. |
| `v(text, default=None)` | `parsevalue` | Parse JSON first, then Python literal syntax. Return the default on invalid input. Use `json.loads` when the input contract requires strict JSON syntax. |
| `b(value)` | `jsonbytes` | Serialize with Python's default JSON formatting followed by LF, encoded as UTF-8. |
| `h(data)` | `shahex` | SHA-256 hexadecimal digest of bytes. |
| `k(items, key=None)`, `x(items, key=None)` | `least`, `greatest` | Select the minimum or maximum item using an optional positional key function. Empty input raises `ValueError`. |
| `t(items, n, key=None)` | `smallest` | Stable selection of the n smallest items. Equivalent output to sorting and taking the first n for ordinary orderable keys. |

### Streaming files

- `itercsvrows(path)` is the one-pass counterpart to `csvrows(path)`, with the same CSV quoting, header, blank-row, and ragged-row behavior. `csvrows` still returns a list.
- `iterjsonl(path)` reads a UTF-8 JSON Lines file, yielding one value per LF-delimited record. It accepts CRLF and a final record without LF. It rejects blank lines, multiple values on one line, malformed JSON, and the `NaN`/`Infinity` extensions. Invalid JSON raises `ValueError` with the record number. `readjson` still parses one whole JSON value; JSON arrays are not streamed by `iterjsonl`.

Both iterators open the file on first iteration and close it when exhausted, closed, or an error occurs. If stopping early, use `contextlib.closing`:

```python
from contextlib import closing
from agentlang.helpers import itercsvrows

with closing(itercsvrows("orders.csv")) as rows:
    first = next(rows, None)
```

### Python names and ambiguous spellings

These helpers are also importable from `agentlang.helpers` in Python. AgentLang supplies an implicit helper when analysis finds a possible global read without a definite preceding binding. An ordinary assignment or import can shadow it. Local callbacks, comprehension variables, and closure variables do not request helpers. The compiler does not trace calls, `exec`, or changes made through `globals()`. An ambiguous conditional binding or late-bound global may still get a fallback; use explicit imports if name presence itself matters. Names beginning with `_ag_` are reserved for generated code.

Legacy pipeline and output syntax takes precedence at the outer statement level. `result = items | count` counts items, while `result = (items | count)` uses Python's bitwise OR or set union. `p + 1` prints positive `1`, while `(p + 1)` evaluates an ordinary Python expression. `p(x)` is also an ordinary Python call. Run plain Python files with `python file.py` when no AgentLang parsing is wanted; `agentlang run` uses AgentLang regardless of the filename extension.

## Compilation

The compiler expands record expressions, then checks for possible stage or output-command markers. When a marker is present, the statement parser lowers pipelines to Python generator expressions, built-ins, or standard-library calls. `run` compiles without pretty-printing, keeping later statements on their original physical lines for tracebacks. This is not a full column map for rewritten expressions. `compile` emits readable, standalone Python with the needed helpers; tracebacks from that file refer to its own line numbers.

```sh
python3 -m agentlang compile examples/terse/paid_total.ag
python3 -m agentlang compile examples/terse/paid_total.ag -o /tmp/paid_total.py
printf '%s\n' '[{"paid":true,"cents":350}]' | python3 /tmp/paid_total.py
```

Keep the emitted file for repeated subprocess launches. Rebuild it when source or dependencies change. It needs Python but not an AgentLang installation, unless the original script explicitly imports AgentLang.

### Reuse in one process

```python
from agentlang.preparation import PreparationCache, prepare

program = prepare("total = [2, 5]:u", "totals.ag")
assert program.execute()["total"] == 7
assert program.execute()["total"] == 7  # new globals, same code

cache = PreparationCache(maxsize=32)
script = cache.prepare("total = [2, 5]:u", "totals.ag")
assert cache.prepare("total = [2, 5]:u", "totals.ag") is script
```

Use `prepare` when you already own the artifact and `PreparationCache` when you repeatedly submit trusted source. The caller-owned LRU uses exact source, filename, compiler and helper identities, and Python's runtime and optimization configuration. It does not read files or cache exceptions. Re-read a file before calling `prepare` on it; use `cache_info()` to inspect reuse or `clear()` to release entries. Nothing is serialized. There is no default CLI cache or worker.

`execute()` returns the script globals, with `__name__ == "__main__"` and `__file__` set. It does not replace `sys.modules["__main__"]`, `sys.argv`, `sys.path`, standard streams, or the working directory. A fresh globals dict is **not a sandbox**. Run only trusted code: imported modules and all other process-wide state and side effects can persist. Use the CLI for normal script path/argument handling and a separate process when isolation is needed.

For a model prompt, the [short reference](agent-reference.txt) collects the compact vocabulary. The measured comparison used a [shared helper card](../benchmarks/patterns/generation/operations.txt) and a [dialect addendum](../benchmarks/patterns/generation/syntax.txt).
