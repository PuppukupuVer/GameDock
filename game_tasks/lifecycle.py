"""自动队列的进程归属记录与安全清理。

队列在启动每个任务前保存进程快照。任务完成后只结束快照之后新出现、
且路径属于该任务目录的进程，因此不会结束用户原本打开的程序或启动器。
"""
from __future__ import annotations

import ctypes
import locale
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable
from ctypes import wintypes


@dataclass(frozen=True)
class ProcessRecord:
    pid: int
    parent: int
    path: str
    created: int


@dataclass(frozen=True)
class ProcessRule:
    roots: tuple[Path, ...] = ()
    files: tuple[Path, ...] = ()
    patterns: tuple[tuple[Path, re.Pattern[str]], ...] = ()
    primary_names: tuple[str, ...] = ()
    companion_names: tuple[str, ...] = ()
    grace_seconds: float = 0.0

    def matches(self, path: Path) -> bool:
        if any(_same_path(path, file) for file in self.files):
            return True
        if any(_under(path, root) for root in self.roots):
            return True
        return any(_same_path(path.parent, folder) and pattern.fullmatch(path.name)
                   for folder, pattern in self.patterns)


@dataclass
class CleanupResult:
    terminated: list[dict] = field(default_factory=list)
    remaining: list[dict] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.remaining and not self.error


def _normal(path: Path | str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(path))))


def _same_path(left: Path | str, right: Path | str) -> bool:
    return _normal(left) == _normal(right)


def _under(path: Path | str, root: Path | str) -> bool:
    try:
        return os.path.commonpath((_normal(path), _normal(root))) == _normal(root)
    except ValueError:
        return False


def task_rules(name: str) -> list[ProcessRule]:
    """内置任务清单为空；外部任务需显式提供清理规则。"""
    return []


def game_rules(name: str, extra: dict | None = None) -> list[ProcessRule]:
    """按自选程序的启动器精确路径生成清理规则。"""
    custom = (extra or {}).get(name)
    if custom is not None:
        return [ProcessRule(files=(custom.launcher,))]
    return []


