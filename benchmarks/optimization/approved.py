"""Measure prepared reuse, fresh CLI, streaming I/O and the two workload recipes."""

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import random
import signal
import subprocess
import sys
import tempfile
import time
import tracemalloc
from contextlib import redirect_stdout
from functools import partial
from io import StringIO
from pathlib import Path
from statistics import median

from agentlang import compile_source
from agentlang.compiler import prepare_run
from agentlang.helpers import csvrows, itercsvrows, iterjsonl, readjson
from agentlang.preparation import PreparationCache, prepare
from benchmarks.long.runtime.run import measure, timed_out
from benchmarks.long.workloads.cases import matches
from benchmarks.optimization.baseline import load_compiler, scripts
from benchmarks.patterns.evaluation.cases import prepare as prepare_fixture
from benchmarks.scripting.launches import ARCHIVE, ROOT, stage_package

BASELINE = '89b08083676c37b3d6a3dac818de3fa8e107ae33'
SEED = 553829
RECIPES = Path(__file__).with_name('recipes')


def summary(samples, columns):
    result = {}
    for key, rows in samples.items():
        result[key] = {}
        for col, metric in enumerate(columns):
            values = sorted(row[col] for row in rows)
            result[key][metric] = {'p50': median(values), 'p95': values[math.ceil(len(values) * .95) - 1]}
    return {'columns': columns, 'summary': result, 'samples': samples}


def sampled(actions, rounds, rng, columns=('wall_ms', 'cpu_ms')):
    samples = {key: [] for key in actions}
    order = list(actions)
    for rep in range(rounds + 2):
        rng.shuffle(order)
        for key in order:
            row = actions[key]()
            if rep >= 2:
                samples[key].append(row)
    return summary(samples, columns)


def elapsed(action, iterations=1):
    def run():
        wall = time.perf_counter_ns()
        cpu = time.process_time_ns()
        for _ in range(iterations):
            action()
        return [(time.perf_counter_ns() - wall) / (1e6 * iterations),
                (time.process_time_ns() - cpu) / (1e6 * iterations)]
    return run


def reuse(old, rounds, rng):
    corpus = []
    for path, source in scripts():
        actions = {'previous': elapsed(partial(old.prepare_run, source, path), 5),
                   'current': elapsed(partial(prepare_run, source, path), 5)}
        corpus.append({'path': path, 'source_sha256': hashlib.sha256(source.encode()).hexdigest(),
                       **sampled(actions, rounds, rng)})
    sequences: dict = {}
    result: dict = {'corpus': corpus, 'reuse_sequences': sequences}
    for label, source in (('small', 'out = [1,2,3]:u'),
                          ('large', "rows = [{'x':1}] * 8192\nout = rows:u _$x")):
        cache = PreparationCache(maxsize=32)
        artifact = cache.prepare(source, 'same.ag')
        result[label] = sampled({'lookup_hit': elapsed(partial(cache.prepare, source, 'same.ag'), 4000),
                                 'uncached_prepare': elapsed(partial(prepare, source, 'same.ag'), 40),
                                 'fresh_execute': elapsed(artifact.execute, 40)}, rounds, rng)
        for unique in (1, 80):
            names = [f'{i % unique}.ag' for i in range(80)]

            def run(cached, names=names, source=source):
                owned = PreparationCache(32)
                stage = owned.prepare if cached else prepare
                return elapsed(lambda: [stage(source, name).execute()['out'] for name in names])()

            label_reuse = 'high_reuse' if unique == 1 else 'no_reuse'
            sequences[f'{label}/{label_reuse}'] = sampled({
                'cached': lambda run=run: run(True), 'uncached': lambda run=run: run(False)}, rounds, rng)
    return result


def process_output(command, directory, env, stdin, expected):
    completed = subprocess.run(command, cwd=directory, env=env, input=stdin.read_bytes(),
                               capture_output=True, check=True, timeout=30)
    if not matches(completed.stdout, expected):
        raise AssertionError(command)
    return completed.stdout


def process_action(command, directory, env, stdin, expected):
    def run():
        values = measure(command, directory, env, stdin, expected, 30)
        return [values[i] for i in (0, 3, 4)]
    return run


