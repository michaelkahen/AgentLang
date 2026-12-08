"""Semantic operations available to both AgentLang and the native Python control."""

import builtins as _ag_builtins

_ag_dumps = _ag_sha256 = _ag_selection = None
# A new module load gets a distinct process-local artifact identity.
HELPER_CACHE_TAG = object()


def csvrows(path):
    """Read a UTF-8 CSV into a list of dictionaries, using its header as keys."""
    return _ag_builtins.list(_ag_itercsvrows(path))


def itercsvrows(path):
    """Yield CSV records with csvrows semantics; close the iterator if stopping early."""
    return _ag_itercsvrows(path)


def _ag_itercsvrows(path):
    import csv
    from itertools import zip_longest

    with _ag_builtins.open(path, encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream)
        fields = _ag_builtins.next(reader, [])
        width = _ag_builtins.len(fields)
        builder = _ag_csv_builder(fields, stream)
        for row in reader:
            if row:
                size = _ag_builtins.len(row)
                if builder is not None and size == width:
                    record = builder(row)
                elif size > width:
                    record: dict = _ag_builtins.dict(_ag_builtins.zip(fields, row, strict=False))
                    record[None] = row[width:]
                else:
                    record = _ag_builtins.dict(zip_longest(fields, row))
                yield record


def _ag_csv_builder(fields, stream):
    # One short generated dictionary literal can avoid the per-row zip and
    # dict constructor. Only pay setup on sufficiently large regular files.
    if not 2 <= _ag_builtins.len(fields) <= 8:
        return None
    import os
    import stat
    import sys

    if sys.implementation.name != "cpython":
        return None
    try:
        info = os.fstat(stream.fileno())
    except (_ag_builtins.OSError, _ag_builtins.AttributeError):
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size < 65536:
        return None
    if _ag_builtins.sum(_ag_builtins.map(_ag_builtins.len, fields)) > 1024:
        return None
    # csv.reader yields plain strings; ASCII repr emits Python string literals,
    # never expressions, even for hostile headers, newlines or non-ASCII text.
    pairs = ", ".join(f"{field!a}: row[{index}]"
                      for index, field in _ag_builtins.enumerate(fields))
    return _ag_builtins.eval("lambda row: {" + pairs + "}", {"__builtins__": {}})  # noqa: S307


def readjson(path=None):
    """Load JSON from a UTF-8 file or from standard input when path is omitted."""
    import json
    import sys

    if path is None:
        # pi-lens-ignore: unchecked-throwing-call-python
        return json.load(sys.stdin)
    with _ag_builtins.open(path, encoding="utf-8") as stream:
        # pi-lens-ignore: unchecked-throwing-call-python
        return json.load(stream)


def iterjsonl(path):
    """Yield one strict JSON value per line of a UTF-8 file."""
    import json

    def reject_constant(token):
        raise _ag_builtins.ValueError(f"invalid JSON constant {token}")

    decode = json.JSONDecoder(parse_constant=reject_constant).decode
    with _ag_builtins.open(path, encoding="utf-8", newline="\n") as stream:
        for number, line in _ag_builtins.enumerate(stream, 1):
            try:
                value = decode(line)
            except _ag_builtins.ValueError as exc:
                raise _ag_builtins.ValueError(f"{path}: JSON Lines record {number}: {exc}") from exc
            yield value


def writejson(value):
    """Print one JSON value, using Python's default JSON formatting."""
    global _ag_dumps
    if (dumps := _ag_dumps) is None:
        from json import dumps
        _ag_dumps = dumps
    _ag_builtins.print(dumps(value))


def parsevalue(text, default=None):
    """Read JSON or a Python literal, returning default when neither parses."""
    import json

    try:
        return json.loads(text)
    except (_ag_builtins.ValueError, _ag_builtins.RecursionError, _ag_builtins.TypeError):
        pass
    if not _ag_builtins.isinstance(text, _ag_builtins.str):
        return default
    import ast

    try:
        return ast.literal_eval(text.strip())
    except (_ag_builtins.ValueError, _ag_builtins.TypeError, _ag_builtins.SyntaxError,
            _ag_builtins.RecursionError, _ag_builtins.OverflowError):
        return default


def jsonbytes(value):
    """Serialize using default JSON formatting, one LF, and UTF-8."""
    global _ag_dumps
    if (dumps := _ag_dumps) is None:
        from json import dumps
        _ag_dumps = dumps
    return (dumps(value) + "\n").encode("utf-8")


def shahex(data):
    """Return a SHA-256 digest as lowercase hexadecimal."""
    global _ag_sha256
    if (sha256 := _ag_sha256) is None:
        from hashlib import sha256
        _ag_sha256 = sha256
    return sha256(data).hexdigest()


def least(items, key=None):
    """First minimum item by key, including the first item in a tie."""
    return _ag_builtins.min(items, key=key)


def greatest(items, key=None):
    """First maximum item by key, including the first item in a tie."""
    return _ag_builtins.max(items, key=key)


def smallest(items, n, key=None):
    """Select up to n lowest-ranked items in stable order."""
    global _ag_selection
    if (selection := _ag_selection) is None:
        from heapq import nsmallest
        from operator import index
        _ag_selection = selection = nsmallest, index
    select, to_index = selection
    n = to_index(n)
    if n < 0:
        raise _ag_builtins.ValueError("n must be nonnegative")
    return select(n, items, key=key)


c = csvrows
r = readjson
wj = writejson
v = parsevalue
b = jsonbytes
h = shahex
k = least
x = greatest
t = smallest

# Native execution and standalone compilation use the same public vocabulary.
SHARED_HELPERS: dict = {
    fn.__name__: fn for fn in (csvrows, itercsvrows, readjson, iterjsonl, writejson, parsevalue,
                               jsonbytes, shahex, least, greatest, smallest)
}
SHARED_HELPERS.update(c=c, r=r, wj=wj, v=v, b=b, h=h, k=k, x=x, t=t)

# Standalone output embeds the same functions, plus their private dependencies.
HELPER_DEPENDENCIES = {"csvrows": (_ag_itercsvrows, _ag_csv_builder),
                       "itercsvrows": (_ag_itercsvrows, _ag_csv_builder)}
HELPER_INITIALIZERS = {"jsonbytes": "_ag_dumps", "writejson": "_ag_dumps",
                       "shahex": "_ag_sha256", "smallest": "_ag_selection"}
