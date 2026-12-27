"""Command handlers. Keep all filesystem traversal and comparison in service.py."""
import argparse
from contextlib import closing
import math
import os
import sys
import time

from tabulate import tabulate

from dmd import service
from dmd.cli.types import CLISubcommand


def nonnegative(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("不能为负数")
    return number


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("必须是正整数")
    return number


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("请输入大于 0 的有限秒数")
    return number


def location(parser, optional=False):
    parser.add_argument("dir_path", help="指定扫描根目录", **({"nargs": "?"} if optional else {}))
    parser.add_argument("--history-dir", default="./history", help="历史目录，默认 ./history")


def ranking(parser):
    parser.add_argument("--topn", type=positive, default=3, help="最多展示的目录数，默认 3")
    parser.add_argument("--minsize", type=nonnegative, default=0, help="最小直属净增长字节数")
    parser.add_argument("--files", type=nonnegative, default=3, help="每个目录最多展示的增长文件数，0 隐藏")
    parser.add_argument("--summary", action="store_true", help="另列各分支正增长汇总，自动跳过单一路径")


def scan_options(parser):
    location(parser)
    ranking(parser)
    parser.add_argument("--lookback_days", "--lookback-days", type=nonnegative, default=7,
                        help="仅首次扫描按文件创建时间回溯的天数，默认 7")
    parser.add_argument("--identify-moves", action="store_true",
                        help="记录文件标识以识别同卷移动和重命名，Windows 需要额外读取元数据")


def format_report(report, lookback_days=7):
    snapshot, previous = report.snapshot, report.previous
    parts = [f"扫描目录  {snapshot.root}", f"快照  {os.path.basename(snapshot.path)}",
             f"文件逻辑大小  {snapshot.size:,} B"]
    if previous:
        parts += [f"对比基准  {os.path.basename(previous.path)}",
                  f"增长 {report.growth:,} B    释放 {report.release:,} B    净变化 {report.net:+,} B"]
        if report.disk_delta is not None:
            line = f"所在卷已用空间变化 {report.disk_delta:+,} B"
            _, tail = os.path.splitdrive(os.path.abspath(snapshot.root))
            if tail == os.sep and not report.skipped:
                line += f"    与文件净变化差额 {report.disk_delta - report.net:+,} B"
            else:
                line += "（整卷数据，可能包含扫描范围外的变化）"
            parts.append(line)
    else:
        parts.append(f"首次扫描估算  近 {lookback_days} 天创建且当前仍存在的文件共 {report.growth:,} B")
    if report.moves:
        parts.append(f"识别到 {len(report.moves)} 个移动或重命名文件（最多列出 10 个）")
        parts.extend(f"  {move.old} -> {move.new}" for move in report.moves[:10])
    if report.branches:
        parts.append("分支汇总（正增长，未扣除释放，不与下方明细相加）")
        for group in report.branches:
            label = "（直属文件）" if group.path == snapshot.root else ""
            parts.append(f"  {group.path}{label}    +{group.growth:,} B    {group.folders} 个增长目录")
    if report.rows:
        lines = []
        for row in report.rows:
            lines.append([row.path, f"{row.growth:,}", f"{row.release:,}", f"{row.net:+,}"])
            for item in row.files:
                lines.append([f"  - {os.path.basename(item.path)}", f"{item.delta:+,}", "", ""])
        parts.append(tabulate(lines, headers=["目录及主要增长文件", "增长 (B)", "释放 (B)", "直属净增长 (B)"],
                              disable_numparse=True, colalign=("left", "right", "right", "right")))
    else:
        parts.append("没有达到条件的正增长目录")
    parts.extend(f"注意  {w}" for w in report.warnings)
    return "\n".join(parts)


def scan_kwargs(args):
    return dict(topn=args.topn, minsize=args.minsize, files=args.files,
                lookback_days=args.lookback_days, identities=args.identify_moves, summary=args.summary)


class RunSubCommand(CLISubcommand):
    name = "run"

    @staticmethod
    def cmd(args):
        start = time.perf_counter()
        result = service.scan(args.dir_path, args.history_dir, **scan_kwargs(args))
        print(format_report(result, args.lookback_days))
        print(f"耗时 {time.perf_counter() - start:.2f} 秒")

    def subparser_init(self, subparsers):
        parser = subparsers.add_parser(self.name, help="扫描、对比并保存快照")
        scan_options(parser)
        return parser


class WatchSubCommand(CLISubcommand):
    name = "watch"

    @staticmethod
    def cmd(args):
        print("开始监听，按 Ctrl+C 停止", flush=True)
        stream = service.watch(args.dir_path, args.history_dir, interval=args.interval,
                               reconcile=args.reconcile, **scan_kwargs(args))
        with closing(stream):
            for result in stream:
                print("\n增量更新" if result.mode == "incremental" else "\n完整扫描")
                print(format_report(result, args.lookback_days), flush=True)

    def subparser_init(self, subparsers):
        parser = subparsers.add_parser(self.name, help="监听变动，保存增量更新后的快照")
        scan_options(parser)
        parser.add_argument("--interval", type=seconds, default=5, help="合并事件或回退轮询间隔秒数，默认 5")
        parser.add_argument("--reconcile", type=seconds, default=3600, help="完整校验周期秒数，默认 3600")
        return parser


def _selection(args):
    warnings = []
    items = service.list_history(args.dir_path, args.history_dir, warnings)
    for warning in warnings:
        print(f"注意  {warning}", file=sys.stderr)
    return service.select_history(items, args.start, args.end, args.days)


class HistorySubCommand(CLISubcommand):
    name = "history"
    help = "按时间列出已有快照，不执行扫描"

    @staticmethod
    def cmd(args):
        items = _selection(args)
        if not items:
            print("没有匹配的快照")
            return
        rows = []
        for item in items:
            flags = ("不完整 " if item.incomplete else "") + ("文件 ID" if item.identities else "")
            rows.append([os.path.basename(item.path), f"{item.timestamp:%Y-%m-%d %H:%M:%S}",
                         f"{item.size:,}", f"{item.used:,}" if item.used is not None else "-", flags])
        print(tabulate(rows, headers=["快照文件", "时间", "文件大小 (B)", "所在卷已用 (B)", "标记"]))

    def subparser_init(self, subparsers):
        parser = subparsers.add_parser(self.name, help=self.help)
        location(parser)
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--from", dest="start", help="起始快照文件名或 ISO 日期时间（含）")
        group.add_argument("--days", type=positive, help="相对区间内最新快照回溯的天数")
        parser.add_argument("--to", dest="end", help="结束快照文件名或 ISO 日期时间（含）")
        return parser


class CompareSubCommand(HistorySubCommand):
    name = "compare"
    help = "离线对比区间首尾快照，省略起点时比较最后两次"

    @staticmethod
    def cmd(args):
        items = _selection(args)
        if len(items) < 2:
            raise ValueError("所选区间至少需要两个快照，请用 dmd history 查看")
        first = items[0] if args.start or args.days else items[-2]
        result = service.compare(first, items[-1], topn=args.topn, minsize=args.minsize,
                                 files=args.files, summary=args.summary)
        print(format_report(result))

    def subparser_init(self, subparsers):
        parser = super().subparser_init(subparsers)
        ranking(parser)
        return parser


class GuiSubCommand(CLISubcommand):
    name = "gui"

    @staticmethod
    def cmd(args):
        try:
            from dmd.ui.app import launch
        except ImportError as exc:
            raise ValueError(f"图形界面需要带 Tk 的 Python ({exc})") from exc
        launch(args.dir_path, args.history_dir)

    def subparser_init(self, subparsers):
        parser = subparsers.add_parser(self.name, help="打开桌面界面，手动开始扫描")
        location(parser, optional=True)
        return parser


def cmd_init():
    return [RunSubCommand(), HistorySubCommand(), CompareSubCommand(), WatchSubCommand(), GuiSubCommand()]