def launches(old, root, rounds, rng):
    directory = root / 'launch'
    directory.mkdir()
    packages = {k: root / k for k in ('baseline', 'current')}
    stage_package(packages['baseline'], BASELINE)
    stage_package(packages['current'])
    stdin = directory / 'input.json'
    stdin.write_text('[{"paid":true,"cents":350}]\n', encoding='utf-8')
    source = ROOT / 'examples/terse/paid_total.ag'
    old_text = old.compile_source(source.read_text(encoding='utf-8'), str(source))
    aot = directory / 'aot.py'
    aot.write_text(compile_source(source.read_text(encoding='utf-8'), str(source)), encoding='utf-8')
    cells = {}
    for flags in ([], ['-S']):
        base = [sys.executable, *flags]
        for command in ('run', 'compile'):
            actions = {}
            for arm, package in packages.items():
                env = {'PATH': os.defpath, 'PYTHONPATH': str(package), 'PYTHONHASHSEED': '0'}
                args = [*base, '-m', 'agentlang', command, str(source)]
                if command == 'run':
                    actions[arm] = process_action(args, directory, env, stdin, 350)
                else:
                    # Capture the emitted file via -o, then check its bytes per invocation.
                    expected = old_text if arm == 'baseline' else aot.read_text(encoding='utf-8')
                    target = directory / f'{arm}-emit.py'

                    def compile_only(args=args, env=env, target=target, expected=expected):
                        start = time.perf_counter_ns()
                        with subprocess.Popen([*args, '-o', str(target)], cwd=directory, env=env,
                                              stdout=subprocess.DEVNULL) as child:
                            _, status, usage = os.wait4(child.pid, 0)
                            wall = (time.perf_counter_ns() - start) / 1e6
                            child.returncode = os.waitstatus_to_exitcode(status)
                        if child.returncode or target.read_text(encoding='utf-8') != expected:
                            raise AssertionError(args)
                        rss = usage.ru_maxrss / (1024**2 if sys.platform == 'darwin' else 1024)
                        return [wall, (usage.ru_utime + usage.ru_stime) * 1e3, rss]
                    actions[arm] = compile_only
            if command == 'run':
                actions['aot'] = process_action([*base, '-I', str(aot)], directory, os.environ, stdin, 350)
            cells[f'{command}/{"-S" if flags else "normal"}'] = sampled(
                actions, rounds, rng, ('wall_ms', 'cpu_ms', 'peak_rss_mib'))
    csv_source = "p len(csvrows('data.csv'))\n"
    cells['emitted_bytes'] = {
        'paid_total': {'baseline': len(old_text.encode()), 'current': aot.stat().st_size},
        'csvrows': {'baseline': len(old.compile_source(csv_source).encode()),
                    'current': len(compile_source(csv_source).encode())},
    }
    return cells


def unique_movie_cells(directory):
    # Distinct JSON whitespace spellings retain the oracle and defeat the
    # per-cell cache, including for the Python-literal and malformed inputs.
    for file in ('movies.csv', 'credits.csv'):
        path = directory / file
        with path.open(encoding='utf-8', newline='') as stream:
            rows = list(csv.reader(stream))
        with path.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(rows[0])
            for i, (key, cell) in enumerate(rows[1:]):
                writer.writerow((key, cell + f'{i:014b}'.translate(str.maketrans('01', ' \t'))))


def recipe_checks(root, rounds, rng):
    results = {}
    for task in ('knn_grid', 'movie_credits'):
        variants = ['base', 'edges', 'audit', 'profile']
        if task == 'movie_credits':
            variants.append('unique_profile')
        for variant in variants:
            directory = root / task / variant
            fixture = prepare_fixture(task, variant.removeprefix('unique_'), directory)
            if variant == 'unique_profile':
                unique_movie_cells(directory)
            stdin = directory / 'stdin'
            stdin.write_bytes(fixture['stdin'])
            actions, prepared, answers = {}, {}, []
            files = {'archived': ARCHIVE / f'{task}-compact-r1-a1.ag', 'recipe': RECIPES / f'{task}.ag'}
            for arm, path in files.items():
                source = path.read_text(encoding='utf-8')
                python = directory / f'{arm}.py'
                python.write_text(compile_source(source, str(path)), encoding='utf-8')
                aot = [sys.executable, '-I', str(python)]
                memory = [sys.executable, '-m', 'agentlang', 'run', str(path)]
                env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONHASHSEED='0')
                for option in (aot, memory):
                    answers.append(process_output(option, directory, env, stdin, fixture['expected']))
                actions[arm] = process_action(aot, directory, env, stdin, fixture['expected'])
                artifact = prepare(source, str(path))

                def in_process(artifact=artifact):
                    with redirect_stdout(StringIO()) as out:
                        artifact.execute()
                    return out.getvalue().encode()
                prepared[arm] = in_process
            if len(set(answers)) != 1:
                raise AssertionError((task, variant, 'not byte-identical'))
            cwd = Path.cwd()
            try:
                os.chdir(directory)
                if any(fn() != answers[0] for fn in prepared.values()):
                    raise AssertionError((task, variant, 'prepared output differs'))
                in_process_samples = sampled({k: elapsed(v) for k, v in prepared.items()}, rounds, rng)
            finally:
                os.chdir(cwd)
            results[f'{task}/{variant}'] = {'dimensions': fixture['dimensions'],
                                           'stdout_sha256': hashlib.sha256(answers[0]).hexdigest(),
                                           'prepared': in_process_samples,
                                           **sampled(actions, rounds, rng, ('wall_ms', 'cpu_ms', 'peak_rss_mib'))}
    return results


