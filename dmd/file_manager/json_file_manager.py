"""Read 0.1.x gzip snapshots and publish compressed trees without overwriting."""
from dataclasses import dataclass
from datetime import datetime
import gzip
import json
import logging
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import zlib

import mmh3

from dmd.analysis import key, unpack
from dmd.scanner import check_cancel

logger = logging.getLogger(__name__)
_STAMP = r"(?P<date>\d{8}_\d{6})(?:_(?P<us>\d{6}))?"
_NAME = re.compile(r"(?P<prefix>-?\d+)_" + _STAMP + r"\.json(?:\.gz)?")
_INVALID = (OSError, EOFError, ValueError, TypeError, RecursionError, zlib.error)


@dataclass(frozen=True, slots=True)
class Snapshot:
    path: str
    timestamp: datetime
    root: str
    size: int
    used: int | None = None
    free: int | None = None
    total: int | None = None
    identities: bool = False
    incomplete: bool = False


def _open(path):
    return gzip.open(path, "rb") if str(path).endswith(".gz") else open(path, "rb")


def _check_node(node):
    if not isinstance(node, dict) or node.get("type") not in ("file", "folder"):
        raise ValueError("快照节点无效")
    if type(node.get("size")) is not int or node["size"] < 0:
        raise ValueError("快照大小无效")
    if node["type"] == "folder" and not isinstance(node.get("children"), list):
        raise ValueError("缺少目录内容")
    if "file_id" in node and not isinstance(node["file_id"], str):
        raise ValueError("文件标识无效")


def _check_tree(tree, root=None, cancel=None):
    if not isinstance(tree, dict) or len(tree) != 1:
        raise ValueError("快照应包含一个根目录")
    name, node = unpack(tree)
    if not name or (root is not None and key(name) != key(root)):
        raise ValueError("快照根目录不匹配")
    _check_node(node)
    if node["type"] != "folder":
        raise ValueError("快照根节点无效")
    stack = [node["children"]]
    while stack:
        check_cancel(cancel)
        for i, child in enumerate(stack.pop()):
            if i % 2048 == 0:
                check_cancel(cancel)
            if not isinstance(child, dict) or len(child) != 1:
                raise ValueError("子节点无效")
            path, item = unpack(child)
            if not path:
                raise ValueError("子路径为空")
            _check_node(item)
            if item["type"] == "folder":
                stack.append(item["children"])
    return tree


def read_tree(path, root=None, cancel=None):
    check_cancel(cancel)
    try:
        with _open(path) as f:
            tree = json.load(f)
        return _check_tree(tree, root, cancel)
    except _INVALID as exc:
        raise ValueError(f"快照不可用 {os.path.basename(path)} ({exc})") from exc


