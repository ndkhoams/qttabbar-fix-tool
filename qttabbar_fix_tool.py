#!/usr/bin/env python3
"""
QTTabBar All-in-One Fix Tool (Windows 11)
----------------------------------------
Fixes and prevents two QTTabBar issues:
1. Control Panel closing all open Explorer windows:
   - Sets Config bit NoFolderVerbs=1, CaptureWindow=1, CaptureWindowByShellExeHook=0
   - Clears HKCU\\Software\\Classes\\Folder\\shell (default)=""
   - Restores QTTabBar verbs under HKCU\\Software\\Classes\\Directory\\shell
     while preserving third-party verbs (e.g. Share with Zalo)
   - Removes NoCapturing key if present (prevents 0xC0000005 crash in control.exe)
2. Top QTTabBar tab bar disappearing:
   - Ensures Explorer SeparateProcess=1
   - Ensures QTTabBar TabBarEnabled=1, BandLayout\\{d2bf...}=1, BottomTabBarEnabled=0,
     TabBarPriority=0, DisableManageBandLayout=0
   - Ensures ShellBrowser {D2BF470E-...} and ITBar7Layout contain QTTabBar DeskBand
   - Checks/starts QT_Explorer_Taskbar.exe monitor
   - Checks/repairs Windhawk service + local@qttabbar-top-bar-fix + explorer-frame-classic
"""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
import winreg


APP_TITLE = "QTTabBar Fix Tool — All-in-One (Control Panel & Top Tab Bar)"
APP_VERSION = "1.0.0"

QTTABBAR_CLSID_UPPER = "{D2BF470E-ED1C-487F-A333-2BD8835EB6CE}"
QTTABBAR_CLSID_LOWER = "{d2bf470e-ed1c-487f-a333-2bd8835eb6ce}"
QTTABBAR_GUID_BYTES = bytes.fromhex("0E47BFD21CED7F48A3332BD8835EB6CE")
QTTABBAR_DROPTARGET_CLSID = "{6d07a5b5-e874-4f60-a3df-2741d9d4384a}"
OPENNEWWINDOW_DELEGATE_CLSID = "{11dbb47c-a525-400b-9e80-a54615a090c0}"

REG_QTTABBAR = r"Software\Quizo\QTTabBar"
REG_QTTABBAR_BANDLAYOUT = r"Software\Quizo\QTTabBar\BandLayout"
REG_FOLDER_SHELL = r"Software\Classes\Folder\shell"
REG_DIR_SHELL = r"Software\Classes\Directory\shell"
REG_EXPLORER_ADV = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
REG_SHELLBROWSER = r"Software\Microsoft\Internet Explorer\Toolbar\ShellBrowser"
REG_WH_MOD_TOPBAR = r"SOFTWARE\Windhawk\Engine\Mods\local@qttabbar-top-bar-fix"
REG_WH_MOD_CLASSIC = r"SOFTWARE\Windhawk\Engine\Mods\explorer-frame-classic"

WH_MOD_SOURCE_PATH = Path(r"C:\ProgramData\Windhawk\ModsSource\local@qttabbar-top-bar-fix.wh.cpp")
WH_MODS_64_DIR = Path(r"C:\ProgramData\Windhawk\Engine\Mods\64")
WINDHAWK_EXE_PATHS = [
    Path(r"C:\Program Files\Windhawk\windhawk.exe"),
    Path(r"C:\Program Files (x86)\Windhawk\windhawk.exe"),
]
QT_TASKBAR_EXE = Path(
    os.environ.get("LOCALAPPDATA", "")
) / r"Programs\WindowsWaza\QTTabBar Fix Tool\QT_Explorer_Taskbar.exe"
QT_TASKBAR_LNK = Path(
    os.environ.get("APPDATA", "")
) / r"Microsoft\Windows\Start Menu\Programs\Startup\WindowsWaza QT Explorer Monitor.lnk"

DIR_SHELL_DEFAULT = (
    "QTTabBar.openInTab, QTTabBar.openNewTab, QTTabBar.openInView, "
    "opennewwindow, QTTabBar.separator"
)

# Verified working 568-byte ITBar7Layout containing QTTabBar CLSID at offset 308.
DEFAULT_ITBAR7_LAYOUT = (
    bytes.fromhex(
        "13000000000000000000000020000000"
        "00000400200000000100000009070000"
        "5E0100000800000000050000"
    )
    + b"\x00" * (308 - 44)
    + QTTABBAR_GUID_BYTES
    + b"\x00" * (568 - 308 - len(QTTABBAR_GUID_BYTES))
)

# Verified Scts BitVectorArray layout for QTTabBar ver 1043 (20 uint32 words = 80 bytes)
SCTS_BITS = {
    "NoFolderVerbs": (16, 0x1, 9, 1),
    "CaptureWindow": (1, 0x1, 20, 1),
    "CaptureWindowByShellExeHook": (14, 0x1, 9, 0),
    "BottomTabBarEnabled": (9, 0x1, 11, 0),
    "TabBarPriority": (18, 0x1, 12, 0),
    "DisableManageBandLayout": (5, 0x1, 16, 0),
}