def count_rows(reader, path):
    return sum(1 for _ in reader(path))


def traced_peak(reader, path, count):
    tracemalloc.start()
    try:
        if count_rows(reader, path) != count:
            raise AssertionError(path)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def streaming(old, root, rounds, rng):
    directory = root / 'streams'
    directory.mkdir()
    stdin = directory / 'stdin'
    stdin.write_bytes(b'')
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONHASHSEED='0')
    cells = {}
    for n, width in ((16, 2), (8192, 2), (8192, 8), (8192, 32), (100_000, 8)):
        path = directory / 'table.csv'
        with path.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow([f'key{i}' for i in range(width)])
            writer.writerows(['12345abc'] * width for _ in range(n))
        readers = {'previous_materialized': old.SHARED_HELPERS['csvrows'], 'materialized': csvrows,
                   'streaming': itercsvrows}
        result = {'bytes': path.stat().st_size, 'wall_cpu': sampled({
            key: elapsed(partial(count_rows, reader, path)) for key, reader in readers.items()
        }, rounds, rng), 'traced_peak_bytes': {key: traced_peak(reader, path, n) for key, reader in readers.items()}}
        actions = {}
        for key, helper in (('materialized', 'csvrows'), ('streaming', 'itercsvrows')):
            count = f'sum(1 for _ in {helper}({str(path)!r}))'
            command = [sys.executable, '-c', f'from agentlang.helpers import {helper}\nprint({count})']
            actions[key] = process_action(command, directory, env, stdin, n)
        result['process'] = sampled(actions, rounds, rng, ('wall_ms', 'cpu_ms', 'peak_rss_mib'))
        cells[f'csv/{n}x{width}'] = result

    for n in (16, 100_000):
        array, lines = directory / 'data.json', directory / 'data.jsonl'
        unit = b'{"id":1,"tag":"testing"}'
        array.write_bytes(b'[' + (unit + b',') * (n - 1) + unit + b']')
        lines.write_bytes((unit + b'\n') * n)
        actions = {}
        allocations = {}
        for key, helper, path in (('materialized', 'readjson', array), ('streaming', 'iterjsonl', lines)):
            count = f'sum(1 for _ in {helper}({str(path)!r}))'
            command = [sys.executable, '-c', f'from agentlang.helpers import {helper}\nprint({count})']
            actions[key] = process_action(command, directory, env, stdin, n)
            reader = readjson if key == 'materialized' else iterjsonl
            allocations[key] = traced_peak(reader, path, n)
        cells[f'json/{n}'] = {'traced_peak_bytes': allocations, 'bytes': [array.stat().st_size, lines.stat().st_size],
                              **sampled(actions, rounds, rng, ('wall_ms', 'cpu_ms', 'peak_rss_mib'))}
    return cells


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rounds', type=int, default=9)
    parser.add_argument('--recipes-only', action='store_true')
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error('--rounds must be positive')
    signal.signal(signal.SIGALRM, timed_out)
    rng = random.Random(SEED)
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        report = {'baseline': BASELINE, 'seed': SEED, 'python': platform.python_version(),
                  'platform': platform.platform(), 'rounds': args.rounds, 'warmups': 2,
                  'recipes': recipe_checks(root, args.rounds, rng)}
        if not args.recipes_only:
            old = load_compiler(root / 'old', BASELINE)
            report['prepare'] = reuse(old, args.rounds, rng)
            report['launches'] = launches(old, root, args.rounds, rng)
            report['streaming'] = streaming(old, root, args.rounds, rng)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
