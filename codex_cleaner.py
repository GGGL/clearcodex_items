from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Literal


try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover - CLI can still work without Tk.
    tk = None
    ttk = None
    filedialog = None
    messagebox = None


Location = Literal["active", "archived"]


@dataclass(frozen=True)
class Conversation:
    location: Location
    path: Path
    session_id: str
    title: str
    preview: str
    cwd: str
    modified: datetime
    size: int


def default_codex_home() -> Path:
    configured = os.environ.get("CODEX_HOME")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".codex"


def active_root(codex_home: Path) -> Path:
    return codex_home / "sessions"


def archive_root(codex_home: Path) -> Path:
    return codex_home / "archived_sessions"


def backup_root(codex_home: Path) -> Path:
    return codex_home / "conversation_backups"


def iter_jsonl_files(root: Path) -> Iterable[Path]:
    if not root.exists():
        return []
    return sorted(root.rglob("*.jsonl"), key=lambda item: item.stat().st_mtime, reverse=True)


def load_preview(path: Path) -> tuple[str, str, str]:
    session_id = ""
    cwd = ""
    preview = ""
    title = path.stem

    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue

                payload = entry.get("payload") or {}
                if entry.get("type") == "session_meta":
                    session_id = str(payload.get("id") or session_id)
                    cwd = str(payload.get("cwd") or cwd)
                    title = readable_title_from_path(path, session_id)
                    continue

                text = extract_text(payload)
                if text and not preview:
                    preview = compact(text, 180)
                    if title == path.stem:
                        title = compact(text, 80)
                if session_id and preview:
                    break
    except OSError:
        pass

    if not session_id:
        session_id = id_from_name(path)
    return session_id, title, preview, cwd


def extract_text(payload: object) -> str:
    if not isinstance(payload, dict):
        return ""
    content = payload.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text") or item.get("input_text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
        return " ".join(parts)
    message = payload.get("message")
    if isinstance(message, dict):
        return extract_text(message)
    if isinstance(message, str):
        return message
    return ""


def compact(text: str, limit: int) -> str:
    value = " ".join(text.split())
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "..."


def id_from_name(path: Path) -> str:
    parts = path.stem.split("-")
    if len(parts) >= 7:
        return "-".join(parts[-5:])
    return path.stem


def readable_title_from_path(path: Path, session_id: str) -> str:
    stem = path.stem
    prefix = "rollout-"
    if stem.startswith(prefix):
        stamp = stem[len(prefix) : len(prefix) + 19]
        return f"{stamp}  {session_id[:8]}"
    return stem


def scan_conversations(codex_home: Path) -> list[Conversation]:
    items: list[Conversation] = []
    for location, root in (("active", active_root(codex_home)), ("archived", archive_root(codex_home))):
        for path in iter_jsonl_files(root):
            stat = path.stat()
            session_id, title, preview, cwd = load_preview(path)
            items.append(
                Conversation(
                    location=location,
                    path=path,
                    session_id=session_id,
                    title=title,
                    preview=preview,
                    cwd=cwd,
                    modified=datetime.fromtimestamp(stat.st_mtime),
                    size=stat.st_size,
                )
            )
    return sorted(items, key=lambda item: item.modified, reverse=True)


def ensure_unique(path: Path) -> Path:
    if not path.exists():
        return path
    suffix = 1
    while True:
        candidate = path.with_name(f"{path.stem}-{suffix}{path.suffix}")
        if not candidate.exists():
            return candidate
        suffix += 1


def destination_for_restore(codex_home: Path, source: Path) -> Path:
    name = source.name
    if name.startswith("rollout-") and len(name) >= 24:
        date_part = name[len("rollout-") : len("rollout-") + 10]
        try:
            year, month, day = date_part.split("-")
            return active_root(codex_home) / year / month / day / name
        except ValueError:
            pass
    today = datetime.now()
    return active_root(codex_home) / f"{today.year:04d}" / f"{today.month:02d}" / f"{today.day:02d}" / name


def archive_conversations(codex_home: Path, conversations: Iterable[Conversation]) -> list[Path]:
    archive_root(codex_home).mkdir(parents=True, exist_ok=True)
    moved: list[Path] = []
    for conversation in conversations:
        if conversation.location != "active" or not conversation.path.exists():
            continue
        destination = ensure_unique(archive_root(codex_home) / conversation.path.name)
        shutil.move(str(conversation.path), str(destination))
        moved.append(destination)
    return moved


def restore_conversations(codex_home: Path, conversations: Iterable[Conversation]) -> list[Path]:
    restored: list[Path] = []
    for conversation in conversations:
        if conversation.location != "archived" or not conversation.path.exists():
            continue
        destination = ensure_unique(destination_for_restore(codex_home, conversation.path))
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(conversation.path), str(destination))
        restored.append(destination)
    return restored


def delete_conversations(conversations: Iterable[Conversation]) -> int:
    deleted = 0
    for conversation in conversations:
        if conversation.path.exists():
            conversation.path.unlink()
            deleted += 1
    return deleted