WINDHAWK_TOP_BAR_SOURCE = r"""// ==WindhawkMod==
// @id              qttabbar-top-bar-fix
// @name            Restore Classic Explorer ITBar / QTTabBar Top Bar
// @description     Enables Feature_62691688 and prevents ShouldHideITBar from hiding classic DeskBand toolbars (QTTabBar, QT Command Bar) in ExplorerFrame.dll on Windows 11 25H2/26H2+
// @version         1.0.0
// @include         explorer.exe
// @architecture    x86-64
// ==/WindhawkMod==

#include <windhawk_utils.h>

using Feature_62691688_IsEnabled_t = bool(WINAPI*)(PVOID pThis);
Feature_62691688_IsEnabled_t Feature_62691688_IsEnabled_Original;
bool WINAPI Feature_62691688_IsEnabled_Hook(PVOID pThis) {
    return true;
}

using ShouldHideITBar_t = bool(WINAPI*)();
ShouldHideITBar_t ShouldHideITBar_Original;
bool WINAPI ShouldHideITBar_Hook() {
    return false;
}

using Shell32_Feature_62691688_IsEnabled_t = bool(WINAPI*)(PVOID pThis);
Shell32_Feature_62691688_IsEnabled_t Shell32_Feature_62691688_IsEnabled_Original;
bool WINAPI Shell32_Feature_62691688_IsEnabled_Hook(PVOID pThis) {
    return true;
}

BOOL Wh_ModInit() {
    Wh_Log(L">");

    HMODULE explorerFrame = LoadLibraryExW(
        L"explorerframe.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!explorerFrame) {
        Wh_Log(L"Failed to load explorerframe.dll");
        return FALSE;
    }

    WindhawkUtils::SYMBOL_HOOK explorerFrameHooks[] = {
        {
            {
                LR"(public: bool __cdecl wil::details::FeatureImpl<struct __WilFeatureTraits_Feature_62691688>::__private_IsEnabled(void))",
                LR"(public: bool __cdecl wil::details::FeatureImpl<struct __WilFeatureTraits_Feature_62691688>::__private_IsEnabled(void) __ptr64)",
            },
            &Feature_62691688_IsEnabled_Original,
            Feature_62691688_IsEnabled_Hook,
            true,
        },
        {
            {LR"(bool __cdecl ShouldHideITBar(void))"},
            &ShouldHideITBar_Original,
            ShouldHideITBar_Hook,
            true,
        },
    };

    if (!WindhawkUtils::HookSymbols(explorerFrame, explorerFrameHooks,
                                    ARRAYSIZE(explorerFrameHooks))) {
        Wh_Log(L"HookSymbols failed for explorerframe.dll");
        return FALSE;
    }

    HMODULE shell32 = GetModuleHandleW(L"shell32.dll");
    if (shell32) {
        WindhawkUtils::SYMBOL_HOOK shell32Hooks[] = {
            {
                {
                    LR"(public: bool __cdecl wil::details::FeatureImpl<struct __WilFeatureTraits_Feature_62691688>::__private_IsEnabled(void))",
                    LR"(public: bool __cdecl wil::details::FeatureImpl<struct __WilFeatureTraits_Feature_62691688>::__private_IsEnabled(void) __ptr64)",
                },
                &Shell32_Feature_62691688_IsEnabled_Original,
                Shell32_Feature_62691688_IsEnabled_Hook,
                true,
            },
        };
        WindhawkUtils::HookSymbols(shell32, shell32Hooks,
                                   ARRAYSIZE(shell32Hooks));
    }

    return TRUE;
}
"""


@dataclass
class CheckItem:
    id: str
    group: str
    title: str
    status: str  # "OK", "WARN", "ERROR"
    detail: str
    needs_admin: bool = False
    fixable: bool = True


@dataclass
class DiagnosticReport:
    is_admin: bool
    items: list[CheckItem] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    @property
    def issue_count(self) -> int:
        return sum(1 for item in self.items if item.status != "OK")

    @property
    def admin_issue_count(self) -> int:
        return sum(1 for item in self.items if item.status != "OK" and item.needs_admin)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _open_key_read(root: int, subkey: str, wow64_64: bool = False):
    access = winreg.KEY_READ | (winreg.KEY_WOW64_64KEY if wow64_64 else 0)
    return winreg.OpenKey(root, subkey, 0, access)


def _reg_query_value(root: int, subkey: str, name: str, wow64_64: bool = False):
    try:
        with _open_key_read(root, subkey, wow64_64) as key:
            val, reg_type = winreg.QueryValueEx(key, name)
            return val, reg_type
    except FileNotFoundError:
        return None, None
    except OSError:
        return None, None


def _reg_key_exists(root: int, subkey: str, wow64_64: bool = False) -> bool:
    try:
        with _open_key_read(root, subkey, wow64_64):
            return True
    except OSError:
        return False


def _reg_set_value(root: int, subkey: str, name: str, reg_type: int, value, wow64_64: bool = False) -> None:
    access = winreg.KEY_SET_VALUE | winreg.KEY_CREATE_SUB_KEY | (winreg.KEY_WOW64_64KEY if wow64_64 else 0)
    with winreg.CreateKeyEx(root, subkey, 0, access) as key:
        winreg.SetValueEx(key, name, 0, reg_type, value)


def _reg_delete_value(root: int, subkey: str, name: str, wow64_64: bool = False) -> bool:
    access = winreg.KEY_SET_VALUE | (winreg.KEY_WOW64_64KEY if wow64_64 else 0)
    try:
        with winreg.OpenKey(root, subkey, 0, access) as key:
            winreg.DeleteValue(key, name)
            return True
    except FileNotFoundError:
        return False


def _reg_delete_tree(root: int, subkey: str, wow64_64: bool = False) -> bool:
    access = winreg.KEY_READ | winreg.KEY_WRITE | (winreg.KEY_WOW64_64KEY if wow64_64 else 0)
    try:
        with winreg.OpenKey(root, subkey, 0, access) as key:
            while True:
                try:
                    child = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _reg_delete_tree(root, f"{subkey}\\{child}", wow64_64)
        winreg.DeleteKeyEx(root, subkey, winreg.KEY_WOW64_64KEY if wow64_64 else 0, 0)
        return True
    except FileNotFoundError:
        return False


def _read_config_words() -> list[int] | None:
    raw, reg_type = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "Config")
    if raw is None or reg_type != winreg.REG_BINARY or len(raw) < 80:
        return None
    words = list(struct.unpack("<20I", raw[:80]))
    return words


def _get_scts_bit(words: list[int], name: str) -> int:
    idx, mask, offset, _ = SCTS_BITS[name]
    return (words[idx] >> offset) & mask


def _set_scts_bit(words: list[int], name: str, value: int) -> None:
    idx, mask, offset, _ = SCTS_BITS[name]
    words[idx] = (words[idx] & ~(mask << offset)) | ((value & mask) << offset)


def _write_config_words(words: list[int]) -> None:
    raw, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "Config")
    tail = raw[80:] if raw and len(raw) > 80 else b""
    payload = struct.pack("<20I", *words) + tail
    _reg_set_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "Config", winreg.REG_BINARY, payload)


def _is_process_running(exe_name: str) -> bool:
    try:
        res = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/NH"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5,
        )
        return exe_name.lower() in res.stdout.lower()
    except Exception:
        return False