def write_tree(path, tree, cancel=None):
    """Stream compact JSON to gzip. Bound the extra memory even on wide trees."""
    encode = json.JSONEncoder(ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode
    stack = [iter((tree,))]
    comma = False
    buffer = bytearray()
    with gzip.open(path, "wb", compresslevel=3) as out:
        while stack:
            if len(buffer) >= 65536:
                check_cancel(cancel)
                out.write(buffer)
                buffer.clear()
            child = next(stack[-1], None)
            if child is None:
                stack.pop()
                if stack:
                    buffer.extend(b"]}}")
                    comma = True
                continue
            if comma:
                buffer.append(44)
            name, node = unpack(child)
            if node["type"] == "file":
                buffer.extend(encode(child).encode("ascii"))
                comma = True
            else:
                header = {k: v for k, v in node.items() if k != "children"}
                prefix = encode({name: header})[:-2] + ',"children":['
                buffer.extend(prefix.encode("ascii"))
                stack.append(iter(node["children"]))
                comma = False
        out.write(buffer)
        check_cancel(cancel)


def _publish(directory, prefix, tree, cancel=None):
    directory = os.path.abspath(directory)
    os.makedirs(directory, exist_ok=True)
    with NamedTemporaryFile(dir=directory, prefix=".dmd-", suffix=".tmp", delete=False) as f:
        temp = f.name
    try:
        write_tree(temp, tree, cancel)
        while True:
            check_cancel(cancel)
            stamp = datetime.now()
            target = os.path.join(directory, f"{prefix}_{stamp:%Y%m%d_%H%M%S_%f}.json.gz")
            try:
                if os.name == "nt":
                    os.rename(temp, target)  # never replaces an existing file on Windows
                    temp = None
                else:
                    os.link(temp, target)
                return target, stamp
            except FileExistsError:
                continue
    finally:
        if temp is not None:
            os.unlink(temp)


def _timestamp(match):
    return datetime.strptime(match["date"], "%Y%m%d_%H%M%S").replace(
        microsecond=int(match["us"] or 0))


def _summary(path, timestamp):
    # In both formats the aggregate precedes the large children array.
    with _open(path) as f:
        head = f.read(16384).decode("utf-8", errors="replace")
    cut = re.search(r',\s*"children"\s*:\s*\[', head)
    if cut:
        header = json.loads(head[:cut.start()] + "}}")
        root, node = unpack(header)
        if not isinstance(node, dict) or "type" not in node or "size" not in node:
            root, node = unpack(read_tree(path))
        node["children"] = []
        _check_node(node)
    else:
        root, node = unpack(read_tree(path))
    if node["type"] != "folder":
        raise ValueError("无效快照")
    meta = node.get("_dmd", {})
    if not isinstance(meta, dict):
        raise ValueError("无效快照元数据")
    nums = [meta.get(field) for field in ("used", "free", "total")]
    if any(n is not None and (type(n) is not int or n < 0) for n in nums):
        raise ValueError("无效磁盘统计")
    return Snapshot(str(path), timestamp, root, node["size"], *nums,
                    bool(meta.get("identities")), bool(meta.get("incomplete")))


def snapshots(root, directory, warnings=None):
    """Match the full prefix to the stored root, including old path spellings."""
    directory = Path(directory).absolute()
    if not directory.exists():
        return []
    wanted = key(root)
    result = []
    for path in directory.iterdir():
        match = _NAME.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file():
            continue
        try:
            entry = _summary(path, _timestamp(match))
            if key(entry.root) != wanted:
                continue
            valid = {str(mmh3.hash(p)) for p in (entry.root, wanted)}
            if match["prefix"] not in valid:
                raise ValueError("快照标识与根目录不匹配")
            result.append(entry)
        except _INVALID as exc:
            if warnings is not None:
                warnings.append(f"已忽略异常快照 {path.name} ({exc})")
    return sorted(result, key=lambda entry: (entry.timestamp, entry.path))


def save_snapshot(directory, tree, *, usage, identities, incomplete, cancel=None):
    root, node = unpack(tree)
    meta = {"version": 2, "used": usage.used, "free": usage.free, "total": usage.total,
            "identities": identities, "incomplete": incomplete}
    # Do not mutate the tree shared with the live watcher.
    packed = {root: {**node, "_dmd": meta}}
    path, stamp = _publish(directory, str(mmh3.hash(key(root))), packed, cancel)
    return Snapshot(path, stamp, root, node["size"], usage.used, usage.free,
                    usage.total, identities, incomplete)


class TimesJSONFileManager:
    """Compatibility facade for older callers. Loading never removes any files."""
    def __init__(self, dir_path, prefix="result", suffix="json", save_time_limit=15):
        if not re.fullmatch(r"[\w-]+", str(prefix)) or suffix != "json":
            raise ValueError("无效的快照前缀或扩展名")
        self.dir_path = dir_path
        self.prefix = str(prefix)
        self.suffix = suffix
        self.save_time_limit = save_time_limit

    def save(self, data):
        return _publish(self.dir_path, self.prefix, data)[0]

    def _files(self):
        directory = Path(self.dir_path)
        if not directory.is_dir():
            return
        pattern = re.compile(re.escape(self.prefix) + "_" + _STAMP + r"\.json(?:\.gz)?")
        candidates = []
        for path in directory.iterdir():
            match = pattern.fullmatch(path.name)
            if match and path.is_file() and not path.is_symlink():
                try:
                    candidates.append((_timestamp(match), str(path)))
                except ValueError:
                    continue
        for _, path in sorted(candidates, reverse=True):
            yield path

    def _get_latest_file(self):
        return next(self._files(), None)

    def load(self):
        for path in self._files():
            try:
                return read_tree(path)
            except ValueError as exc:
                logger.warning("%s", exc)
        return None

    def run(self):
        return self.load()
