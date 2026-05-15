# Clear Codex Items

一个用于清理和管理本机 Codex 对话文件的小工具，默认读取：

- 活动对话：`%USERPROFILE%\.codex\sessions`
- 已归档对话：`%USERPROFILE%\.codex\archived_sessions`
- 默认备份目录：`%USERPROFILE%\.codex\conversation_backups`

## 功能

- 查看活动对话和已归档对话。
- 搜索文件名、会话 ID、工作目录和对话预览。
- 将活动对话移动到归档区。
- 将归档对话恢复到活动对话目录。
- 备份选中的对话，或备份当前筛选出来的全部对话。
- 删除选中的对话，删除前会二次确认。
- 打开 Codex 数据目录或选中文件所在目录。

## 启动

双击：

```bat
start_clear_codex_items.bat
```

或者在当前目录运行：

```bat
python codex_cleaner.py
```

## 命令行

列出对话：

```bat
python codex_cleaner.py list
```

按会话 ID 备份：

```bat
python codex_cleaner.py backup 019e2949-79ff-7901-8df5-a0d68ba7786b
```

按会话 ID 归档、恢复、删除：

```bat
python codex_cleaner.py archive <session-id>
python codex_cleaner.py restore <session-id>
python codex_cleaner.py delete <session-id>
```

命令行删除需要输入 `DELETE` 二次确认；自动化场景可加 `--yes`。

## 说明

这个工具只使用 Python 标准库，不需要安装第三方依赖。删除操作会真正删除文件；重要对话建议先备份。
