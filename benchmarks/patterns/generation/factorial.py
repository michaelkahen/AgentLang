"""Preregister a held-out request factorial (dry run unless --live is explicit)."""

import argparse
import math
import platform
import random
import shutil
import subprocess
import time
from pathlib import Path
from statistics import median

from benchmarks.patterns.batch.run import prompt as batch_prompt
from benchmarks.patterns.batch.run import split_response
from benchmarks.patterns.generation.client import HERE, invoke
from benchmarks.patterns.generation.factorial_cases import BATCH, PROMPTS, prepare
from benchmarks.patterns.generation.run import (
    LIMITS,
    VARIANTS,
    atomic_write,
    digest,
    grade,
    now,
    prompt,
)

ARMS = ('python', 'user-card', 'system-card')
SHAPES = ('single', 'batch')


def schedule(seed, rounds):
    rng = random.Random(seed)
    plan = []
    for number in range(1, rounds + 1):
        order = list(BATCH)
        rng.shuffle(order)
        block = [{'round': number, 'arm': arm, 'shape': shape, 'tasks': tasks}
                 for arm in ARMS for shape, jobs in (('single', [[t] for t in order]), ('batch', [order]))
                 for tasks in jobs]
        rng.shuffle(block)
        plan.extend(block)
    return plan


def request_for(arm, shape, pending, feedback):
    language = 'python' if arm == 'python' else 'compact'
    options = {'prompts': PROMPTS, 'card_in_user': arm == 'user-card'}
    if shape == 'batch':  # A repair request may contain only one remaining task.
        return batch_prompt(language, pending, feedback, **options)
    problem, previous = feedback.get(pending[0], (None, None))
    return prompt(pending[0], language, previous, problem, **options)


def instructions_for(arm):
    base = (HERE / 'instructions.txt').read_text(encoding='utf-8')
    if arm == 'system-card':
        return base.rstrip() + '\n\n' + (HERE / 'syntax.txt').read_text(encoding='utf-8').strip() + '\n'
    return base


def totals(attempts, rates):
    usage = [a['client'].get('service_usage') for a in attempts]
    complete = [u for u in usage if u is not None and {'input_tokens', 'output_tokens'} <= u.keys()]
    result = {'requests': len(usage), 'usage_observed': len(complete),
              'cache_usage_observed': sum('cached_input_tokens' in u for u in complete),
              'service_tokens': None, 'cached_input_tokens': None, 'uncached_input_tokens': None,
              'input_tokens': None, 'output_tokens': None, 'estimated_cost': None}
    # A missing usage event cannot be treated as a zero-token failed request.
    if len(complete) != len(usage):
        return result
    input_ = sum(u['input_tokens'] for u in complete)
    output = sum(u['output_tokens'] for u in complete)
    result.update(input_tokens=input_, output_tokens=output, service_tokens=input_ + output)
    if result['cache_usage_observed'] == len(usage):
        cached = sum(u['cached_input_tokens'] for u in complete)
        uncached = input_ - cached
        result.update(cached_input_tokens=cached, uncached_input_tokens=uncached)
        if rates is not None:
            result['estimated_cost'] = (uncached * rates[0] + cached * rates[1] + output * rates[2]) / 1e6
    return result


def run_trial(entry, out, index, generate, rates=None):
    arm, shape = entry['arm'], entry['shape']
    language = 'python' if arm == 'python' else 'compact'
    pending = list(entry['tasks'])
    accepted, feedback, first_candidates, first_usable = {}, {}, {}, {}
    attempts = []
    started = time.perf_counter()
    budget = 270 if shape == 'batch' else LIMITS['trial_seconds']
    deadline = started + budget
    for number in range(1, LIMITS['attempts'] + 1):
        remaining = deadline - time.perf_counter()
        if not pending or remaining <= 0:
            break
        request = request_for(arm, shape, pending, feedback)
        limit = 120 if shape == 'batch' else LIMITS['attempt_seconds']
        response, metrics, issue = generate(request, arm, min(limit, remaining))
        tag = f'{index:04}-attempt{number}'
        (out / f'{tag}-request.txt').write_text(request, encoding='utf-8')
        (out / f'{tag}-response.txt').write_text(response, encoding='utf-8')
        programs = ({pending[0]: response} if shape == 'single' else split_response(response, pending)) if not issue else {}
        if number == 1:
            first_candidates = programs.copy()
        checks = {}
        for task in pending:
            source = programs.get(task, '')
            if not source:
                diagnostic, fixtures = issue or 'Return exactly one source for every requested report.', {}
            else:
                diagnostic, fixtures = grade(source, task, language, VARIANTS, deadline, fixture_builder=prepare)
            checks[task] = {'diagnostic': diagnostic, 'fixtures': fixtures}
            if diagnostic is None:
                accepted[task] = (number, source)
                first_usable[task] = time.perf_counter() - started
            else:
                feedback[task] = (diagnostic, source)
        attempts.append({'attempt': number, 'requested': pending, 'checks': checks, 'client': metrics,
                         'request_path': f'{tag}-request.txt', 'request_sha256': digest(request),
                         'response_path': f'{tag}-response.txt', 'response_sha256': digest(response),
                         'elapsed_s': time.perf_counter() - started})
        pending = [task for task in pending if task not in accepted]
    elapsed = time.perf_counter() - started

    def audit(task, source):
        if not source:
            return False
        problem, _ = grade(source, task, language, ('audit',), time.perf_counter() + 30, fixture_builder=prepare)
        return problem is None

    first_audit = {task: audit(task, first_candidates.get(task)) for task in entry['tasks']}
    final_audit = {task: first_audit[task] if number == 1 else audit(task, source)
                   for task, (number, source) in accepted.items()}
    return {**entry, 'attempts': attempts, 'wall_s': elapsed, 'failed_tasks': pending,
            'first_usable_s': first_usable, 'first_usable_answer_s': min(first_usable.values(), default=None),
            'first_pass_audit': first_audit, 'accepted_audit': final_audit,
            'usage': totals(attempts, rates), 'repair_usage': totals(attempts[1:], rates),
            'repair_wall_s': elapsed - attempts[0]['elapsed_s'] if len(attempts) > 1 else 0.0}


