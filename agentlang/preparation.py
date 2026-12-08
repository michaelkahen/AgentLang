"""Explicit, process-local reuse of trusted compiled programs."""

import sys
from functools import lru_cache
from types import CodeType
from typing import NamedTuple


class PreparedProgram(NamedTuple):
    """A code object and initial bindings, never an execution namespace."""

    code: CodeType
    bindings: tuple[tuple[str, object], ...]

    def execute(self):
        """Execute with fresh globals in the current process and return those globals."""
        env = dict(self.bindings, __name__="__main__", __file__=self.code.co_filename,
                   __package__=None, __spec__=None)
        exec(self.code, env)  # noqa: S102 - trusted source; this is a script runner.
        return env


def prepare(source, filename="<agentlang>"):
    """Prepare trusted source for repeated execution in this interpreter."""
    from .compiler import prepare_run

    return _artifact(source, filename, prepare_run)


def _artifact(source, filename, backend, _helper_version=None, _configuration=None):
    code, bindings = backend(source, filename)
    return PreparedProgram(code, tuple(bindings.items()))


class PreparationCache:
    """Bounded LRU for exact source and filename, owned by a caller in one process."""

    def __init__(self, maxsize=32):
        if type(maxsize) is not int or maxsize < 1:
            raise ValueError("maxsize must be a positive integer")
        from . import compiler, helpers

        self._compiler = compiler
        self._helpers = helpers
        self._configuration = (sys.implementation.cache_tag, sys.flags.optimize)
        self._cache = lru_cache(maxsize=maxsize)(_artifact)

    def prepare(self, source, filename="<agentlang>"):
        """Reuse preparation, not execution state. Compilation errors are not cached."""
        return self._cache(source, filename, self._compiler.prepare_run, self._helpers.HELPER_CACHE_TAG,
                           self._configuration)

    def clear(self):
        """Drop cached code objects and reset hit and miss counters."""
        self._cache.cache_clear()

    def cache_info(self):
        """Return hit, miss and capacity counters (as for functools.lru_cache)."""
        return self._cache.cache_info()
