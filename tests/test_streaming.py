import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentlang import compile_python, compile_source
from agentlang.helpers import csvrows, itercsvrows, iterjsonl


class StreamingTests(unittest.TestCase):
    def test_csv_matches_dictreader_on_large_quoted_and_ragged_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'items.csv'
            tricky = '\n[__import__("unexpected")]雪\\\t'
            with path.open('w', encoding='utf-8', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow([tricky, 'other', tricky])
                for _ in range(4000):
                    writer.writerows([['discarded', 'a,é', 'last\r\nline'], ['short'], [], ['1', '2', '3', '4']])
            with path.open(encoding='utf-8', newline='') as stream:
                expected = [list(row.items()) for row in csv.DictReader(stream)]
            self.assertGreater(path.stat().st_size, 65536)
            self.assertEqual([list(row.items()) for row in csvrows(path)], expected)
            self.assertEqual([list(row.items()) for row in itercsvrows(path)], expected)
            with patch('agentlang.helpers._ag_csv_builder', return_value=None):
                self.assertEqual([list(row.items()) for row in csvrows(path)], expected)

    def test_iterators_open_lazily_and_close_early(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'items'
            for reader, data, first in ((itercsvrows, 'key\nfirst\nsecond\n', {'key': 'first'}),
                                        (iterjsonl, '{"key": "first"}\n{', {'key': 'first'})):
                with self.subTest(reader=reader.__name__):
                    path.write_text(data, encoding='utf-8')
                    with path.open(encoding='utf-8', newline='') as stream, patch('builtins.open', return_value=stream) as op:
                        records = reader(path)
                        op.assert_not_called()
                        self.assertEqual(next(records), first)
                        self.assertFalse(stream.closed)
                        records.close()
                        self.assertTrue(stream.closed)

    def test_jsonl_values_and_bad_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'data.jsonl'
            path.write_bytes('null\r\n{"é":[1]}\nfalse'.encode())
            self.assertEqual(list(iterjsonl(path)), [None, {'é': [1]}, False])
            for invalid in (b'\n', b'{} {}', b'NaN', b'Infinity', b'-Infinity', b'1\r2', b'{'):
                with self.subTest(invalid=invalid):
                    path.write_bytes(b'0\n' + invalid)
                    iterator = iterjsonl(path)
                    self.assertEqual(next(iterator), 0)
                    with self.assertRaisesRegex(ValueError, 'JSON Lines record 2:'):
                        next(iterator)
            path.write_bytes(b'')
            self.assertEqual(list(iterjsonl(path)), [])

    def test_standalone_streaming_and_private_csv_dependency(self):
        with tempfile.TemporaryDirectory() as folder:
            cwd = Path(folder)
            (cwd / 'data.csv').write_text('a,b\n1,2\n', encoding='utf-8')
            (cwd / 'data.jsonl').write_text('{"ok":true}\n', encoding='utf-8')
            source = ('rows = list(itercsvrows("data.csv"))\nitercsvrows = None\n'
                      'wj([csvrows("data.csv") == rows, list(iterjsonl("data.jsonl"))])\n')
            for build in (compile_python, compile_source):
                emitted = build(source)
                result = subprocess.run([sys.executable, '-I', '-c', emitted], cwd=cwd,
                                        capture_output=True, check=True)
                self.assertEqual(result.stdout, b'[true, [{"ok": true}]]\n')