def _get_windhawk_service_state() -> tuple[str, str]:
    """Returns (state, start_type) like ('RUNNING', 'AUTO_START') or ('MISSING', '')."""
    try:
        q = subprocess.run(
            ["sc", "query", "Windhawk"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5,
        )
        if q.returncode != 0:
            return "MISSING", ""
        state = "UNKNOWN"
        for line in q.stdout.splitlines():
            if "STATE" in line:
                parts = line.split()
                state = parts[-1] if parts else "UNKNOWN"
                break
        qc = subprocess.run(
            ["sc", "qc", "Windhawk"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5,
        )
        start_type = "UNKNOWN"
        for line in qc.stdout.splitlines():
            if "START_TYPE" in line:
                parts = line.split()
                start_type = parts[-1] if parts else "UNKNOWN"
                break
        return state, start_type
    except Exception:
        return "ERROR", ""


def _dir_verbs_ok() -> tuple[bool, list[str]]:
    issues: list[str] = []
    default_val, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_DIR_SHELL, "")
    if (default_val or "").strip() != DIR_SHELL_DEFAULT:
        issues.append(f"Directory\\shell (Default)='{default_val}'")

    required_verbs = [
        "QTTabBar.openInTab",
        "QTTabBar.openNewTab",
        "QTTabBar.openInView",
        "opennewwindow",
        "QTTabBar.openNewWindow",
        "QTTabBar.separator",
    ]
    for verb in required_verbs:
        subkey = f"{REG_DIR_SHELL}\\{verb}"
        if not _reg_key_exists(winreg.HKEY_CURRENT_USER, subkey):
            issues.append(f"Thiếu {verb}")
            continue
        if verb != "QTTabBar.separator":
            clsid, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, f"{subkey}\\DropTarget", "CLSID")
            if (clsid or "").lower() != QTTABBAR_DROPTARGET_CLSID:
                issues.append(f"{verb}\\DropTarget sai ({clsid})")
    if _reg_key_exists(winreg.HKEY_CURRENT_USER, f"{REG_DIR_SHELL}\\QTTabBar.openInTab\\QTTabBar.openInTab"):
        issues.append("Có subkey lồng thừa QTTabBar.openInTab\\QTTabBar.openInTab")
    return len(issues) == 0, issues


def run_diagnostics() -> DiagnosticReport:
    report = DiagnosticReport(is_admin=is_admin())
    words = _read_config_words()

    # === Group 1: Control Panel Explorer Closing Fix ===
    if words is None:
        report.items.append(
            CheckItem(
                id="qt_config_blob",
                group="Lỗi Control Panel tắt cửa sổ Explorer",
                title="QTTabBar Config (NoFolderVerbs / CaptureWindow)",
                status="ERROR",
                detail="Không đọc được HKCU\\Software\\Quizo\\QTTabBar\\Config (chưa cài hoặc bị xóa).",
                fixable=False,
            )
        )
    else:
        nfv = _get_scts_bit(words, "NoFolderVerbs")
        cw = _get_scts_bit(words, "CaptureWindow")
        cws = _get_scts_bit(words, "CaptureWindowByShellExeHook")
        if nfv == 1 and cw == 1 and cws == 0:
            report.items.append(
                CheckItem(
                    id="qt_config_cp",
                    group="Lỗi Control Panel tắt cửa sổ Explorer",
                    title="QTTabBar Config: NoFolderVerbs & CaptureWindow",
                    status="OK",
                    detail="NoFolderVerbs=1, CaptureWindow=1, CaptureWindowByShellExeHook=0",
                )
            )
        else:
            report.items.append(
                CheckItem(
                    id="qt_config_cp",
                    group="Lỗi Control Panel tắt cửa sổ Explorer",
                    title="QTTabBar Config: NoFolderVerbs & CaptureWindow",
                    status="ERROR",
                    detail=(
                        f"NoFolderVerbs={nfv} (cần 1), CaptureWindow={cw} (cần 1), "
                        f"CaptureWindowByShellExeHook={cws} (cần 0)"
                    ),
                )
            )

    folder_def, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_FOLDER_SHELL, "")
    if folder_def is None or folder_def == "":
        report.items.append(
            CheckItem(
                id="folder_shell_default",
                group="Lỗi Control Panel tắt cửa sổ Explorer",
                title="Folder\\shell (Default) không hijack Control Panel",
                status="OK",
                detail="HKCU\\Software\\Classes\\Folder\\shell (Default) đang trống.",
            )
        )
    else:
        report.items.append(
            CheckItem(
                id="folder_shell_default",
                group="Lỗi Control Panel tắt cửa sổ Explorer",
                title="Folder\\shell (Default) đang chứa verb QTTabBar",
                status="ERROR",
                detail=f"Giá trị hiện tại: '{folder_def}' -> sẽ làm Control Panel đóng cửa sổ Explorer!",
            )
        )

    dir_ok, dir_issues = _dir_verbs_ok()
    report.items.append(
        CheckItem(
            id="dir_shell_verbs",
            group="Lỗi Control Panel tắt cửa sổ Explorer",
            title="Directory\\shell verbs mở folder vào Tab",
            status="OK" if dir_ok else "WARN",
            detail=(
                "Đủ QTTabBar verbs cho thư mục (giữ nguyên menu bên thứ 3)."
                if dir_ok
                else "; ".join(dir_issues)
            ),
        )
    )

    nocap, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "NoCapturing")
    if nocap is None:
        report.items.append(
            CheckItem(
                id="nocapturing",
                group="Lỗi Control Panel tắt cửa sổ Explorer",
                title="Không dùng NoCapturing (tránh crash control.exe)",
                status="OK",
                detail="Không có khóa NoCapturing gây AccessViolation 0xC0000005.",
            )
        )
    else:
        report.items.append(
            CheckItem(
                id="nocapturing",
                group="Lỗi Control Panel tắt cửa sổ Explorer",
                title="Phát hiện NoCapturing gây crash control.exe",
                status="ERROR",
                detail=f"NoCapturing='{nocap}' cần xóa để tránh crash trong WindowCaptureManager.IsExcluded.",
            )
        )

    # === Group 2: Top Tab Bar Missing Fix ===
    sep_proc, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_EXPLORER_ADV, "SeparateProcess")
    report.items.append(
        CheckItem(
            id="separate_process",
            group="Lỗi mất thanh Tab QTTabBar phía trên",
            title="Explorer SeparateProcess = 1",
            status="OK" if sep_proc == 1 else "ERROR",
            detail=(
                "SeparateProcess = 1"
                if sep_proc == 1
                else f"SeparateProcess = {sep_proc} (cần 1 để hiện QTTabBar trên Windows 11)."
            ),
        )
    )

    tab_enabled, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "TabBarEnabled")
    band_val, _ = _reg_query_value(
        winreg.HKEY_CURRENT_USER, REG_QTTABBAR_BANDLAYOUT, QTTABBAR_CLSID_LOWER
    )
    if words is not None:
        btm = _get_scts_bit(words, "BottomTabBarEnabled")
        prio = _get_scts_bit(words, "TabBarPriority")
        dis_band = _get_scts_bit(words, "DisableManageBandLayout")
        tb_ok = tab_enabled == 1 and band_val == 1 and btm == 0 and prio == 0 and dis_band == 0
        tb_detail = (
            f"TabBarEnabled={tab_enabled}, BandLayout={band_val}, "
            f"BottomTabBarEnabled={btm}, TabBarPriority={prio}, DisableManageBandLayout={dis_band}"
        )
    else:
        tb_ok = tab_enabled == 1 and band_val == 1
        tb_detail = f"TabBarEnabled={tab_enabled}, BandLayout={band_val}"
    report.items.append(
        CheckItem(
            id="qt_topbar_cfg",
            group="Lỗi mất thanh Tab QTTabBar phía trên",
            title="Cấu hình QTTabBar Top Tab Bar & BandLayout",
            status="OK" if tb_ok else "ERROR",
            detail=tb_detail,
        )
    )

    sb_guid, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_SHELLBROWSER, QTTABBAR_CLSID_UPPER)
    sb_layout, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_SHELLBROWSER, "ITBar7Layout")
    sb_ok = (
        isinstance(sb_guid, bytes)
        and sb_guid == QTTABBAR_GUID_BYTES
        and isinstance(sb_layout, bytes)
        and QTTABBAR_GUID_BYTES in sb_layout
    )
    report.items.append(
        CheckItem(
            id="shellbrowser_itbar",
            group="Lỗi mất thanh Tab QTTabBar phía trên",
            title="ShellBrowser ITBar7Layout chứa QTTabBar",
            status="OK" if sb_ok else "ERROR",
            detail=(
                "ShellBrowser GUID & ITBar7Layout hợp lệ."
                if sb_ok
                else "Thiếu đăng ký QTTabBar trong ShellBrowser\\ITBar7Layout."
            ),
        )
    )

    if QT_TASKBAR_EXE.exists():
        running = _is_process_running("QT_Explorer_Taskbar.exe")
        report.items.append(
            CheckItem(
                id="qt_taskbar_mon",
                group="Lỗi mất thanh Tab QTTabBar phía trên",
                title="QT_Explorer_Taskbar Monitor",
                status="OK" if running else "WARN",
                detail=(
                    "QT_Explorer_Taskbar.exe đang chạy."
                    if running
                    else "QT_Explorer_Taskbar.exe đã cài nhưng hiện chưa chạy."
                ),
            )
        )

    # Windhawk checks
    wh_state, wh_start = _get_windhawk_service_state()
    if wh_state == "MISSING":
        report.items.append(
            CheckItem(
                id="windhawk_service",
                group="Lỗi mất thanh Tab QTTabBar phía trên",
                title="Dịch vụ Windhawk",
                status="ERROR",
                detail="Chưa cài dịch vụ Windhawk.",
                needs_admin=True,
                fixable=False,
            )
        )
    else:
        svc_ok = wh_state == "RUNNING" and wh_start == "AUTO_START"
        report.items.append(
            CheckItem(
                id="windhawk_service",
                group="Lỗi mất thanh Tab QTTabBar phía trên",
                title="Dịch vụ Windhawk",
                status="OK" if svc_ok else "ERROR",
                detail=f"Service={wh_state}, StartType={wh_start}",
                needs_admin=True,
            )
        )

    wh_src_ok = WH_MOD_SOURCE_PATH.exists()
    wh_dis, _ = _reg_query_value(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_TOPBAR, "Disabled", wow64_64=True)
    wh_lib, _ = _reg_query_value(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_TOPBAR, "LibraryFileName", wow64_64=True)
    wh_dll_exists = bool(wh_lib and (WH_MODS_64_DIR / str(wh_lib)).exists())
    wh_top_ok = wh_src_ok and wh_dis == 0 and wh_dll_exists
    report.items.append(
        CheckItem(
            id="windhawk_topbar_mod",
            group="Lỗi mất thanh Tab QTTabBar phía trên",
            title="Windhawk mod: local@qttabbar-top-bar-fix",
            status="OK" if wh_top_ok else "ERROR",
            detail=(
                f"Đang bật (Disabled=0, DLL={wh_lib})"
                if wh_top_ok
                else f"source={wh_src_ok}, Disabled={wh_dis}, dll_exists={wh_dll_exists} ({wh_lib})"
            ),
            needs_admin=True,
        )
    )

    efc_dis, _ = _reg_query_value(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_CLASSIC, "Disabled", wow64_64=True)
    efc_style, _ = _reg_query_value(
        winreg.HKEY_LOCAL_MACHINE, f"{REG_WH_MOD_CLASSIC}\\Settings", "explorerStyle", wow64_64=True
    )
    efc_ok = efc_dis == 0 and (efc_style == "classicRibbonUI")
    report.items.append(
        CheckItem(
            id="windhawk_classic_frame",
            group="Lỗi mất thanh Tab QTTabBar phía trên",
            title="Windhawk mod: explorer-frame-classic",
            status="OK" if efc_ok else "WARN",
            detail=(
                f"Đang bật (explorerStyle={efc_style})"
                if efc_ok
                else f"Disabled={efc_dis}, explorerStyle={efc_style} (khuyến nghị classicRibbonUI)"
            ),
            needs_admin=True,
        )
    )

    return report