def backup_conversations(
    codex_home: Path,
    conversations: Iterable[Conversation],
    destination: Path | None = None,
) -> Path:
    selected = [item for item in conversations if item.path.exists()]
    if not selected:
        raise ValueError("No conversations selected for backup.")

    if destination is None:
        backup_root(codex_home).mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        destination = backup_root(codex_home) / f"codex-conversations-{stamp}.zip"
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for conversation in selected:
            base = "archived" if conversation.location == "archived" else "active"
            archive.write(conversation.path, f"{base}/{conversation.path.name}")
    return destination


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size} B"


class CodexCleanerApp:
    def __init__(self, root: tk.Tk, codex_home: Path):
        self.root = root
        self.codex_home = codex_home
        self.items: list[Conversation] = []
        self.filtered: list[Conversation] = []

        root.title("Clear Codex Items")
        root.geometry("1080x680")
        root.minsize(900, 560)

        self.query = tk.StringVar()
        self.show_active = tk.BooleanVar(value=True)
        self.show_archived = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="")

        self.build_ui()
        self.refresh()

    def build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        top = ttk.Frame(outer)
        top.pack(fill=tk.X)

        ttk.Label(top, text="Codex conversations", font=("Segoe UI", 15, "bold")).pack(side=tk.LEFT)
        ttk.Button(top, text="刷新", command=self.refresh).pack(side=tk.RIGHT)
        ttk.Button(top, text="打开 Codex 目录", command=self.open_codex_folder).pack(side=tk.RIGHT, padx=(0, 8))

        filters = ttk.Frame(outer)
        filters.pack(fill=tk.X, pady=(12, 10))
        search = ttk.Entry(filters, textvariable=self.query)
        search.pack(side=tk.LEFT, fill=tk.X, expand=True)
        search.bind("<KeyRelease>", lambda _event: self.apply_filter())
        ttk.Checkbutton(filters, text="活动对话", variable=self.show_active, command=self.apply_filter).pack(side=tk.LEFT, padx=(12, 0))
        ttk.Checkbutton(filters, text="已归档", variable=self.show_archived, command=self.apply_filter).pack(side=tk.LEFT, padx=(8, 0))

        columns = ("state", "modified", "size", "cwd", "preview")
        self.tree = ttk.Treeview(outer, columns=columns, show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="标题 / 会话")
        self.tree.heading("state", text="状态")
        self.tree.heading("modified", text="修改时间")
        self.tree.heading("size", text="大小")
        self.tree.heading("cwd", text="工作目录")
        self.tree.heading("preview", text="预览")
        self.tree.column("#0", width=260, minwidth=180)
        self.tree.column("state", width=90, anchor=tk.CENTER)
        self.tree.column("modified", width=150, anchor=tk.CENTER)
        self.tree.column("size", width=90, anchor=tk.E)
        self.tree.column("cwd", width=220)
        self.tree.column("preview", width=320)
        self.tree.pack(fill=tk.BOTH, expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self.update_status())

        actions = ttk.Frame(outer)
        actions.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(actions, text="归档", command=self.archive_selected).pack(side=tk.LEFT)
        ttk.Button(actions, text="恢复", command=self.restore_selected).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="备份选中", command=self.backup_selected).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="备份当前列表", command=self.backup_visible).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="删除", command=self.delete_selected).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="打开文件目录", command=self.open_selected_folder).pack(side=tk.RIGHT)

        ttk.Label(outer, textvariable=self.status).pack(fill=tk.X, pady=(10, 0))

    def refresh(self) -> None:
        self.items = scan_conversations(self.codex_home)
        self.apply_filter()

    def apply_filter(self) -> None:
        query = self.query.get().strip().lower()
        self.filtered = []
        for item in self.items:
            if item.location == "active" and not self.show_active.get():
                continue
            if item.location == "archived" and not self.show_archived.get():
                continue
            haystack = " ".join(
                [item.title, item.session_id, item.preview, item.cwd, str(item.path)]
            ).lower()
            if query and query not in haystack:
                continue
            self.filtered.append(item)

        self.tree.delete(*self.tree.get_children())
        for index, item in enumerate(self.filtered):
            self.tree.insert(
                "",
                tk.END,
                iid=str(index),
                text=f"{item.title}  ({item.session_id})",
                values=(
                    "活动" if item.location == "active" else "已归档",
                    item.modified.strftime("%Y-%m-%d %H:%M"),
                    format_size(item.size),
                    item.cwd,
                    item.preview,
                ),
            )
        self.update_status()

    def selected_items(self) -> list[Conversation]:
        selected: list[Conversation] = []
        for iid in self.tree.selection():
            try:
                selected.append(self.filtered[int(iid)])
            except (ValueError, IndexError):
                continue
        return selected

    def update_status(self) -> None:
        selected = len(self.tree.selection())
        visible = len(self.filtered)
        active = sum(1 for item in self.items if item.location == "active")
        archived = sum(1 for item in self.items if item.location == "archived")
        self.status.set(
            f"当前显示 {visible} 条，已选中 {selected} 条。活动对话：{active}。已归档：{archived}。Codex 目录：{self.codex_home}"
        )

    def require_selection(self) -> list[Conversation]:
        selected = self.selected_items()
        if not selected:
            messagebox.showinfo("未选择", "请先选择一个或多个对话。")
        return selected

    def archive_selected(self) -> None:
        selected = self.require_selection()
        if not selected:
            return
        moved = archive_conversations(self.codex_home, selected)
        messagebox.showinfo("归档完成", f"已归档 {len(moved)} 个对话。")
        self.refresh()

    def restore_selected(self) -> None:
        selected = self.require_selection()
        if not selected:
            return
        restored = restore_conversations(self.codex_home, selected)
        messagebox.showinfo("恢复完成", f"已恢复 {len(restored)} 个对话。")
        self.refresh()

    def backup_selected(self) -> None:
        selected = self.require_selection()
        if selected:
            self.make_backup(selected)

    def backup_visible(self) -> None:
        if not self.filtered:
            messagebox.showinfo("没有可备份内容", "当前列表里没有可备份的对话。")
            return
        self.make_backup(self.filtered)

    def make_backup(self, items: list[Conversation]) -> None:
        destination = filedialog.asksaveasfilename(
            title="保存备份",
            defaultextension=".zip",
            filetypes=[("Zip 压缩包", "*.zip")],
            initialfile=f"codex-conversations-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip",
        )
        if not destination:
            return
        try:
            backup = backup_conversations(self.codex_home, items, Path(destination))
            messagebox.showinfo("备份完成", f"备份已保存：\n{backup}")
        except Exception as exc:
            messagebox.showerror("备份失败", str(exc))

    def delete_selected(self) -> None:
        selected = self.require_selection()
        if not selected:
            return
        names = "\n".join(item.path.name for item in selected[:8])
        more = "" if len(selected) <= 8 else f"\n...and {len(selected) - 8} more"
        confirmed = messagebox.askyesno(
            "删除对话",
            f"确定删除 {len(selected)} 个对话吗？\n\n{names}{more}\n\n删除后无法撤销，除非你已经提前备份。",
        )
        if not confirmed:
            return
        deleted = delete_conversations(selected)
        messagebox.showinfo("删除完成", f"已删除 {deleted} 个对话。")
        self.refresh()

    def open_codex_folder(self) -> None:
        open_folder(self.codex_home)

    def open_selected_folder(self) -> None:
        selected = self.require_selection()
        if selected:
            open_folder(selected[0].path.parent)


