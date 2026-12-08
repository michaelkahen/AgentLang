"""Command line entry point for the AgentLang prototype."""

import os
import sys
from types import ModuleType


def _source_filename(source):
    try:
        return os.path.realpath(source, strict=True)
    except OSError:
        # Retain pathlib's version-specific diagnostics without charging for it
        # on an ordinary launch.
        from pathlib import Path

        return str(Path(source).resolve())


def _run_script(source, arguments):
    from .compiler import prepare_run

    try:
        filename = _source_filename(source)
        with open(filename, encoding="utf-8") as stream:
            code, helpers = prepare_run(stream.read(), filename)
    except (OSError, SyntaxError) as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from None

    sys.argv = [filename, *arguments]
    sys.path[0] = os.path.dirname(filename)
    script = ModuleType("__main__")
    script.__file__ = filename
    sys.modules["__main__"] = script
    script.__dict__.update(helpers)
    exec(code, script.__dict__)  # noqa: S102 - the CLI deliberately runs the requested script.


def _compile_script(source, target, *, parser_error=None):
    from .compiler import compile_source

    try:
        filename = _source_filename(source)
        with open(filename, encoding="utf-8") as stream:
            output = compile_source(stream.read(), filename)
        # Validate the assembled prelude with the original module before writing.
        # pi-lens-ignore: no-compile-call
        compile(output, filename, "exec", dont_inherit=True)
        if target is None:
            sys.stdout.write(output)
        elif os.path.realpath(target) == filename or (os.path.exists(target) and os.path.samefile(target, filename)):
            message = "choose an output path different from the source"
            if parser_error is not None:
                parser_error(message)
            print(f"{os.path.basename(sys.argv[0])}: error: {message}", file=sys.stderr)
            raise SystemExit(2)
        else:
            with open(target, "w", encoding="utf-8") as stream:
                stream.write(output)
    except (OSError, SyntaxError) as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from None


def main():
    argv = sys.argv[1:]
    # After an ordinary run filename all remaining tokens are script arguments.
    # Let argparse handle its option separator, dash-prefixed paths and help.
    if len(argv) >= 2 and not argv[1].startswith("-") and "--" not in argv:
        if argv[0] == "run":
            return _run_script(argv[1], argv[2:])
        if argv[0] == "compile":
            if len(argv) == 2:
                return _compile_script(argv[1], None)
            if len(argv) == 4 and argv[2] in {"-o", "--output"} and not argv[3].startswith("-"):
                return _compile_script(argv[1], argv[3])

    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Compile or run compact Python pipelines")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("compile", help="emit standalone Python (stdout by default)")
    build.add_argument("source", type=Path)
    build.add_argument("-o", "--output", type=Path)
    run = commands.add_parser("run", help="compile and execute a source file")
    run.add_argument("source", type=Path)
    run.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command == "run":
        return _run_script(args.source, args.args)

    return _compile_script(args.source, args.output, parser_error=parser.error)


if __name__ == "__main__":
    main()