def backup_registry_state() -> Path:
    backup_root = (
        Path(os.environ.get("LOCALAPPDATA", "."))
        / "QTTabBarFixTool"
        / "backups"
        / datetime.now().strftime("%Y%m%d_%H%M%S")
    )
    backup_root.mkdir(parents=True, exist_ok=True)
    raw_cfg, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "Config")
    if isinstance(raw_cfg, bytes):
        (backup_root / "qttabbar_config.bin").write_bytes(raw_cfg)

    for fname, subkey in [
        ("folder_shell.reg", r"HKCU\Software\Classes\Folder\shell"),
        ("directory_shell.reg", r"HKCU\Software\Classes\Directory\shell"),
        ("shellbrowser.reg", r"HKCU\Software\Microsoft\Internet Explorer\Toolbar\ShellBrowser"),
    ]:
        subprocess.run(
            ["reg", "export", subkey, str(backup_root / fname), "/y"],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    return backup_root


def _restore_directory_verbs(logs: list[str]) -> None:
    _reg_delete_tree(winreg.HKEY_CURRENT_USER, f"{REG_DIR_SHELL}\\QTTabBar.openInTab\\QTTabBar.openInTab")

    verbs_spec = [
        ("QTTabBar.openInTab", "Open in &place", None, None, "C:\\WINDOWS\\explorer.exe \"%1\"", winreg.REG_SZ, QTTABBAR_DROPTARGET_CLSID),
        ("QTTabBar.openNewTab", "Open in New Ta&b", "Document", None, "%SystemRoot%\\explorer.exe \"%1\"", winreg.REG_EXPAND_SZ, QTTABBAR_DROPTARGET_CLSID),
        ("QTTabBar.openInView", "Open in other &view", "Document", None, "%SystemRoot%\\explorer.exe \"%1\"", winreg.REG_EXPAND_SZ, QTTABBAR_DROPTARGET_CLSID),
        ("opennewwindow", None, "Document", None, "%SystemRoot%\\explorer.exe \"%1\"", winreg.REG_EXPAND_SZ, QTTABBAR_DROPTARGET_CLSID),
    ]
    for verb, label, multiselect, _, cmd, cmd_type, clsid in verbs_spec:
        base = f"{REG_DIR_SHELL}\\{verb}"
        if label is not None:
            _reg_set_value(winreg.HKEY_CURRENT_USER, base, "", winreg.REG_SZ, label)
        if multiselect is not None:
            _reg_set_value(winreg.HKEY_CURRENT_USER, base, "MultiSelectModel", winreg.REG_SZ, multiselect)
        _reg_set_value(winreg.HKEY_CURRENT_USER, f"{base}\\command", "", cmd_type, cmd)
        _reg_set_value(winreg.HKEY_CURRENT_USER, f"{base}\\DropTarget", "CLSID", winreg.REG_SZ, clsid)

    # QTTabBar.openNewWindow
    nw_base = f"{REG_DIR_SHELL}\\QTTabBar.openNewWindow"
    _reg_set_value(winreg.HKEY_CURRENT_USER, nw_base, "MultiSelectModel", winreg.REG_SZ, "Document")
    _reg_set_value(winreg.HKEY_CURRENT_USER, nw_base, "OnlyInBrowserWindow", winreg.REG_SZ, "")
    _reg_set_value(winreg.HKEY_CURRENT_USER, nw_base, "LaunchExplorerFlags", winreg.REG_DWORD, 1)
    _reg_set_value(winreg.HKEY_CURRENT_USER, nw_base, "MUIVerb", winreg.REG_SZ, "@windows.storage.dll,-8517")
    _reg_set_value(winreg.HKEY_CURRENT_USER, nw_base, "ProgrammaticAccessOnly", winreg.REG_SZ, "")
    _reg_set_value(winreg.HKEY_CURRENT_USER, f"{nw_base}\\command", "", winreg.REG_EXPAND_SZ, "%SystemRoot%\\explorer.exe \"%1\"")
    _reg_set_value(winreg.HKEY_CURRENT_USER, f"{nw_base}\\command", "DelegateExecute", winreg.REG_SZ, OPENNEWWINDOW_DELEGATE_CLSID)
    _reg_set_value(winreg.HKEY_CURRENT_USER, f"{nw_base}\\DropTarget", "CLSID", winreg.REG_SZ, QTTABBAR_DROPTARGET_CLSID)

    # QTTabBar.separator
    _reg_set_value(winreg.HKEY_CURRENT_USER, f"{REG_DIR_SHELL}\\QTTabBar.separator", "CommandFlags", winreg.REG_DWORD, 8)

    # Set default order
    _reg_set_value(winreg.HKEY_CURRENT_USER, REG_DIR_SHELL, "", winreg.REG_SZ, DIR_SHELL_DEFAULT)
    logs.append("[OK] Đã khôi phục Directory\\shell verbs & giữ nguyên verb bên thứ 3.")


def apply_hkcu_fixes(logs: list[str]) -> bool:
    changed = False
    backup_dir = backup_registry_state()
    logs.append(f"[INFO] Đã backup registry vào: {backup_dir}")

    # 1. QTTabBar Config bits
    words = _read_config_words()
    if words is not None:
        desired = {
            "NoFolderVerbs": 1,
            "CaptureWindow": 1,
            "CaptureWindowByShellExeHook": 0,
            "BottomTabBarEnabled": 0,
            "TabBarPriority": 0,
            "DisableManageBandLayout": 0,
        }
        bit_changes = []
        for k, target in desired.items():
            cur = _get_scts_bit(words, k)
            if cur != target:
                _set_scts_bit(words, k, target)
                bit_changes.append(f"{k}: {cur}->{target}")
        if bit_changes:
            _write_config_words(words)
            changed = True
            logs.append("[OK] Đã cập nhật Config bits: " + ", ".join(bit_changes))
        else:
            logs.append("[OK] Config bits đã đúng chuẩn.")
    else:
        logs.append("[WARN] Không tìm thấy QTTabBar Config binary (bỏ qua bước sửa bit).")

    # 2. Clear Folder\shell (Default)
    folder_def, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_FOLDER_SHELL, "")
    if folder_def not in (None, ""):
        _reg_set_value(winreg.HKEY_CURRENT_USER, REG_FOLDER_SHELL, "", winreg.REG_SZ, "")
        changed = True
        logs.append(f"[OK] Đã xóa Folder\\shell (Default)='{folder_def}' -> ngăn Control Panel đóng Explorer.")
    else:
        logs.append("[OK] Folder\\shell (Default) đã sạch.")

    # 3. Restore Directory\shell verbs
    dir_ok, _ = _dir_verbs_ok()
    if not dir_ok:
        _restore_directory_verbs(logs)
        changed = True
    else:
        logs.append("[OK] Directory\\shell verbs đã đầy đủ.")

    # 4. Remove NoCapturing if present
    if _reg_delete_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "NoCapturing"):
        changed = True
        logs.append("[OK] Đã xóa NoCapturing (tránh crash control.exe 0xC0000005).")

    # 5. Explorer SeparateProcess=1
    sep_proc, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_EXPLORER_ADV, "SeparateProcess")
    if sep_proc != 1:
        _reg_set_value(winreg.HKEY_CURRENT_USER, REG_EXPLORER_ADV, "SeparateProcess", winreg.REG_DWORD, 1)
        changed = True
        logs.append("[OK] Đã bật Explorer SeparateProcess = 1.")

    # 6. TabBarEnabled=1 & BandLayout
    tab_en, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "TabBarEnabled")
    if tab_en != 1:
        _reg_set_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR, "TabBarEnabled", winreg.REG_DWORD, 1)
        changed = True
        logs.append("[OK] Đã bật QTTabBar TabBarEnabled = 1.")

    band_val, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR_BANDLAYOUT, QTTABBAR_CLSID_LOWER)
    if band_val != 1:
        _reg_set_value(winreg.HKEY_CURRENT_USER, REG_QTTABBAR_BANDLAYOUT, QTTABBAR_CLSID_LOWER, winreg.REG_DWORD, 1)
        changed = True
        logs.append("[OK] Đã bật BandLayout\\{d2bf...} = 1.")

    # 7. ShellBrowser {D2BF...} & ITBar7Layout
    sb_guid, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_SHELLBROWSER, QTTABBAR_CLSID_UPPER)
    if sb_guid != QTTABBAR_GUID_BYTES:
        _reg_set_value(
            winreg.HKEY_CURRENT_USER,
            REG_SHELLBROWSER,
            QTTABBAR_CLSID_UPPER,
            winreg.REG_BINARY,
            QTTABBAR_GUID_BYTES,
        )
        changed = True
        logs.append("[OK] Đã khôi phục ShellBrowser GUID của QTTabBar.")

    sb_layout, _ = _reg_query_value(winreg.HKEY_CURRENT_USER, REG_SHELLBROWSER, "ITBar7Layout")
    if not (isinstance(sb_layout, bytes) and QTTABBAR_GUID_BYTES in sb_layout):
        _reg_set_value(
            winreg.HKEY_CURRENT_USER,
            REG_SHELLBROWSER,
            "ITBar7Layout",
            winreg.REG_BINARY,
            DEFAULT_ITBAR7_LAYOUT,
        )
        changed = True
        logs.append("[OK] Đã khôi phục ShellBrowser\\ITBar7Layout chứa QTTabBar Top Bar.")

    # 8. Start QT_Explorer_Taskbar.exe if installed and not running
    if QT_TASKBAR_EXE.exists() and not _is_process_running("QT_Explorer_Taskbar.exe"):
        try:
            subprocess.Popen(
                [str(QT_TASKBAR_EXE)],
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW,
            )
            changed = True
            logs.append("[OK] Đã khởi động lại QT_Explorer_Taskbar.exe.")
        except Exception as exc:
            logs.append(f"[WARN] Không khởi động được QT_Explorer_Taskbar.exe: {exc}")

    return changed