def open_folder(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        import subprocess

        subprocess.run(["open", str(path)], check=False)
    else:
        import subprocess

        subprocess.run(["xdg-open", str(path)], check=False)


def find_by_id(items: Iterable[Conversation], session_id: str) -> list[Conversation]:
    needle = session_id.lower()
    return [item for item in items if needle in item.session_id.lower() or needle in item.path.name.lower()]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manage local Codex conversation files.")
    parser.add_argument("--home", type=Path, default=default_codex_home(), help="Codex home folder.")
    subcommands = parser.add_subparsers(dest="command")

    subcommands.add_parser("list", help="List conversations.")

    for command in ("archive", "restore", "delete", "backup"):
        child = subcommands.add_parser(command, help=f"{command.title()} conversations by session id.")
        child.add_argument("ids", nargs="+", help="Session ids or filename fragments.")
        if command == "delete":
            child.add_argument("--yes", action="store_true", help="Delete without an interactive confirmation.")

    return parser.parse_args()


def main() -> int:
    args = parse_args()
    codex_home = args.home.expanduser()
    items = scan_conversations(codex_home)

    if args.command == "list":
        for item in items:
            print(
                f"{item.location:8} {item.modified:%Y-%m-%d %H:%M} {format_size(item.size):>9} "
                f"{item.session_id} {item.path}"
            )
        return 0

    if args.command:
        selected: list[Conversation] = []
        for session_id in args.ids:
            selected.extend(find_by_id(items, session_id))
        selected = list(dict.fromkeys(selected))
        if not selected:
            print("No matching conversations found.", file=sys.stderr)
            return 1

        if args.command == "archive":
            moved = archive_conversations(codex_home, selected)
            print(f"Archived {len(moved)} conversation(s).")
        elif args.command == "restore":
            restored = restore_conversations(codex_home, selected)
            print(f"Restored {len(restored)} conversation(s).")
        elif args.command == "delete":
            if not args.yes:
                names = "\n".join(str(item.path) for item in selected)
                answer = input(f"Delete {len(selected)} conversation(s)?\n{names}\nType DELETE to confirm: ")
                if answer != "DELETE":
                    print("Delete cancelled.")
                    return 0
            deleted = delete_conversations(selected)
            print(f"Deleted {deleted} conversation(s).")
        elif args.command == "backup":
            backup = backup_conversations(codex_home, selected)
            print(f"Backup saved: {backup}")
        return 0

    if tk is None:
        print("Tkinter is not available. Use the CLI commands instead.", file=sys.stderr)
        return 1

    root = tk.Tk()
    CodexCleanerApp(root, codex_home)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
