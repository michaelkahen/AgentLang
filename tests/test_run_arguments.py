import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class RunArgumentsTests(unittest.TestCase):
    def test_source_path_and_arguments_in_both_dispatch_paths(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            cwd = Path(folder).resolve()
            cases = [
                ("normal.ag", ["normal.ag", "-h", "--json"], ["-h", "--json"]),
                ("normal.ag", ["normal.ag", "--", "-x"], ["-x"]),
                ("normal.ag", ["normal.ag", "start", "--", "end"], ["start", "--", "end"]),
                ("-dash.ag", ["--", "-dash.ag", "--", "-x"], ["--", "-x"]),
            ]
            for name, argv, expected in cases:
                with self.subTest(argv=argv):
                    path = cwd / name
                    path.write_text("import sys\nj [__file__, sys.path[0], sys.argv]\n")
                    call = subprocess.run(
                        [sys.executable, "-m", "agentlang", "run", *argv], cwd=cwd,
                        env=dict(os.environ, PYTHONPATH=str(root)), capture_output=True, check=True,
                    )
                    self.assertEqual(json.loads(call.stdout), [str(path), str(cwd), [str(path), *expected]])

    def test_run_uses_real_source_directory_through_a_symlink(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            cwd = Path(folder).resolve()
            scripts = cwd / "scripts"
            scripts.mkdir()
            path = scripts / "original.ag"
            path.write_text("from sibling import value\nj [__file__, value]\n")
            (scripts / "sibling.py").write_text("value = 8\n")
            link = cwd / "launch.ag"
            try:
                link.symlink_to(path)
            except OSError as exc:
                self.skipTest(f"symlinks unavailable: {exc}")
            call = subprocess.run(
                [sys.executable, "-m", "agentlang", "run", link.name], cwd=cwd,
                env=dict(os.environ, PYTHONPATH=str(root)), capture_output=True, check=True,
            )
            self.assertEqual(json.loads(call.stdout), [str(path), 8])

    def test_compile_dispatch_and_source_protection(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            cwd = Path(folder)
            source = cwd / 'data.ag'
            original = 'p [1,2]:u\n'
            source.write_text(original, encoding='utf-8')
            cli = [sys.executable, '-m', 'agentlang', 'compile']
            options = {'cwd': cwd, 'env': dict(os.environ, PYTHONPATH=str(root)), 'capture_output': True}
            stdout = subprocess.run([*cli, 'data.ag'], **options, check=True).stdout
            for args in (['data.ag', '-o', 'a.py'], ['--output=b.py', 'data.ag']):
                subprocess.run([*cli, *args], **options, check=True)
            self.assertEqual((cwd / 'a.py').read_bytes(), stdout)
            self.assertEqual((cwd / 'b.py').read_bytes(), stdout)
            os.link(source, cwd / 'same.py')
            for target in ('data.ag', 'same.py'):
                result = subprocess.run([*cli, 'data.ag', '-o', target], **options, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(source.read_text(encoding='utf-8'), original)
            source.write_text('return 1\n', encoding='utf-8')
            self.assertEqual(subprocess.run([*cli, 'data.ag', '-o', 'a.py'], **options, check=False).returncode, 1)
            self.assertEqual((cwd / 'a.py').read_bytes(), stdout)