def apply_admin_windhawk_fixes(logs: list[str]) -> bool:
    if not is_admin():
        logs.append("[SKIP] Cần quyền Admin để sửa dịch vụ / registry Windhawk (HKLM).")
        return False

    changed = False

    # 1. Windhawk service
    state, start_type = _get_windhawk_service_state()
    if state != "MISSING":
        if start_type != "AUTO_START":
            subprocess.run(
                ["sc", "config", "Windhawk", "start=", "auto"],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            changed = True
            logs.append("[OK] Đã đặt dịch vụ Windhawk sang Automatic.")
        if state != "RUNNING":
            res = subprocess.run(
                ["sc", "start", "Windhawk"],
                capture_output=True,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if res.returncode == 0:
                changed = True
                logs.append("[OK] Đã khởi động dịch vụ Windhawk.")
            else:
                logs.append(f"[WARN] Không start được Windhawk: {res.stdout.strip()} {res.stderr.strip()}")
    else:
        logs.append("[WARN] Máy chưa cài Windhawk.")

    # 2. Ensure local@qttabbar-top-bar-fix.wh.cpp exists
    try:
        if not WH_MOD_SOURCE_PATH.exists():
            WH_MOD_SOURCE_PATH.parent.mkdir(parents=True, exist_ok=True)
            WH_MOD_SOURCE_PATH.write_text(WINDHAWK_TOP_BAR_SOURCE, encoding="utf-8")
            changed = True
            logs.append(f"[OK] Đã khôi phục source mod Windhawk: {WH_MOD_SOURCE_PATH}")
    except Exception as exc:
        logs.append(f"[WARN] Không ghi được source mod Windhawk: {exc}")

    # 3. Enable local@qttabbar-top-bar-fix in HKLM
    if _reg_key_exists(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_TOPBAR, wow64_64=True):
        dis, _ = _reg_query_value(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_TOPBAR, "Disabled", wow64_64=True)
        if dis != 0:
            _reg_set_value(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_TOPBAR, "Disabled", winreg.REG_DWORD, 0, wow64_64=True)
            changed = True
            logs.append("[OK] Đã bật mod Windhawk local@qttabbar-top-bar-fix (Disabled=0).")
        lib, _ = _reg_query_value(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_TOPBAR, "LibraryFileName", wow64_64=True)
        if not (lib and (WH_MODS_64_DIR / str(lib)).exists()):
            logs.append(
                "[WARN] Chưa thấy DLL biên dịch của local@qttabbar-top-bar-fix trong C:\\ProgramData\\Windhawk\\Engine\\Mods\\64. "
                "Hãy mở Windhawk UI và nhấn Compile mod một lần."
            )
    else:
        logs.append(
            "[WARN] Chưa thấy entry HKLM\\...\\local@qttabbar-top-bar-fix. "
            "Hãy mở Windhawk UI để biên dịch mod vừa khôi phục."
        )

    # 4. Enable explorer-frame-classic
    if _reg_key_exists(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_CLASSIC, wow64_64=True):
        dis, _ = _reg_query_value(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_CLASSIC, "Disabled", wow64_64=True)
        if dis != 0:
            _reg_set_value(winreg.HKEY_LOCAL_MACHINE, REG_WH_MOD_CLASSIC, "Disabled", winreg.REG_DWORD, 0, wow64_64=True)
            changed = True
            logs.append("[OK] Đã bật mod Windhawk explorer-frame-classic.")
        style, _ = _reg_query_value(
            winreg.HKEY_LOCAL_MACHINE, f"{REG_WH_MOD_CLASSIC}\\Settings", "explorerStyle", wow64_64=True
        )
        if style != "classicRibbonUI":
            _reg_set_value(
                winreg.HKEY_LOCAL_MACHINE,
                f"{REG_WH_MOD_CLASSIC}\\Settings",
                "explorerStyle",
                winreg.REG_SZ,
                "classicRibbonUI",
                wow64_64=True,
            )
            changed = True
            logs.append("[OK] Đã đặt explorer-frame-classic -> classicRibbonUI.")

    return changed


def _get_open_explorer_folders() -> list[str]:
    ps = (
        "$shell = New-Object -ComObject Shell.Application; "
        "$shell.Windows() | ForEach-Object { "
        "try { $u = $_.LocationURL; if ($u -like 'file:///*') { ([Uri]$u).LocalPath } } catch {} "
        "} | Select-Object -Unique"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=8,
    )
    paths = []
    for line in res.stdout.splitlines():
        p = line.strip()
        if p and os.path.exists(p):
            paths.append(p)
    return paths


def _get_desktop_shell_pid() -> int:
    user32 = ctypes.windll.user32
    hwnd = user32.GetShellWindow()
    if not hwnd:
        return 0
    pid = ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def restart_explorer_windows(full_shell: bool, logs: list[str]) -> None:
    open_folders = _get_open_explorer_folders()
    if open_folders:
        logs.append(f"[INFO] Đang lưu {len(open_folders)} thư mục mở để khôi phục...")

    if full_shell:
        subprocess.run(
            ["taskkill", "/F", "/IM", "explorer.exe"],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        time.sleep(0.8)
        subprocess.Popen(["explorer.exe"])
        time.sleep(1.8)
        logs.append("[OK] Đã khởi động lại toàn bộ Explorer.exe.")
    else:
        desktop_pid = _get_desktop_shell_pid()
        ps = (
            f"$dp = {desktop_pid}; "
            "Get-Process explorer -ErrorAction SilentlyContinue | "
            "Where-Object { $_.Id -ne $dp } | Stop-Process -Force -ErrorAction SilentlyContinue"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=8,
        )
        time.sleep(0.8)
        logs.append("[OK] Đã khởi động lại các tiến trình cửa sổ thư mục (giữ nguyên Taskbar).")

    for folder in open_folders:
        try:
            subprocess.Popen(["explorer.exe", folder])
            time.sleep(0.35)
        except Exception as exc:
            logs.append(f"[WARN] Không mở lại được '{folder}': {exc}")

    if open_folders:
        logs.append("[OK] Đã mở lại các thư mục đang xem trước đó.")


def run_elevated_apply(restart_mode: str = "none") -> tuple[bool, list[str]]:
    """Launches a copy of this executable/script via UAC to run HKCU+HKLM fixes."""
    result_file = Path(os.environ.get("TEMP", ".")) / f"qt_fix_result_{os.getpid()}.json"
    if result_file.exists():
        result_file.unlink()

    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = f'--elevated-apply --result-file "{result_file}" --restart-mode {restart_mode}'
    else:
        exe = sys.executable
        params = f'"{Path(__file__).resolve()}" --elevated-apply --result-file "{result_file}" --restart-mode {restart_mode}'

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint32),
            ("fMask", ctypes.c_uint32),
            ("hwnd", ctypes.c_void_p),
            ("lpVerb", ctypes.c_wchar_p),
            ("lpFile", ctypes.c_wchar_p),
            ("lpParameters", ctypes.c_wchar_p),
            ("lpDirectory", ctypes.c_wchar_p),
            ("nShow", ctypes.c_int),
            ("hInstApp", ctypes.c_void_p),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", ctypes.c_wchar_p),
            ("hkeyClass", ctypes.c_void_p),
            ("dwHotKey", ctypes.c_uint32),
            ("hIcon", ctypes.c_void_p),
            ("hProcess", ctypes.c_void_p),
        ]

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    sei = SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = exe
    sei.lpParameters = params
    sei.nShow = 0

    ok = ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei))
    if not ok:
        return False, ["[INFO] Người dùng đã hủy hộp thoại UAC Admin."]

    if sei.hProcess:
        ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, 60000)
        ctypes.windll.kernel32.CloseHandle(sei.hProcess)

    if result_file.exists():
        try:
            data = json.loads(result_file.read_text(encoding="utf-8"))
            result_file.unlink(missing_ok=True)
            return True, data.get("logs", [])
        except Exception as exc:
            return False, [f"[WARN] Đọc kết quả Admin lỗi: {exc}"]
    return False, ["[WARN] Tiến trình Admin kết thúc nhưng không có file kết quả."]


class FixToolGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"{APP_TITLE} v{APP_VERSION}")
        self.root.geometry("860x640")
        self.root.minsize(760, 560)

        self.restart_var = tk.StringVar(value="folders")
        self._build_ui()
        self.refresh_status()

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass

        top = ttk.Frame(self.root, padding=(14, 12, 14, 6))
        top.pack(fill=tk.X)

        self.header_lbl = ttk.Label(
            top,
            text="Chẩn đoán & Sửa lỗi QTTabBar trên Windows 11",
            font=("Segoe UI", 13, "bold"),
        )
        self.header_lbl.pack(side=tk.LEFT)

        self.admin_badge = ttk.Label(top, text="", font=("Segoe UI", 9, "bold"))
        self.admin_badge.pack(side=tk.RIGHT)

        self.summary_lbl = ttk.Label(
            self.root,
            text="Đang kiểm tra trạng thái...",
            padding=(14, 0, 14, 8),
            font=("Segoe UI", 10),
        )
        self.summary_lbl.pack(fill=tk.X)

        # Treeview of checks
        tree_frame = ttk.Frame(self.root, padding=(14, 0, 14, 8))
        tree_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("status", "group", "item", "detail")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings", height=12)
        self.tree.heading("status", text="Trạng thái")
        self.tree.heading("group", text="Nhóm lỗi")
        self.tree.heading("item", text="Hạng mục kiểm tra")
        self.tree.heading("detail", text="Chi tiết")

        self.tree.column("status", width=85, anchor=tk.CENTER, stretch=False)
        self.tree.column("group", width=210, anchor=tk.W, stretch=False)
        self.tree.column("item", width=240, anchor=tk.W, stretch=False)
        self.tree.column("detail", width=300, anchor=tk.W, stretch=True)

        self.tree.tag_configure("OK", foreground="#137333")
        self.tree.tag_configure("WARN", foreground="#b06000")
        self.tree.tag_configure("ERROR", foreground="#c5221f")

        ysb = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ysb.pack(side=tk.RIGHT, fill=tk.Y)

        # Restart options
        opt_frame = ttk.LabelFrame(self.root, text="Tùy chọn sau khi sửa", padding=(12, 6))
        opt_frame.pack(fill=tk.X, padx=14, pady=(0, 8))

        ttk.Radiobutton(
            opt_frame,
            text="Khởi động lại các cửa sổ Folder Explorer (giữ nguyên Taskbar & tự mở lại thư mục)",
            variable=self.restart_var,
            value="folders",
        ).pack(anchor=tk.W)
        ttk.Radiobutton(
            opt_frame,
            text="Khởi động lại toàn bộ Explorer.exe (cần nếu vừa sửa Windhawk / Taskbar)",
            variable=self.restart_var,
            value="full",
        ).pack(anchor=tk.W)
        ttk.Radiobutton(
            opt_frame,
            text="Không khởi động lại Explorer (chỉ ghi cấu hình)",
            variable=self.restart_var,
            value="none",
        ).pack(anchor=tk.W)

        # Action buttons
        btn_frame = ttk.Frame(self.root, padding=(14, 0, 14, 8))
        btn_frame.pack(fill=tk.X)

        self.btn_refresh = ttk.Button(btn_frame, text="Kiểm tra lại", command=self.refresh_status)
        self.btn_refresh.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_fix = ttk.Button(btn_frame, text="Sửa tất cả ngay", command=self.on_fix_click)
        self.btn_fix.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_fix_admin = ttk.Button(
            btn_frame,
            text="Sửa kèm quyền Admin (Windhawk)",
            command=self.on_fix_admin_click,
        )
        self.btn_fix_admin.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_test_cp = ttk.Button(
            btn_frame,
            text="Mở Control Panel test",
            command=lambda: subprocess.Popen(["control.exe"]),
        )
        self.btn_test_cp.pack(side=tk.RIGHT)

        self.btn_open_wh = ttk.Button(
            btn_frame,
            text="Mở Windhawk UI",
            command=self.on_open_windhawk,
        )
        self.btn_open_wh.pack(side=tk.RIGHT, padx=(0, 8))

        # Log area
        log_frame = ttk.LabelFrame(self.root, text="Nhật ký thực thi", padding=(8, 4))
        log_frame.pack(fill=tk.BOTH, expand=False, padx=14, pady=(0, 12))
        self.log_box = scrolledtext.ScrolledText(log_frame, height=8, font=("Consolas", 9))
        self.log_box.pack(fill=tk.BOTH, expand=True)

    def append_log(self, msg: str) -> None:
        self.log_box.insert(tk.END, msg + "\n")
        self.log_box.see(tk.END)

    def refresh_status(self) -> None:
        report = run_diagnostics()
        self.admin_badge.config(
            text="Quyền: Administrator" if report.is_admin else "Quyền: User (HKCU)",
            foreground="#137333" if report.is_admin else "#5f6368",
        )
        for row in self.tree.get_children():
            self.tree.delete(row)
        for item in report.items:
            tag = item.status
            label = {"OK": "OK", "WARN": "CẢNH BÁO", "ERROR": "LỖI"}.get(item.status, item.status)
            self.tree.insert(
                "",
                tk.END,
                values=(label, item.group, item.title, item.detail),
                tags=(tag,),
            )

        if report.issue_count == 0:
            self.summary_lbl.config(
                text=f"Tất cả {len(report.items)} hạng mục đều bình thường (cập nhật {report.timestamp}).",
                foreground="#137333",
            )
        else:
            extra = (
                f" — có {report.admin_issue_count} mục cần quyền Admin"
                if report.admin_issue_count and not report.is_admin
                else ""
            )
            self.summary_lbl.config(
                text=f"Phát hiện {report.issue_count} hạng mục cần sửa{extra}.",
                foreground="#c5221f",
            )

        if report.is_admin:
            self.btn_fix_admin.config(state=tk.DISABLED)
        else:
            self.btn_fix_admin.config(state=tk.NORMAL)

    def _set_busy(self, busy: bool) -> None:
        state = tk.DISABLED if busy else tk.NORMAL
        self.btn_refresh.config(state=state)
        self.btn_fix.config(state=state)
        if not is_admin():
            self.btn_fix_admin.config(state=state)

    def on_fix_click(self) -> None:
        self._run_fix_async(use_admin=is_admin())

    def on_fix_admin_click(self) -> None:
        self._run_fix_async(use_admin=True)

    def _run_fix_async(self, use_admin: bool) -> None:
        self._set_busy(True)
        restart_mode = self.restart_var.get()
        self.append_log(f"--- Bắt đầu sửa lỗi ({datetime.now().strftime('%H:%M:%S')}) ---")

        def worker():
            logs: list[str] = []
            try:
                if use_admin and not is_admin():
                    ok, admin_logs = run_elevated_apply(restart_mode=restart_mode)
                    logs.extend(admin_logs)
                    if not ok:
                        logs.append("[INFO] Đang chạy tiếp phần sửa cấp User (HKCU)...")
                        apply_hkcu_fixes(logs)
                        if restart_mode != "none":
                            restart_explorer_windows(full_shell=(restart_mode == "full"), logs=logs)
                else:
                    apply_hkcu_fixes(logs)
                    if is_admin():
                        apply_admin_windhawk_fixes(logs)
                    if restart_mode != "none":
                        restart_explorer_windows(full_shell=(restart_mode == "full"), logs=logs)
            except Exception as exc:
                logs.append(f"[ERROR] Lỗi ngoại lệ: {exc}")

            def finish():
                for line in logs:
                    self.append_log(line)
                self._set_busy(False)
                self.refresh_status()

            self.root.after(0, finish)

        threading.Thread(target=worker, daemon=True).start()

    def on_open_windhawk(self) -> None:
        for p in WINDHAWK_EXE_PATHS:
            if p.exists():
                subprocess.Popen([str(p)])
                return
        messagebox.showinfo("Windhawk", "Không tìm thấy windhawk.exe ở đường dẫn mặc định.")