class ProcessLifecycle:
    """读取 Windows 进程及其路径、创建时间，并按任务规则清理。"""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    def __init__(self):
        self._kernel = None

    def _api(self):
        if os.name != "nt":
            raise OSError("进程快照仅支持 Windows")
        if self._kernel is not None:
            return self._kernel
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(self.PROCESSENTRY32W)]
        kernel.Process32FirstW.restype = wintypes.BOOL
        kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(self.PROCESSENTRY32W)]
        kernel.Process32NextW.restype = wintypes.BOOL
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel.GetProcessTimes.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME)]
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        self._kernel = kernel
        return kernel

    def snapshot(self) -> dict[int, ProcessRecord]:
        if os.name != "nt":
            return {}
        kernel = self._api()
        handle = kernel.CreateToolhelp32Snapshot(self.TH32CS_SNAPPROCESS, 0)
        if not handle or handle == self.INVALID_HANDLE_VALUE:
            raise ctypes.WinError(ctypes.get_last_error())
        rows: dict[int, ProcessRecord] = {}
        try:
            entry = self.PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            ok = kernel.Process32FirstW(handle, ctypes.byref(entry))
            while ok:
                pid = int(entry.th32ProcessID)
                if pid:
                    row = self._read_process(kernel, pid, int(entry.th32ParentProcessID))
                    if row:
                        rows[pid] = row
                ok = kernel.Process32NextW(handle, ctypes.byref(entry))
        finally:
            kernel.CloseHandle(handle)
        return rows

    def _read_process(self, kernel, pid: int, parent: int) -> ProcessRecord | None:
        handle = kernel.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buffer))
            if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return None
            created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                          ctypes.byref(kernel_time), ctypes.byref(user_time)):
                return None
            ticks = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
            return ProcessRecord(pid, parent, buffer.value, ticks)
        finally:
            kernel.CloseHandle(handle)

    @staticmethod
    def _protected(current: dict[int, ProcessRecord]) -> set[int]:
        protected = {os.getpid()}
        cursor = os.getpid()
        for _ in range(64):
            row = current.get(cursor)
            if not row or not row.parent or row.parent in protected:
                break
            protected.add(row.parent)
            cursor = row.parent
        return protected

    @staticmethod
    def _owned_identities(current: dict[int, ProcessRecord],
                          baseline: dict[int, ProcessRecord],
                          rules: Iterable[ProcessRule], protected: set[int],
                          confirmed: Iterable[tuple[int, int]] = ()) -> dict[tuple[int, int], ProcessRecord]:
        rules = tuple(rules)
        known = set(confirmed)
        fresh: dict[tuple[int, int], ProcessRecord] = {}
        for pid, row in current.items():
            if pid in protected:
                continue
            prior = baseline.get(pid)
            if prior is not None and prior.created == row.created:
                continue
            fresh[(pid, row.created)] = row
        owned = {identity: row for identity, row in fresh.items() if identity in known}
        for identity, row in fresh.items():
            if any(rule.matches(Path(row.path)) for rule in rules):
                owned[identity] = row
        changed = True
        while changed:
            changed = False
            parents = {row.pid: row for row in owned.values()}
            for identity, row in fresh.items():
                if identity in owned or not row.parent:
                    continue
                parent = parents.get(row.parent)
                if parent is not None and parent.created <= row.created:
                    owned[identity] = row
                    changed = True
        return owned

    @staticmethod
    def _owned(current: dict[int, ProcessRecord], baseline: dict[int, ProcessRecord],
               rules: Iterable[ProcessRule], protected: set[int]) -> dict[int, ProcessRecord]:
        owned = ProcessLifecycle._owned_identities(current, baseline, rules, protected)
        return {row.pid: row for row in owned.values()}

    def _discover(self, current: dict[int, ProcessRecord],
                  baseline: dict[int, ProcessRecord], rules: tuple[ProcessRule, ...],
                  confirmed: set[tuple[int, int]]) -> dict[tuple[int, int], ProcessRecord]:
        owned = self._owned_identities(
            current, baseline, rules, self._protected(current), confirmed)
        confirmed.update(owned)
        return owned

    @staticmethod
    def _staged_mains(rows: Iterable[ProcessRecord],
                      rules: Iterable[ProcessRule]) -> tuple[list[ProcessRecord], float]:
        rows = list(rows)
        mains: dict[tuple[int, int], ProcessRecord] = {}
        grace = 0.0
        for rule in rules:
            if not rule.primary_names or not rule.companion_names:
                continue
            primary = {name.casefold() for name in rule.primary_names}
            companion = {name.casefold() for name in rule.companion_names}
            folders: dict[str, list[ProcessRecord]] = {}
            for row in rows:
                path = Path(row.path)
                if rule.matches(path):
                    folders.setdefault(_normal(path.parent), []).append(row)
            for group in folders.values():
                names = [Path(row.path).name.casefold() for row in group]
                if not any(name in primary for name in names):
                    continue
                if not any(name in companion for name in names):
                    continue
                for row in group:
                    if Path(row.path).name.casefold() in primary:
                        mains[(row.pid, row.created)] = row
                grace = max(grace, rule.grace_seconds)
        return sorted(mains.values(), key=lambda row: (row.created, row.pid), reverse=True), grace

    @staticmethod
    def _command_text(value) -> str:
        if isinstance(value, str):
            return " ".join(value.split())
        if not isinstance(value, (bytes, bytearray)):
            return ""
        raw = bytes(value)
        for encoding in ("utf-8-sig", locale.getpreferredencoding(False), "mbcs"):
            try:
                return " ".join(raw.decode(encoding).split())
            except (UnicodeDecodeError, LookupError):
                continue
        return " ".join(raw.decode("utf-8", "replace").split())

    @classmethod
    def _details(cls, *values) -> str:
        return "；".join(dict.fromkeys(part for part in map(cls._command_text, values) if part))

    def _taskkill(self, row: ProcessRecord) -> str:
        label = f"{Path(row.path).name}（PID {row.pid}）"
        try:
            completed = subprocess.run(
                ["taskkill", "/PID", str(row.pid), "/F"],
                capture_output=True, timeout=15,
                creationflags=self.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as exc:
            detail = self._details(exc.stderr, exc.stdout)
            return f"结束 {label} 超时（15 秒）" + (f"：{detail}" if detail else "")
        except OSError as exc:
            return f"结束 {label} 失败：无法运行 taskkill：{exc}"
        code = getattr(completed, "returncode", 0)
        if not isinstance(code, int) or code == 0:
            return ""
        detail = self._details(getattr(completed, "stderr", None),
                               getattr(completed, "stdout", None))
        return f"结束 {label} 失败：taskkill 返回码 {code}" + (f"：{detail}" if detail else "")

    def _terminate_rows(self, rows: Iterable[ProcessRecord],
                        operated: dict[tuple[int, int], ProcessRecord],
                        failed: set[tuple[int, int]], diagnostics: list[str],
                        log: Callable[[str], None] | None) -> None:
        for row in rows:
            identity = (row.pid, row.created)
            operated.setdefault(identity, row)
            if log:
                log(f"尝试结束本轮进程 {Path(row.path).name}（PID {row.pid}）")
            problem = self._taskkill(row)
            if problem:
                failed.add(identity)
                diagnostics.append(problem)
                if log:
                    log(problem)

    @staticmethod
    def _report(row: ProcessRecord) -> dict:
        return {"pid": row.pid, "path": row.path}

    def _cleanup_rules(self, rules: Iterable[ProcessRule],
                       baseline: dict[int, ProcessRecord] | None = None,
                       log: Callable[[str], None] | None = None) -> CleanupResult:
        rules = tuple(rules)
        if not rules:
            return CleanupResult(error="该程序没有可用的进程清理规则")
        baseline = baseline or {}
        result = CleanupResult()
        confirmed: set[tuple[int, int]] = set()
        operated: dict[tuple[int, int], ProcessRecord] = {}
        failed: set[tuple[int, int]] = set()
        diagnostics: list[str] = []
        current: dict[int, ProcessRecord] = {}
        owned: dict[tuple[int, int], ProcessRecord] = {}
        try:
            for attempt in range(3):
                current = self.snapshot()
                owned = self._discover(current, baseline, rules, confirmed)
                if not owned:
                    break
                mains, grace = self._staged_mains(owned.values(), rules)
                if mains:
                    self._terminate_rows(mains, operated, failed, diagnostics, log)
                    if grace:
                        time.sleep(grace)
                    current = self.snapshot()
                    owned = self._discover(current, baseline, rules, confirmed)
                    if not owned:
                        break
                    if self._staged_mains(owned.values(), rules)[0]:
                        continue
                rows = sorted(owned.values(), key=lambda row: (row.created, row.pid), reverse=True)
                self._terminate_rows(rows, operated, failed, diagnostics, log)
                time.sleep(0.35 if attempt == 0 else 0.8)
            current = self.snapshot()
            alive = self._discover(current, baseline, rules, confirmed)
        except Exception as exc:
            result.error = str(exc)
            result.remaining = [self._report(row)
                                for row in sorted(owned.values(), key=lambda row: row.pid)]
            return result
        result.remaining = [self._report(row)
                            for row in sorted(alive.values(), key=lambda row: row.pid)]
        present = {(row.pid, row.created) for row in current.values()}
        remaining_pids = {row.pid for row in alive.values()}
        seen: set[tuple[int, str]] = set()
        for identity, row in sorted(operated.items(), key=lambda item: (item[1].pid, item[1].created)):
            if identity in present:
                if identity in alive and identity not in failed:
                    label = f"{Path(row.path).name}（PID {row.pid}）"
                    diagnostics.append(f"结束 {label} 失败：taskkill 返回码 0，但进程仍存活")
                continue
            report = self._report(row)
            key = (report["pid"], report["path"])
            if row.pid not in remaining_pids and key not in seen:
                seen.add(key)
                result.terminated.append(report)
        if result.remaining:
            leftover = "、".join(
                f"{Path(row['path']).name}（PID {row['pid']}）" for row in result.remaining)
            diagnostics.append("仍残留进程：" + leftover)
            result.error = "；".join(dict.fromkeys(diagnostics))
            if log:
                log("未能结束的进程：" + leftover)
        return result

    def cleanup(self, task: str, baseline: dict[int, ProcessRecord] | None = None,
                log: Callable[[str], None] | None = None) -> CleanupResult:
        return self._cleanup_rules(task_rules(task), baseline, log)

    def cleanup_rules(self, rules: Iterable[ProcessRule],
                      baseline: dict[int, ProcessRecord] | None = None,
                      log: Callable[[str], None] | None = None) -> CleanupResult:
        """按显式规则清理进程；用于用户配置的清单。"""
        return self._cleanup_rules(rules, baseline, log)

    def cleanup_game(self, name: str, extra: dict | None = None,
                     baseline: dict[int, ProcessRecord] | None = None,
                     log: Callable[[str], None] | None = None) -> CleanupResult:
        """结束一款自选程序相关进程。baseline 为空表示手动清理当前全部相关进程。"""
        rules = game_rules(name, extra)
        if not rules and extra:
            from profiles import game_rules as profile_game_rules
            rules = profile_game_rules(extra, name)
        return self._cleanup_rules(rules, baseline, log)
