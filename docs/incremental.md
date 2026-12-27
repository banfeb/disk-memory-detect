# DMD 增量监听

建议先监听一个较小的项目目录。目录越大，每次保存完整快照所需的时间和内存也越多。停止监听后再次启动会重新读取指定范围。

## 运行方式

Windows 使用系统自带的 [ReadDirectoryChangesW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-readdirectorychangesw) 监听整个目标目录树。无需额外的监控服务。订阅先于首次完整扫描建立，扫描和保存快照期间发生的变化也会进入系统通知队列。

- 启动时扫描一次指定目录，得到当前基线。
- 首次收到事件后，在 `interval` 秒内合并重复通知。默认值为 5 秒。普通文件写入只读取受影响文件的元数据，新增或改名的目录重新扫描对应子树。对受影响的父目录重新计算总大小，原快照与新快照共享无变化的子树。
- 同一轮编辑中的多次写入合并到同一份快照。已排除的路径及其后代不会加入分析。若路径、大小、创建时间、文件标识和可读状态都不变，事件不会单独产生记录。
- 每隔 `reconcile` 秒重新校验目标目录，默认值为 3600 秒。可用 Ctrl+C 停止。Windows 上 DMD 会取消未完成的 I/O，并在操作结束后释放相关句柄。[CancelIoEx](https://learn.microsoft.com/en-us/windows/win32/api/ioapiset/nf-ioapiset-cancelioex)
- 原生通知不可用或运行于其它系统时，DMD 输出警告，改为按 `interval` 秒的间隔完整扫描指定目录。若出现这一警告，建议增加间隔或缩小范围。

如需嵌入 Python 程序，可用 `contextlib.closing` 保证提前退出时释放句柄。下例监听调用者传入的目录，`stop` 为 `threading.Event`，`history` 指向历史目录。调用方可以在收到结果后保存快照。请将生成器返回的树视为只读，避免对共享子树的修改影响后续增量。

```python
from contextlib import closing
from dmd.incremental import watch_trees


def observe(folder, history, stop):
    with closing(watch_trees(folder, exclude=(history,), cancel=stop)) as updates:
        for tree, mode in updates:
            root = next(iter(tree))
            print(mode, tree[root]["size"])
```

## 异常与一致性

| 情况 | 处理 |
|---|---|
| 通知缓冲区溢出、通知不完整或一批超过 8192 条不同路径 | 重新打开监听，重建指定目录的完整快照 |
| 增量刷新中遇到无法读取的路径 | 重新扫描指定目录，扫描器保留不可访问标记 |
| 原生通知接口失败 | 输出警告并切换到轮询 |
| 监听被取消 | 释放句柄，丢弃未完成的扫描 |
| 进程重启 | 重新订阅并扫描，不依赖上次程序退出之后的通知 |
| 符号链接、目录联接、历史目录 | 跳过，防止越界扫描及快照自身触发循环 |

系统通知提供了变化路径。文件系统缓存可能延迟大小通知，短文件名和长文件名也可能混用。监听句柄覆盖目录中的内容，根目录自身的移动或替换可能到重新校验时才发现。DMD 会读取事件处理时的实际状态，无法恢复两次快照之间已经消失的临时文件或每次写入的细节。[Windows 文件变化记录格式](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-file_notify_information)

## NTFS USN Journal 评估

DMD 当前使用进程内目录通知与周期校验。跨会话补读 NTFS 日志可作为后续可选优化。该日志由卷维护，进程停留在后台的时间不影响卷继续记录变化。系统可能合并同类事件，也会裁剪旧记录。通过卷日志无法推导每次写入的字节数，仍需读回受影响对象的最新元数据。[变更日志](https://learn.microsoft.com/en-us/windows/win32/fileio/change-journals) [日志记录和裁剪](https://learn.microsoft.com/en-us/windows/win32/fileio/change-journal-records)

若将来实现跨会话恢复，建议采用以下流程。

1. 只对能够访问现有日志的本地 NTFS 卷启用。微软的卷级日志接口涉及管理员权限，SMB 不支持 `FSCTL_READ_USN_JOURNAL`。保留普通用户直接运行 DMD 的能力，不主动创建、删除或重置系统日志。[日志标识与权限](https://learn.microsoft.com/en-us/windows/win32/fileio/using-the-change-journal-identifier) [读取接口与支持范围](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ni-winioctl-fsctl_read_usn_journal)
2. 在首次完整扫描前读取日志起点。保存卷标识、根目录文件标识、扫描配置、`UsnJournalID` 和已处理到的下一条 USN。基线建立后补读扫描期间发生的变化，避免漏掉提交前的修改。
3. 重启后检查卷、根目录、配置和日志标识。游标必须处于 `max(FirstUsn, LowestValidUsn)` 与 `NextUsn` 之间。日志被裁剪、标识改变、记录未知或权限不足时重建基线。[USN_JOURNAL_DATA_V0](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ns-winioctl-usn_journal_data_v0)
4. 按记录版本和长度解析，维护目录文件标识到父目录的索引。移动、重命名、删除和多硬链接需要结合原索引定位新旧范围。路径无法确定时恢复完整扫描。[日志缓冲区遍历](https://learn.microsoft.com/en-us/windows/win32/fileio/walking-a-buffer-of-change-journal-records) [USN_RECORD_V2](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ns-winioctl-usn_record_v2)
5. 只在新快照安全写入之后推进游标。恢复时若快照与游标不匹配，先重建可验证的基线。