def _attach_parent_console_if_needed() -> None:
    """In PyInstaller --windowed mode, attach to parent console when run with CLI flags."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        if ctypes.windll.kernel32.AttachConsole(-1):
            if sys.stdout is None:
                sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
            if sys.stderr is None:
                sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1)
    except Exception:
        pass


def _write_cli_line(text: str) -> None:
    if sys.stdout is None:
        return
    buf = getattr(sys.stdout, "buffer", None)
    if buf is not None:
        buf.write((text + "\n").encode("utf-8", errors="replace"))
        buf.flush()
    else:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()


def main() -> int:
    if len(sys.argv) > 1:
        _attach_parent_console_if_needed()
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--check", action="store_true", help="Kiểm tra trạng thái và xuất JSON")
    parser.add_argument("--apply", action="store_true", help="Sửa lỗi tự động theo chế độ dòng lệnh")
    parser.add_argument("--elevated-apply", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--result-file", default="", help=argparse.SUPPRESS)
    parser.add_argument(
        "--restart-mode",
        choices=["none", "folders", "full"],
        default="none",
        help="Chế độ khởi động lại Explorer sau khi sửa",
    )
    args = parser.parse_args()

    if args.check:
        report = run_diagnostics()
        payload = {
            "timestamp": report.timestamp,
            "is_admin": report.is_admin,
            "issue_count": report.issue_count,
            "items": [item.__dict__ for item in report.items],
        }
        _write_cli_line(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if report.issue_count == 0 else 1

    if args.apply or args.elevated_apply:
        logs: list[str] = []
        apply_hkcu_fixes(logs)
        if is_admin():
            apply_admin_windhawk_fixes(logs)
        if args.restart_mode != "none":
            restart_explorer_windows(full_shell=(args.restart_mode == "full"), logs=logs)
        report = run_diagnostics()
        if args.result_file:
            Path(args.result_file).write_text(
                json.dumps(
                    {"logs": logs, "issue_count": report.issue_count},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        else:
            for line in logs:
                _write_cli_line(line)
        return 0 if report.issue_count == 0 else 1

    root = tk.Tk()
    FixToolGUI(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
