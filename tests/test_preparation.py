import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentlang import compile_python, compile_source
from agentlang.compiler import prepare_run


class BindingTests(unittest.TestCase):
    def check(self, source, expected, absent=()):
        code, namespace = prepare_run(source, 'sample.ag')
        for name in absent:
            self.assertNotIn(name, namespace)
        exec(code, namespace)  # noqa: S102
        self.assertEqual(namespace['result'], expected)
        for build in (compile_source, compile_python):
            generated = build(source)
            scope = {}
            exec(generated, scope)  # noqa: S102
            self.assertEqual(scope['result'], expected)
            for name in absent:
                self.assertNotIn(f'def {name}(', generated)
                self.assertNotIn(f'\n{name} = greatest\n', generated)

    def test_module_assignment_and_import(self):
        self.check('x = str\nresult = x(3)\n', '3', ('x', 'greatest'))
        self.check('from json import loads as readjson\nf = readjson\nresult = f("3")\n', 3, ('readjson',))
        self.check('from json import loads as readjson\nresult = readjson("3")\n', 3, ('readjson',))
        self.check('from json import loads as readjson\ntry:\n    result = readjson("3")\nexcept ValueError:\n    result = readjson("4")\n', 3, ('readjson',))

    def test_read_before_assignment_and_conditional_bindings(self):
        self.check('result = x([2, 1])\nx = str\n', 2)
        self.check('global x, greatest\nresult = (x([2, 1]), greatest([4, 3]))\nx = str\n', (2, 4))
        self.check('if bool(0):\n    x = str\nresult = x([2, 1])\n', 2)
        self.check('if bool(0):\n    x = int\nelse:\n    x = str\nresult = x(3)\n', '3', ('x', 'greatest'))
        self.check('for _ in ():\n    x = str\nresult = x([2, 1])\n', 2)

    def test_scopes(self):
        self.check('x = str\ndef f():\n    global x\n    return x(3)\nresult = f()\n', '3', ('x', 'greatest'))
        self.check('def f():\n    global x\n    x = str\n    return x(3)\nresult = f()\n', '3', ('x', 'greatest'))
        self.check('def f():\n    global x\n    value = x([2, 1])\n    x = str\n    return value\nresult = f()\n', 2)
        self.check('def f(x):\n    return [x(3) for _ in range(1)]\nresult = f(str)\n', ['3'], ('x', 'greatest'))
        self.check('x = str\nresult = [x for x in x(31)]\n', ['3', '1'], ('x', 'greatest'))
        self.check('result = [x for x in x([[2], [1]])]\n', [2])
        self.check('class A:\n    x = str\n    value = x(3)\nresult = A.value\n', '3', ('x', 'greatest'))
        self.check('class A:\n    value = x([2, 1])\n    x = str\nresult = A.value\n', 2)
        self.check('x = str\nclass A:\n    x = int\n    value = [x(3) for _ in range(1)]\nresult = A.value\n', ['3'], ('x', 'greatest'))

    def test_generated_ranker_does_not_use_user_alias(self):
        source = 't = None\nresult = [3, 1, 2]:t 2\n'
        code, namespace = prepare_run(source, 'ranking.ag')
        self.assertNotIn('t', namespace)
        exec(code, namespace)  # noqa: S102
        self.assertEqual(namespace['result'], [1, 2])


class PreparationTests(unittest.TestCase):
    def test_reuse_and_fresh_namespaces(self):
        from agentlang.preparation import PreparationCache, prepare

        source = 'assert "value" not in globals()\nvalue = []\nresult = x([1, 3])\n'
        program = prepare(source, 'original.ag')
        one, two = program.execute(), program.execute()
        self.assertIsNot(one['value'], two['value'])
        one['value'] = [1]
        self.assertEqual(two['value'], [])
        self.assertEqual(two['result'], 3)
        self.assertEqual(two['__file__'], 'original.ag')
        self.assertEqual(two['__name__'], '__main__')

        cache = PreparationCache(maxsize=2)
        a = cache.prepare(source, 'original.ag')
        self.assertIs(cache.prepare(source, 'original.ag'), a)
        b = cache.prepare(source, 'other.ag')
        self.assertIsNot(a, b)
        self.assertEqual(b.execute()['__file__'], 'other.ag')
        cache.prepare(source.replace('[1, 3]', '[1, 4]'), 'original.ag')
        self.assertIsNot(cache.prepare(source, 'original.ag'), a)
        cache.clear()
        self.assertEqual(cache.cache_info().currsize, 0)
        with self.assertRaises(ValueError):
            PreparationCache(maxsize=0)

    def test_cache_sees_file_changes_and_does_not_cache_errors(self):
        from agentlang.preparation import PreparationCache

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.ag'
            cache = PreparationCache()
            path.write_text('out = 1\n', encoding='utf-8')
            self.assertEqual(cache.prepare(path.read_text(encoding='utf-8'), str(path)).execute()['out'], 1)
            path.write_text('out = 2\n', encoding='utf-8')
            self.assertEqual(cache.prepare(path.read_text(encoding='utf-8'), str(path)).execute()['out'], 2)
            for _ in range(2):
                with self.assertRaises(SyntaxError):
                    cache.prepare('out =', str(path))
            self.assertEqual(cache.cache_info().currsize, 2)
            self.assertEqual(cache.cache_info().misses, 4)

    def test_cache_key_includes_backend_and_helper_identity(self):
        from agentlang import compiler, helpers
        from agentlang.preparation import PreparationCache

        cache = PreparationCache()
        a = cache.prepare('out = 1')
        with patch.object(helpers, 'HELPER_CACHE_TAG', object()):
            self.assertIsNot(cache.prepare('out = 1'), a)
        with patch.object(compiler, 'prepare_run', wraps=compiler.prepare_run) as backend:
            self.assertIsNot(cache.prepare('out = 1'), a)
            backend.assert_called_once()
        self.assertIs(cache.prepare('out = 1'), a)

    def test_escaped_python_operators(self):
        env = {}
        source = 'items = {1}; count = {2}\nresult = (items | count)\np = 2\n(p + 1)\n'
        exec(compile_source(source), env)  # noqa: S102
        self.assertEqual(env['result'], {1, 2})

    def test_multiline_statement_positions_and_cli(self):
        source = 'def f(rows):\n    value = (rows\n    ):m _\n    raise RuntimeError("boom")\nf([1])\n'
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            script = (Path(tmp) / 'trace.ag').resolve()
            script.write_text(source, encoding='utf-8')
            result = subprocess.run([sys.executable, '-m', 'agentlang', 'run', str(script)], cwd=root,
                                    env=dict(os.environ, PYTHONPATH=str(root)), capture_output=True,
                                    text=True, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'File "{script}", line 4, in f', result.stderr)
        self.assertIn('raise RuntimeError("boom")', result.stderr)
        emitted = compile_source(source)
        self.assertIn('    raise RuntimeError("boom")', emitted.splitlines())
        # Padding must not move a semicolon-delimited statement or discard its comment.
        src = 'result = (\n    [1, 2]\n):l:l; marker = result  # keep'
        for program, env in (prepare_run(src, 'sample.ag'), (compile_source(src), {})):
            exec(program, env)  # noqa: S102
            self.assertEqual(env['marker'], [1, 2])


if __name__ == '__main__':
    unittest.main()
