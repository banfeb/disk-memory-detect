# DMD · 磁盘空间变化分析

[English](README.md) · [增量监听与 NTFS USN Journal 评估](docs/incremental.md)

DMD 扫描指定目录，记录文件大小快照，找出两次扫描之间增长最多的目录和文件。命令行和 Windows 桌面界面共用统计逻辑。历史快照仅保存在本地，包含完整路径，请妥善保管。

## Windows 双击启动

打开[最新版下载页](https://github.com/banfeb/disk-memory-detect/releases/latest)，在 **Assets** 中下载 `DMD-v版本号-Windows-x64.exe`，放到可写目录后双击启动，无需安装 Python。旁边的 `.sha256` 文件可用于校验下载。

也可以将一个文件夹拖到程序图标上预选目录。点击「开始扫描」后才会读取该目录中的文件。

桌面版使用 EXE 旁边的 `history` 目录。升级时将新版放在原目录即可沿用历史。从快捷方式启动时位置不变。若要移到其他位置并保留历史，请将程序和 `history` 一起复制到可写目录。项目的 `.venv\Scripts\dmd.exe` 仍是命令行入口。

## 从源码安装和第一次使用

推荐 Windows 和 Python 3.11，最低 Python 3.10。依赖为 psutil、mmh3、tabulate。桌面界面需要 Python 自带的 Tk。已有虚拟环境时跳过创建步骤。

```powershell
git clone https://github.com/banfeb/disk-memory-detect.git
cd disk-memory-detect
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\dmd.exe --version
.\.venv\Scripts\dmd.exe gui
```

在界面中选择目录，点击「开始扫描」。首次扫描仅估算最近 7 天创建且仍存在的文件总大小。工作一段时间后再次扫描，就能看到真实的快照差值。打开界面本身不会开始扫描。

- **增长排行** 展开目录可查看主要增长文件。若需要识别移动，连续两次扫描都要勾选「识别移动」。
- **占用分布** 在目录树或矩形树图中逐层进入目录。每层目录树最多列出最大的 250 项，矩形图最多单独展示 48 项，其余面积合并显示。
- **历史趋势** 点击折线点查看对应记录，选择起点和终点可对比任意两份快照。折线按扫描顺序等距排列。也可以单独查看旧快照的目录结构。

![DMD](./assets/dmd.png)

## 命令行

以下示例仅扫描仓库下的 `dmd` 源码目录。可将目标换为自己的目录或盘符。无需激活虚拟环境，执行 `python -m dmd` 也可使用相同的命令。

```powershell
$dmd = ".\.venv\Scripts\dmd.exe"
& $dmd run .\dmd --topn 5 --minsize 0 --lookback_days 7
& $dmd run .\dmd --topn 10 --files 5 --summary
& $dmd history .\dmd
& $dmd compare .\dmd
& $dmd compare .\dmd --days 7 --summary
& $dmd compare .\dmd --from 2026-12-01 --to 2026-12-27
& $dmd watch .\dmd --interval 5 --reconcile 3600 --identify-moves
& $dmd gui .\dmd
```

| 命令 | 行为 |
|---|---|
| `run` | 以最近的有效历史为基准，扫描并保存新快照。没有基准时显示近期新增估算 |
| `history` | 按时间顺序列出已有快照，可附加日期范围 |
| `compare` | 离线对比，不扫描、不写快照。默认比较最近两份 |
| `watch` | 首次完整扫描指定范围，随后监听变化。按 Ctrl+C 退出 |
| `gui [目录]` | 打开桌面界面，预填目录时只读取历史索引 |

| 参数 | 含义 |
|---|---|
| `--history-dir PATH` | 所有命令通用。默认使用当前工作目录下的 `history`，建议固定到同一位置 |
| `--topn N` | 最多展示 N 个目录，默认 3 |
| `--minsize N` | 直属净增长至少 N 字节，默认 0。无变化的目录不上榜 |
| `--files N` | 每个目录最多列出 N 个主要增长文件，默认 3，传 0 隐藏 |
| `--summary` | 额外汇总各一级分支的正向增长，跳过只有一条增长路径的中间目录 |
| `--lookback_days N` | 也可写为 `--lookback-days`，仅影响首次扫描，默认 7 天 |
| `--identify-moves` | 为普通文件保存卷和文件标识，Windows 会增加元数据查询开销。两次均启用才可匹配 |
| `--from`、`--to` | 接受 `history` 中的快照文件名，或本地 ISO 日期时间。含边界，结束日期覆盖全天 |
| `--days N` | 从筛选后的最新快照时间向前回溯 N 天，不能和 `--from` 同时使用 |
| `--interval N` | 监听合并事件的时间窗口或轮询间隔，单位秒，默认 5 |
| `--reconcile N` | 监听期间的完整校验间隔，单位秒，默认 3600 |

指定 `--from` 或 `--days` 时，`compare` 比较范围内最早和最晚的快照。只指定 `--to` 时比较截至该时间最近的两份。范围内必须至少有两份有效快照，DMD 不会推算未扫描时刻的状态。

## 如何理解结果

文件的正向差额计入增长，负向差额的绝对值计入释放。两者相减得到净变化。文件只归入直接父目录一次，整棵子树始终参与比较，最后才按直属净增长筛选和排名。

例如，`A/B` 增长 100 MiB，`A/C` 释放 110 MiB。即使 A 总计减少 10 MiB，B 仍会出现在增长榜中。若一个目录直属文件有增有减，榜单使用该目录的净值。需要查看分散增长时，可加 `--summary`。汇总按正向增长排名，每个一级分支定位到增长文件的最深公共目录，根目录直属文件独立计算。汇总和明细描述同一批变化，不能相加。

- 文件大小按路径统计逻辑字节数。硬链接、稀疏文件、压缩文件和卷元数据可能导致它与磁盘实际占用不同。文件夹扫描同时展示所在卷变化，卷上其他目录也会影响这一数字。
- 默认按路径比较。同卷移动只有在文件标识能唯一匹配时才合并为一次移动，大小变化归给新目录。多硬链接、跨卷移动和缺失标识会回退到路径比较。
- 默认跳过符号链接、目录联接和本次历史目录。遇到不可访问或扫描途中消失的条目，会记录异常，并在对比时跳过不可靠的变化。目录枚举期间的快照有时间跨度。
- Windows 优先使用系统目录通知。通知丢失或定期校验时重扫指定范围，监听不可用时退回轮询。每次重新启动监听会重新建立基线。每批确认有变化后都保存一份完整压缩快照，长时间监听请留意历史目录大小。
- 新快照保留 0.1.x 的根路径和嵌套 JSON 树结构，增加卷统计、可选文件 ID 和错误标记。旧快照可能包含新版跳过的链接，升级后首次对比需留意提示。读取旧相对路径时应从原来的工作目录运行。最新快照损坏时，`run` 会尝试较早记录。程序不会自动删除历史。

## 构建 Windows 双击版

仓库仅跟踪源码。安装项目后，关闭正在运行的桌面版，在仓库根目录运行以下命令。构建工具只在打包时使用，成功后会更新根目录的 `DMD.exe`。源码改变后需要重新构建才能在双击版中生效。

```powershell
.\.venv\Scripts\python.exe -m pip install "pyinstaller>=6.14,<7" Pillow
.\.venv\Scripts\python.exe tools\build_windows.py
```

## 发布 Windows 版

将版本标签打在包含[发布工作流](.github/workflows/release.yml)的目标提交上。以 `v0.5.1` 为例，确认当前提交是要发布的版本后执行以下命令。

```powershell
git tag -a v0.5.1 -m "DMD v0.5.1"
git push origin v0.5.1
```

推送 `v数字.数字.数字` 标签时，GitHub Actions 会在 Windows x64 上运行测试、打包 EXE 并计算 SHA-256。校验通过后，工作流为该标签创建 GitHub Release，附上 EXE 和校验文件。普通分支推送不会触发发布。若只想试打包，打开 [Windows release](https://github.com/banfeb/disk-memory-detect/actions/workflows/release.yml)，在 `main` 上选择 **Run workflow**，可从运行记录下载预览包。

## 本地验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
.\.venv\Scripts\python.exe -m benchmarks.benchmark
```

测试使用小型临时目录和模拟快照。基准只创建 256 个微型文件，用内存树测量 1,000 和 4,000 个同级文件的对比时间及压缩写入分配峰值。不同磁盘、目录层次和文件数量下的实际表现会有差异。