def distribution(values):
    if not values:
        return None
    values.sort()
    return {'n': len(values), 'p50': median(values), 'p95': values[math.ceil(0.95 * len(values)) - 1]}


def summarize(trials, rates):
    results = {}
    for arm in ARMS:
        for shape in SHAPES:
            rows = [t for t in trials if t['arm'] == arm and t['shape'] == shape]
            results[f'{arm}/{shape}'] = {
                'trials': len(rows), 'tasks': sum(len(t['tasks']) for t in rows),
                'failed_tasks': sum(len(t['failed_tasks']) for t in rows),
                'first_pass_audit_passes': sum(sum(t['first_pass_audit'].values()) for t in rows),
                'accepted_audit_passes': sum(sum(t['accepted_audit'].values()) for t in rows),
                'wall_s': distribution([t['wall_s'] for t in rows]),
                'repair_wall_s': distribution([t['repair_wall_s'] for t in rows]),
                'first_usable_answer_s': distribution([t['first_usable_answer_s'] for t in rows
                                                       if t['first_usable_answer_s'] is not None]),
                'per_task_usable_s': distribution([s for t in rows for s in t['first_usable_s'].values()]),
                'usage': totals([a for t in rows for a in t['attempts']], rates),
                'repair_usage': totals([a for t in rows for a in t['attempts'][1:]], rates),
            }
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True, help='new directory for preregistration and results')
    parser.add_argument('--seed', type=int, default=88473)
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--live', action='store_true', help='make billed model calls and execute generated programs')
    parser.add_argument('--model', help='explicit model for a live run')
    parser.add_argument('--max-requests', type=int, help='authorize at most this many service requests')
    parser.add_argument('--rates-per-million', type=float, nargs=3, metavar=('INPUT', 'CACHED', 'OUTPUT'))
    args = parser.parse_args(argv)
    if args.rounds < 1:
        parser.error('--rounds must be positive')
    if args.rates_per_million and any(not math.isfinite(rate) or rate < 0 for rate in args.rates_per_million):
        parser.error('rates must be finite and nonnegative')
    plan = schedule(args.seed, args.rounds)
    max_requests = LIMITS['attempts'] * len(plan)
    if args.live:
        if not args.model or args.max_requests is None or args.max_requests < max_requests:
            parser.error(f'live mode requires --model and --max-requests of at least {max_requests}; reduce rounds if needed')
        if platform.system() != 'Darwin' or not Path('/usr/bin/sandbox-exec').is_file() or not shutil.which('codex'):
            parser.error('live mode requires codex and macOS sandbox-exec; use a disposable host or account')
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    prefixes = {arm: instructions_for(arm) for arm in ARMS}
    paths = {arm: out / f'{arm}-instructions.txt' for arm in ARMS}
    for arm in ARMS:
        paths[arm].write_text(prefixes[arm], encoding='utf-8')
    for index, entry in enumerate(plan, 1):
        request = request_for(entry['arm'], entry['shape'], entry['tasks'], {})
        name = f'{index:04}-initial-request.txt'
        (out / name).write_text(request, encoding='utf-8')
        entry.update(first_request_path=name, first_request_sha256=digest(request))
    cli = subprocess.check_output(['codex', '--version'], text=True).strip() if args.live else None
    trials: list[dict] = []
    report = {'mode': 'live' if args.live else 'dry-run', 'model': args.model, 'client': cli,
              'python': platform.python_version(), 'seed': args.seed, 'rounds': args.rounds,
              'variants': VARIANTS, 'audit_not_used_for_repairs': True, 'limits': LIMITS,
              'max_possible_requests': max_requests, 'rates_per_million': args.rates_per_million,
              'system_sha256': {arm: digest(text) for arm, text in prefixes.items()},
              'schedule': plan, 'trials': trials, 'started_utc': now()}
    manifest = out / 'results.json'
    atomic_write(manifest, report)
    if args.live:
        def generate(request, arm, timeout):
            return invoke(request, 'lean', timeout, model=args.model, instructions_path=paths[arm])

        for index, entry in enumerate(plan, 1):
            trials.append(run_trial(entry, out, index, generate, args.rates_per_million))
            atomic_write(manifest, report)
        report['summary'] = summarize(trials, args.rates_per_million)
    report['finished_utc'] = now()
    atomic_write(manifest, report)
    print(f'{report["mode"]}: {len(plan)} trials, up to {max_requests} model requests; {manifest}')


if __name__ == '__main__':
    main()
