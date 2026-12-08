"""Load the previous release side by side with the working tree for comparisons."""

import subprocess
import sys
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from benchmarks.scripting.launches import ROOT, stage_package

REVISION = "0e896bc4efcdf0d93b012dbf181b73e4f99f05d1"


def scripts():
    """The full .ag corpus at the start of this round."""
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", REVISION], cwd=ROOT, text=True)
    for path in names.splitlines():
        if path.endswith(".ag"):
            yield path, subprocess.check_output(["git", "show", f"{REVISION}:{path}"], cwd=ROOT).decode()


def load_compiler(directory, revision=REVISION):
    """Stage the pinned package in a caller-owned temporary directory."""
    stage_package(directory, revision)
    path = Path(directory) / "agentlang" / "__init__.py"
    name = "_agentlang_baseline_" + revision[:12]
    spec = spec_from_file_location(name, path, submodule_search_locations=[str(path.parent)])
    if spec is None or spec.loader is None:
        raise ImportError(f"unable to load staged package at {path}")
    module = module_from_spec(spec)
    # A preceding benchmark in this process may have removed its staging directory.
    for module_name in tuple(sys.modules):
        if module_name.startswith(name + "."):
            sys.modules.pop(module_name)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return import_module(f"{name}.compiler")
