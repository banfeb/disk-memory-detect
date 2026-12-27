import argparse
from importlib.metadata import PackageNotFoundError, version
import re
import sys

from dmd.cli.run import cmd_init
from dmd.scanner import ScanCancelled


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dmd", description="DMD 磁盘空间变化分析")
    try:
        installed = version("disk-memory-detect")
    except PackageNotFoundError:
        installed = "source"
    parser.add_argument("--version", action="version", version=f"DMD {installed}")
    subparsers = parser.add_subparsers(dest="subcommand")
    for cmd in cmd_init():
        cmd.subparser_init(subparsers).set_defaults(command=cmd)
    # Old and new filenames can start with a negative signed mmh3 hash.
    # argparse otherwise interprets it as another command-line option.
    tokens = list(sys.argv[1:] if argv is None else argv)
    for i in range(len(tokens) - 2, -1, -1):
        if tokens[i] in ("--from", "--to") and re.match(r"^-\d+_", tokens[i + 1]):
            tokens[i:i + 2] = [tokens[i] + "=" + tokens[i + 1]]
    args = parser.parse_args(tokens)
    if not args.subcommand:
        parser.print_help()
        return 0
    try:
        args.command.validate(args)
        args.command.cmd(args)
    except (OSError, ValueError, OverflowError) as exc:
        print(f"dmd  {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, ScanCancelled):
        print("\n已停止", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
