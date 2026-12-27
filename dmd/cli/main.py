import argparse
import sys

from dmd.cli.run import cmd_init
from dmd.scanner import ScanCancelled


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dmd", description="DMD 磁盘空间变化分析")
    subparsers = parser.add_subparsers(dest="subcommand")
    for cmd in cmd_init():
        cmd.subparser_init(subparsers).set_defaults(command=cmd)
    args = parser.parse_args(argv)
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
