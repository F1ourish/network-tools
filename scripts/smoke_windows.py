"""Drive the actual EXE through Windows keyboard/clipboard APIs.

This is a developer test harness, not part of the shipped application.
It needs an interactive Windows desktop. The child receives no Python/Tcl
environment and runs from a new temporary folder containing only the EXE.
"""

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET


def verify_binary(binary: Path) -> list[str]:
    import pefile
    from PyInstaller.archive.readers import CArchiveReader
    from mac_converter import __version__

    checks = []
    with pefile.PE(str(binary)) as pe:
        assert pe.FILE_HEADER.Machine == 0x8664, "Not a Windows x64 executable"
        assert pe.OPTIONAL_HEADER.Subsystem == 2, "Executable would create a console"
        checks.append("PE x64; Windows GUI subsystem (no console)")
        resources = {entry.id: entry for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
        assert 14 in resources and 3 in resources, "Missing Windows icon group or image"
        from mac_converter.appearance import ICON_SIZES

        assert len(resources[3].directory.entries) >= len(ICON_SIZES), "Missing icon sizes"
        checks.append("Embedded multi-resolution Network Tools icon")
        manifests = []
        for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries:
            if entry.id == 24:
                for name in entry.directory.entries:
                    for language in name.directory.entries:
                        data = language.data.struct
                        manifests.append(pe.get_data(data.OffsetToData, data.Size))
        levels = [
            node.attrib.get("level")
            for manifest in manifests
            for node in ET.fromstring(manifest).iter()
            if node.tag.endswith("requestedExecutionLevel")
        ]
        assert levels == ["asInvoker"], f"Unexpected execution level: {levels}"
        checks.append("Embedded manifest: asInvoker")
        assert getattr(pe, "VS_FIXEDFILEINFO", None), "Missing Windows version resource"
        fixed = pe.VS_FIXEDFILEINFO[0]
        actual_version = (
            fixed.FileVersionMS >> 16,
            fixed.FileVersionMS & 0xFFFF,
            fixed.FileVersionLS >> 16,
            fixed.FileVersionLS & 0xFFFF,
        )
        assert actual_version == tuple(int(part) for part in __version__.split(".")) + (0,)
        checks.append(f"Windows version resource matches application {__version__}")

        strings = {}
        for info in pe.FileInfo:
            for entry in info:
                if entry.Key == b"StringFileInfo":
                    for table in entry.StringTable:
                        strings.update(table.entries)
        assert binary.name == "NetworkTools.exe", "Unexpected EXE filename"
        for key, expected in (
            (b"OriginalFilename", b"NetworkTools.exe"),
            (b"InternalName", b"NetworkTools"),
            (b"ProductName", b"Network Tools"),
            (b"FileDescription", b"Network Tools"),
        ):
            assert strings.get(key) == expected, f"Unexpected Windows resource: {key!r}"
        checks.append("EXE filename and Windows name resources match Network Tools")

    names = {name.lower().replace("\\", "/") for name in CArchiveReader(str(binary)).toc}
    for required in (
        "python312.dll",
        "_tkinter.pyd",
        "_tcl_data/init.tcl",
        "_tk_data/tk.tcl",
        "third_party/application/license",
        "third_party/python/license.txt",
        "third_party/tcl/tcl-license.txt",
        "third_party/tk/license.terms",
        "third_party/pyinstaller/copying.txt",
        "third_party/ttkbootstrap/license",
        "third_party/pillow/license",
        "third_party/bootstrapicons/license",
        "third_party/paramiko/license",
        "third_party/cryptography/license",
    ):
        assert required in names, f"Missing embedded runtime component: {required}"
    assert any(
        name.startswith("ttkbootstrap/assets/") and name.endswith(".ttf") for name in names
    ), "Missing ttkbootstrap icon font"
    checks.append("Python/Tcl/Tk, ttkbootstrap fonts and original third-party notices embedded")
    return checks


def run_ui_checks(binary: Path) -> tuple[list[str], list[dict]]:
    from windows_process import (
        LimitedProcess,
        assert_unprivileged,
        unprivileged_launcher,
        process_runtime,
        process_security,
    )

    user32 = ct.WinDLL("user32", use_last_error=True)
    kernel32 = ct.WinDLL("kernel32", use_last_error=True)

    class MouseInput(ct.Structure):
        _fields_ = [
            ("dx", wt.LONG),
            ("dy", wt.LONG),
            ("mouseData", wt.DWORD),
            ("dwFlags", wt.DWORD),
            ("time", wt.DWORD),
            ("dwExtraInfo", ct.c_size_t),
        ]

    class KeyboardInput(ct.Structure):
        _fields_ = [
            ("wVk", wt.WORD),
            ("wScan", wt.WORD),
            ("dwFlags", wt.DWORD),
            ("time", wt.DWORD),
            ("dwExtraInfo", ct.c_size_t),
        ]

    class HardwareInput(ct.Structure):
        _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]

    class InputUnion(ct.Union):
        _fields_ = [("mi", MouseInput), ("ki", KeyboardInput), ("hi", HardwareInput)]

    class Input(ct.Structure):
        _fields_ = [("type", wt.DWORD), ("data", InputUnion)]

    callback_type = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wt.LPARAM]
    user32.EnumChildWindows.argtypes = [wt.HWND, callback_type, wt.LPARAM]
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.GetForegroundWindow.restype = wt.HWND
    user32.GetDpiForWindow.argtypes = [wt.HWND]
    user32.GetDpiForWindow.restype = wt.UINT
    user32.ShowWindow.argtypes = [wt.HWND, ct.c_int]
    user32.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.SendInput.argtypes = [wt.UINT, ct.POINTER(Input), ct.c_int]
    user32.SendInput.restype = wt.UINT
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.GetClipboardData.argtypes = [wt.UINT]
    user32.GetClipboardData.restype = wt.HANDLE
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE
    user32.CreateWindowExW.argtypes = [
        wt.DWORD,
        wt.LPCWSTR,
        wt.LPCWSTR,
        wt.DWORD,
        ct.c_int,
        ct.c_int,
        ct.c_int,
        ct.c_int,
        wt.HWND,
        wt.HMENU,
        wt.HINSTANCE,
        wt.LPVOID,
    ]
    user32.CreateWindowExW.restype = wt.HWND
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.PeekMessageW.argtypes = [ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    user32.TranslateMessage.argtypes = [ct.POINTER(wt.MSG)]
    user32.DispatchMessageW.argtypes = [ct.POINTER(wt.MSG)]
    user32.DispatchMessageW.restype = ct.c_ssize_t
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ct.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ct.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wt.HANDLE,
        wt.DWORD,
        wt.LPWSTR,
        ct.POINTER(wt.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wt.HANDLE]

    owner = user32.CreateWindowExW(
        0, "STATIC", "Network Tools smoke clipboard", 0, 0, 0, 1, 1, None, None, None, None
    )
    if not owner:
        raise ct.WinError(ct.get_last_error())

    def wait_until(predicate, timeout=15.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            # Our hidden clipboard-owner window must service WM_DESTROYCLIPBOARD
            # while the EXE replaces its contents. Otherwise Tk's idle clipboard
            # update can wait for this thread while this thread waits for Tk.
            message = wt.MSG()
            while user32.PeekMessageW(ct.byref(message), None, 0, 0, 1):
                user32.TranslateMessage(ct.byref(message))
                user32.DispatchMessageW(ct.byref(message))
            result = predicate()
            if result:
                return result
            time.sleep(0.05)
        raise AssertionError("Timed out waiting for the EXE or its clipboard result")

    def open_clipboard():
        wait_until(lambda: user32.OpenClipboard(owner), timeout=5)

    def read_clipboard():
        open_clipboard()
        try:
            handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
            if not handle:
                return None
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                raise ct.WinError(ct.get_last_error())
            try:
                return ct.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

    def write_clipboard(text):
        encoded = (text + "\0").encode("utf-16-le")
        handle = kernel32.GlobalAlloc(2, len(encoded))  # GMEM_MOVEABLE
        if not handle:
            raise ct.WinError(ct.get_last_error())
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            raise ct.WinError(ct.get_last_error())
        ct.memmove(pointer, encoded, len(encoded))
        kernel32.GlobalUnlock(handle)
        open_clipboard()
        try:
            if not user32.EmptyClipboard() or not user32.SetClipboardData(13, handle):
                kernel32.GlobalFree(handle)
                raise ct.WinError(ct.get_last_error())
        finally:
            user32.CloseClipboard()

    def keys(*virtual_keys):
        extended = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}
        events = [
            Input(type=1, data=InputUnion(ki=KeyboardInput(wVk=key, dwFlags=int(key in extended))))
            for key in virtual_keys
        ]
        events += [
            Input(
                type=1, data=InputUnion(ki=KeyboardInput(wVk=key, dwFlags=2 | int(key in extended)))
            )
            for key in reversed(virtual_keys)
        ]
        inputs = (Input * len(events))(*events)
        if user32.SendInput(len(events), inputs, ct.sizeof(Input)) != len(events):
            raise AssertionError("SendInput failed; run on an interactive desktop")
        time.sleep(0.06)

    def focus_control(tab_count):
        keys(0x11, ord("L"))  # Ctrl+L
        for _ in range(tab_count):
            keys(0x09)

    user32.GetParent.argtypes = [wt.HWND]
    user32.GetParent.restype = wt.HWND
    user32.SetCursorPos.argtypes = [ct.c_int, ct.c_int]
    user32.SetCursorPos.restype = wt.BOOL

    def window_bounds(window):
        bounds = wt.RECT()
        assert user32.GetWindowRect(window, ct.byref(bounds))
        return bounds

    def child_windows(parent):
        found = []

        @callback_type
        def visit(child, _parameter):
            if user32.IsWindowVisible(child):
                found.append(child)
            return True

        user32.EnumChildWindows(parent, visit, 0)
        return found

    def cme_field(index):
        # Tk routes logical widget focus through the native top-level HWND.
        # Locate each area's unique 9x9 corner instead of using GetFocus.
        keys(0x73 if index == 0 else 0x75)
        areas = set()
        for child in child_windows(hwnd):
            bounds = window_bounds(child)
            if bounds.right - bounds.left == 9 and bounds.bottom - bounds.top == 9:
                area = user32.GetParent(child)
                outer = window_bounds(area)
                if outer.right - outer.left > 300 and outer.bottom - outer.top > 40:
                    areas.add(area)
        assert len(areas) == 2, f"Expected two visible CUCME field corners, found {len(areas)}"
        area = sorted(areas, key=lambda item: window_bounds(item).top)[index]
        bodies = []
        for child in child_windows(area):
            if user32.GetParent(child) != area:
                continue
            bounds = window_bounds(child)
            if bounds.right - bounds.left > 90 and bounds.bottom - bounds.top > 35:
                bodies.append(child)
        assert len(bodies) == 1, f"Expected one content frame in field {index}, found {len(bodies)}"
        return bodies[0], area

    def mouse_button(down):
        event = Input(type=0, data=InputUnion(mi=MouseInput(dwFlags=2 if down else 4)))
        assert user32.SendInput(1, ct.byref(event), ct.sizeof(Input)) == 1

    def drag_pointer(x, y, dx, dy):
        assert user32.SetCursorPos(x, y)
        time.sleep(0.08)
        mouse_button(True)
        try:
            time.sleep(0.08)
            for step in range(1, 7):
                assert user32.SetCursorPos(x + round(dx * step / 6), y + round(dy * step / 6))
                time.sleep(0.04)
        finally:
            mouse_button(False)
        time.sleep(0.15)

    def reset_field_width(area, body, narrowed_width):
        def restored():
            bounds = window_bounds(body)
            return bounds.right - bounds.left > narrowed_width + 95

        for attempt in range(3):
            grips = []
            for child in child_windows(area):
                if user32.GetParent(child) != area:
                    continue
                bounds = window_bounds(child)
                if bounds.right - bounds.left == 9 and bounds.bottom - bounds.top > 35:
                    grips.append(bounds)
            assert len(grips) == 1, "Expected one actual vertical field grip"
            grip = grips[0]
            assert user32.SetCursorPos((grip.left + grip.right) // 2, (grip.top + grip.bottom) // 2)
            time.sleep(0.08)
            for _ in range(2):
                mouse_button(True)
                time.sleep(0.06)
                mouse_button(False)
                time.sleep(0.09)
            try:
                wait_until(restored, timeout=2)
                return
            except AssertionError:
                if attempt == 2:
                    raise

    def expanded_field(title, expected):
        keys(0x11, 0x0D)
        field_hwnd = wait_until(lambda: find_window(isolated.resolve(), title + " - Network Tools"))
        user32.SetForegroundWindow(field_hwnd)
        wait_until(lambda: user32.GetForegroundWindow() == field_hwnd)
        write_clipboard("expanded field copy sentinel")

        def copied():
            keys(0x11, ord("L"))
            keys(0x11, ord("A"))
            keys(0x11, ord("C"))
            return (read_clipboard() or "").replace("\r\n", "\n") == expected

        wait_until(copied)
        return field_hwnd

    def close_field(field_hwnd):
        keys(0x1B)
        wait_until(lambda: not user32.IsWindowVisible(field_hwnd))
        user32.SetForegroundWindow(hwnd)
        wait_until(lambda: user32.GetForegroundWindow() == hwnd)

    def paste(value):
        focus_control(0)
        write_clipboard(value)
        keys(0x11, ord("V"))

    def assert_result(expected):
        write_clipboard("smoke clipboard sentinel")
        focus_control(6)  # Input, four radios, UPPERCASE, Result.
        keys(0x11, ord("A"))
        keys(0x11, ord("C"))
        wait_until(lambda: read_clipboard() == expected)

    def copy_tool(*fragments):
        write_clipboard("tool copy sentinel")

        def matching_report():
            # Editors invalidate old reports immediately, then debounce parsing.
            # Retry the user action once the new report becomes available.
            keys(0x11, 0x10, ord("C"))
            value = read_clipboard()
            if value:
                value = value.replace("\r\n", "\n")
            return value if value and all(fragment in value for fragment in fragments) else None

        return wait_until(matching_report)

    def paste_control(tab_count, value):
        focus_control(tab_count)
        keys(0x11, ord("A"))
        write_clipboard(value)
        keys(0x11, ord("V"))

    def select_choice(tab_count, index):
        # Keep hover selection out of keyboard-driven dropdowns on the small CI desktop.
        user32.SetCursorPos(2, 2)
        focus_control(tab_count)
        keys(0x28)  # Down opens a readonly combobox.
        time.sleep(0.15)  # Allow the separate Tk list window to acquire keyboard focus.
        keys(0x11, 0x24)  # Ctrl+Home selects the first item; Home scrolls horizontally.
        for _ in range(index):
            keys(0x28)
        keys(0x0D)

    def russian_clipboard_check(hwnd):
        user32.LoadKeyboardLayoutW.argtypes = [wt.LPCWSTR, wt.UINT]
        user32.LoadKeyboardLayoutW.restype = wt.HANDLE
        user32.GetKeyboardLayout.argtypes = [wt.DWORD]
        user32.GetKeyboardLayout.restype = wt.HANDLE
        thread = user32.GetWindowThreadProcessId(hwnd, None)
        original = user32.GetKeyboardLayout(thread)
        russian = user32.LoadKeyboardLayoutW("00000419", 0)
        assert russian, "Russian keyboard layout could not be loaded"
        try:
            user32.PostMessageW(hwnd, 0x50, 0, russian)  # WM_INPUTLANGCHANGEREQUEST.
            wait_until(lambda: user32.GetKeyboardLayout(thread) == russian)
            focus_control(0)  # Ctrl+L must work in this layout too.
            keys(0x11, ord("A"))
            write_clipboard("aabb.ccdd.eeff")
            keys(0x11, ord("V"))
            copy_tool("aa:bb:cc:dd:ee:ff")
        finally:
            user32.PostMessageW(hwnd, 0x50, 0, original)
            wait_until(lambda: user32.GetKeyboardLayout(thread) == original)

    def assert_invalid_copy():
        write_clipboard("invalid tool sentinel")
        keys(0x11, 0x10, ord("C"))
        assert read_clipboard() == "invalid tool sentinel", "Invalid tool copied a stale result"

    def find_window(expected_path, title_prefix="Network Tools "):
        matches = []

        @callback_type
        def visit(hwnd, _parameter):
            title = ct.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, len(title))
            if not title.value.startswith(title_prefix) or not user32.IsWindowVisible(hwnd):
                return True
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            handle = kernel32.OpenProcess(0x1000, False, pid.value)
            if handle:
                try:
                    path = ct.create_unicode_buffer(32768)
                    size = wt.DWORD(len(path))
                    if kernel32.QueryFullProcessImageNameW(handle, 0, path, ct.byref(size)):
                        if Path(path.value).resolve() == expected_path:
                            matches.append(hwnd)
                finally:
                    kernel32.CloseHandle(handle)
            return True

        user32.EnumWindows(visit, 0)
        return matches[0] if matches else None

    def describe_windows(expected_path):
        windows = []

        @callback_type
        def visit(hwnd, _parameter):
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            handle = kernel32.OpenProcess(0x1000, False, pid.value)
            if not handle:
                return True
            try:
                path = ct.create_unicode_buffer(32768)
                size = wt.DWORD(len(path))
                if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ct.byref(size)):
                    return True
                if Path(path.value).resolve() != expected_path or not user32.IsWindowVisible(hwnd):
                    return True
                title = ct.create_unicode_buffer(4096)
                user32.GetWindowTextW(hwnd, title, len(title))
                children = []

                @callback_type
                def child(child_hwnd, _child_parameter):
                    text = ct.create_unicode_buffer(8192)
                    user32.GetWindowTextW(child_hwnd, text, len(text))
                    if text.value:
                        children.append(text.value)
                    return True

                user32.EnumChildWindows(hwnd, child, 0)
                windows.append(
                    {"hwnd": hwnd, "pid": pid.value, "title": title.value, "text": children}
                )
            finally:
                kernel32.CloseHandle(handle)
            return True

        user32.EnumWindows(visit, 0)
        return windows

    def save_screenshot(hwnd, destination):
        rectangle = wt.RECT()
        if not user32.GetWindowRect(hwnd, ct.byref(rectangle)):
            raise ct.WinError(ct.get_last_error())
        destination.parent.mkdir(exist_ok=True)
        escaped = str(destination.resolve()).replace("'", "''")
        script = "\n".join(
            (
                "$ErrorActionPreference = 'Stop'",
                "Add-Type -AssemblyName System.Drawing",
                f"$image = [System.Drawing.Bitmap]::new({rectangle.right - rectangle.left}, {rectangle.bottom - rectangle.top})",
                "$drawing = [System.Drawing.Graphics]::FromImage($image)",
                "try {",
                f"$drawing.CopyFromScreen({rectangle.left}, {rectangle.top}, 0, 0, $image.Size)",
                f"$image.Save('{escaped}', [System.Drawing.Imaging.ImageFormat]::Png)",
                "} finally { $drawing.Dispose(); $image.Dispose() }",
            )
        )
        powershell = (
            Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )
        subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
            check=True,
            capture_output=True,
            text=True,
            creationflags=0x08000000,
        )
        assert destination.is_file(), "Screenshot was not saved"

    checks = []
    execution_tokens = []
    previous_text = read_clipboard()
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "TCL_LIBRARY", "TK_LIBRARY", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PATH"] = str(Path(environment.get("SystemRoot", "C:/Windows")) / "System32")
    try:
        with tempfile.TemporaryDirectory(prefix="MAC portable тест ") as temporary:
            application = Path(temporary) / "application"
            application.mkdir()
            isolated = application / binary.name
            for key in ("TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
                folder = Path(temporary) / key.lower()
                folder.mkdir()
                environment[key] = str(folder)
            shutil.copy2(binary, isolated)
            with unprivileged_launcher(Path(temporary)) as launch_unprivileged:
                for launch in range(2):
                    process = launch_unprivileged(isolated, str(application), environment)
                    hwnd = None
                    password_test_started = False
                    expect_clipboard_clear_on_close = False
                    try:

                        def appeared():
                            assert process.poll() is None, (
                                f"EXE exited before showing a window: {process.returncode}"
                            )
                            return find_window(isolated.resolve())

                        hwnd = wait_until(appeared, timeout=60)
                        user32.ShowWindow(hwnd, 9)
                        user32.SetForegroundWindow(hwnd)
                        wait_until(lambda: user32.GetForegroundWindow() == hwnd)
                        pid = wt.DWORD()
                        user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
                        security = process_security(pid.value)
                        assert_unprivileged(security)
                        security["runtime_dlls"] = process_runtime(pid.value)
                        security["display"] = {
                            "width": user32.GetSystemMetrics(0),
                            "height": user32.GetSystemMetrics(1),
                            "window_dpi": user32.GetDpiForWindow(hwnd),
                        }
                        execution_tokens.append(security)
                        checks.append(
                            f"Launch {launch + 1}: GUI in isolated folder with spaces/Unicode"
                        )
                        checks.append(
                            f"Launch {launch + 1}: non-elevated, no enabled admin SID, medium integrity"
                        )
                        checks.append(
                            f"Launch {launch + 1}: Python/Tcl/Tk DLLs loaded from the EXE bundle"
                        )
                        if launch == 1:
                            paste("AABB.CCDD.EEFF")
                            assert_result("aa:bb:cc:dd:ee:ff")
                            checks.append("Reopen: default Colon/lowercase restored")
                            keys(0x11, ord("2"))
                            copy_tool("Подсеть CIDR: 192.168.1.0/24", "Wildcard: 0.0.0.255")
                            save_screenshot(hwnd, Path("smoke-results/ipv4-night-reopen.png"))
                            assert json.loads(
                                (
                                    Path(environment["APPDATA"])
                                    / "MacAddressConverter/settings.json"
                                ).read_text()
                            ) == {"theme": "night"}
                            checks.append(
                                "Reopen: saved night theme; IPv4 defaults restored; entered addresses not persisted"
                            )
                            keys(0x11, ord("7"))
                            assert_invalid_copy()
                            focus_control(2)
                            keys(0x11, ord("A"))
                            keys(0x11, ord("C"))
                            wait_until(lambda: read_clipboard() == ".33, .34")
                            focus_control(4)
                            write_clipboard("empty ARP sentinel")
                            keys(0x11, ord("A"))
                            keys(0x11, ord("C"))
                            assert read_clipboard() == "empty ARP sentinel"
                            checks.append(
                                "Reopen: ARP/exclusions are not persisted; free-IP defaults and disabled copy restored"
                            )
                            keys(0x11, ord("8"))
                            assert_invalid_copy()
                            focus_control(0)
                            write_clipboard("empty CME query sentinel")
                            keys(0x11, ord("A"))
                            keys(0x11, ord("C"))
                            assert read_clipboard() == "empty CME query sentinel"
                            keys(0x73)  # F4 configuration editor.
                            write_clipboard("empty CME config sentinel")
                            keys(0x11, ord("A"))
                            keys(0x11, ord("C"))
                            assert read_clipboard() == "empty CME config sentinel"
                            checks.append(
                                "Reopen: CUCME configuration and query are empty, not persisted"
                            )
                            keys(0x11, ord("6"))
                            assert_invalid_copy()
                            checks.append("Reopen: password is empty, not persisted")
                            continue

                        paste("0011.2233.aabb")
                        assert_result("00:11:22:33:aa:bb")
                        checks.append("Ctrl+L / Ctrl+V / Ctrl+A / Ctrl+C; live Colon conversion")
                        russian_clipboard_check(hwnd)
                        checks.append(
                            "Russian keyboard layout: Ctrl+L/A/V and Ctrl+Shift+C through Win32"
                        )
                        paste("0011.2233.aabb")
                        focus_control(0)
                        keys(0x11, ord("A"))
                        write_clipboard("00112233aabb")
                        keys(0x10, 0x79)  # Shift+F10, native context menu.
                        keys(0x24)  # Home: Cut (selection is present).
                        keys(0x28)
                        keys(0x28)  # Paste.
                        keys(0x0D)
                        copy_tool("00:11:22:33:aa:bb")
                        checks.append(
                            "Context menu paste replaces selection without duplicate insertion"
                        )
                        paste("0011.2233.aabb")
                        save_screenshot(hwnd, Path("smoke-results/windows-exe.png"))
                        checks.append("Screenshot of actual EXE saved")
                        for tabs, expected in (
                            (1, "0011.2233.aabb"),
                            (3, "00-11-22-33-aa-bb"),
                            (4, "00112233aabb"),
                            (2, "00:11:22:33:aa:bb"),
                        ):
                            focus_control(tabs)
                            keys(0x20)
                            assert_result(expected)
                        checks.append("Cisco, Hyphen, Plain and Colon selection")
                        focus_control(5)
                        keys(0x20)
                        assert_result("00:11:22:33:AA:BB")
                        focus_control(1)
                        keys(0x20)
                        assert_result("0011.2233.AABB")
                        checks.append("UPPERCASE in Colon and Cisco")

                        write_clipboard("copy button sentinel")
                        focus_control(7)
                        keys(0x20)
                        wait_until(lambda: read_clipboard() == "0011.2233.AABB")
                        checks.append("Copy button: clipboard contains only formatted result")

                        paste("00:11:22:ZZ:44:55")
                        assert_result("smoke clipboard sentinel")
                        assert user32.IsWindowVisible(hwnd), "Invalid input closed the application"
                        paste("aabb.ccdd.eeff")
                        assert_result("AABB.CCDD.EEFF")
                        checks.append("Invalid input clears result; application recovers")

                        keys(0x11, ord("2"))
                        copy_tool(
                            "Адрес подсети: 192.168.1.0",
                            "Первый хост: 192.168.1.1",
                            "Последний хост: 192.168.1.254",
                            "Broadcast подсети: 192.168.1.255",
                            "Полная маска: 255.255.255.0",
                            "Wildcard: 0.0.0.255",
                            "Двоичная маска: 11111111.11111111.11111111.00000000",
                        )
                        save_screenshot(hwnd, Path("smoke-results/ipv4-day.png"))
                        checks.append(
                            "IPv4 defaults: subnet, hosts, broadcast, full/binary mask and wildcard"
                        )
                        focus_control(1)
                        keys(0x12, 0x28)  # Alt+Down opens the editable mask combobox.
                        save_screenshot(hwnd, Path("smoke-results/ipv4-mask-menu-day.png"))
                        keys(0x1B)
                        for prefix, mask in (
                            (0, "0.0.0.0"),
                            (25, "255.255.255.128"),
                            (32, "255.255.255.255"),
                            (24, "255.255.255.0"),
                        ):
                            select_choice(1, prefix)
                            keys(0x11, ord("A"))
                            keys(0x11, ord("C"))
                            wait_until(lambda: read_clipboard() == f"/{prefix} - {mask}")
                            copy_tool(f"Префикс: /{prefix}", f"Полная маска: {mask}")
                        checks.append(
                            "IPv4 mask menu EXE: prefix and dotted mask are visible together; actual dropdown selection calculates /0, /25, /32 and restores /24"
                        )
                        focus_control(28)
                        keys(0x20)
                        host_hwnd = wait_until(lambda: find_window(isolated.resolve(), "Адреса: "))
                        user32.SetForegroundWindow(host_hwnd)
                        wait_until(lambda: user32.GetForegroundWindow() == host_hwnd)
                        write_clipboard("host page sentinel")
                        keys(0x11, ord("A"))
                        keys(0x11, ord("C"))
                        wait_until(
                            lambda: (text := read_clipboard())
                            and len(text.splitlines()) == 100
                            and text.splitlines()[0] == "192.168.1.1"
                        )
                        keys(0x09)  # First page: disabled Previous is skipped, focus Next.
                        keys(0x20)
                        keys(0x10, 0x09)  # Previous is now enabled.
                        keys(0x10, 0x09)  # Back to the readonly host list.
                        write_clipboard("host second-page sentinel")
                        keys(0x11, ord("A"))
                        keys(0x11, ord("C"))
                        wait_until(
                            lambda: (text := read_clipboard())
                            and text.splitlines()[0] == "192.168.1.101"
                        )
                        for _ in range(3):
                            keys(0x09)  # Previous, Next, page number.
                        keys(0x11, ord("A"))
                        write_clipboard("3")
                        keys(0x11, ord("V"))
                        keys(0x09)
                        keys(0x20)  # Go to page 3.
                        keys(0x09)
                        write_clipboard("host last-page sentinel")
                        keys(0x20)  # Copy current page button.
                        wait_until(
                            lambda: (text := read_clipboard())
                            and len(text.splitlines()) == 54
                            and text.splitlines()[-1] == "192.168.1.254"
                        )
                        save_screenshot(host_hwnd, Path("smoke-results/hosts-day.png"))
                        user32.PostMessageW(host_hwnd, 0x0010, 0, 0)
                        user32.SetForegroundWindow(hwnd)
                        wait_until(lambda: user32.GetForegroundWindow() == hwnd)
                        checks.append(
                            "Host dialog: first/second/last page, jump and page copy through the EXE"
                        )
                        paste("10.20.30.40/16")
                        copy_tool("Подсеть CIDR: 10.20.0.0/16", "Первый хост: 10.20.0.1")
                        paste_control(1, "255.0.255.0")
                        assert_invalid_copy()
                        paste_control(1, "/24")
                        copy_tool("Подсеть CIDR: 10.20.30.0/24")
                        checks.append(
                            "IPv4 CIDR paste, mask override, invalid-mask clear and recovery"
                        )
                        for cidr, expected in (
                            ("192.0.2.0/31", "Хостовых позиций: 2"),
                            ("192.0.2.7/32", "Хостовых позиций: 1"),
                        ):
                            paste(cidr)
                            copy_tool(expected, "Broadcast подсети: Не применяется")
                        paste("0.0.0.0/0")
                        copy_tool("Хостовых позиций: -", "Всего адресов: 4294967296")
                        checks.append("IPv4 /31, /32 and /0 conventions through the EXE")
                        paste("192.168.1.0/24")
                        before_theme = copy_tool("Подсеть CIDR: 192.168.1.0/24")
                        keys(0x11, 0x10, ord("T"))
                        assert copy_tool("Подсеть CIDR: 192.168.1.0/24") == before_theme
                        settings_path = (
                            Path(environment["APPDATA"]) / "MacAddressConverter/settings.json"
                        )
                        wait_until(lambda: settings_path.is_file())
                        assert json.loads(settings_path.read_text()) == {"theme": "night"}
                        save_screenshot(hwnd, Path("smoke-results/ipv4-night.png"))
                        checks.append("Theme toggle preserves calculation; only theme is saved")

                        keys(0x11, ord("3"))
                        paste("1492")
                        copy_tool("TCP MSS: 1452")
                        select_choice(2, 1)
                        copy_tool("TCP MSS: 1432", "Фиксированный IP-заголовок: 40")
                        paste_control(5, "60")
                        copy_tool("TCP MSS: 1372", "Эффективный IP MTU: 1432")
                        paste("40")
                        assert_invalid_copy()
                        checks.append("MSS: IPv4, IPv6, manual overhead and invalid-MTU clear")
                        paste("1500")
                        paste_control(5, "0")
                        select_choice(2, 0)
                        select_choice(6, 1)  # dot1q, known IP MTU unchanged.
                        copy_tool("TCP MSS: 1460", "Ethernet-кадр с FCS: 1522")
                        select_choice(1, 1)  # Ethernet payload.
                        focus_control(7)
                        keys(0x20)  # PPPoE.
                        copy_tool("Эффективный IP MTU: 1492", "TCP MSS: 1452")
                        paste("1492")
                        select_choice(1, 0)
                        copy_tool("Эффективный IP MTU: 1492", "повторно не вычитается")
                        checks.append(
                            "MTU layers: dot1q frame 1522, PPPoE payload and known IP MTU without double subtraction"
                        )
                        focus_control(7)
                        keys(0x20)
                        select_choice(6, 0)
                        paste("1500")
                        for profile, mss in (
                            (1, "1440"),
                            (2, "1436"),
                            (3, "1400"),
                            (4, "1410"),
                            (5, "1406"),
                            (6, "1408"),
                            (7, "1388"),
                            (8, "1410"),
                        ):
                            select_choice(3, profile)
                            copy_tool(f"TCP MSS: {mss}", "Размер кадра включает FCS")
                        save_screenshot(hwnd, Path("smoke-results/mtu-profiles-night.png"))
                        checks.append(
                            "MTU EXE presets: IP-in-IP, GRE, WireGuard, VXLAN, ESP, OpenVPN UDP AEAD, L2TP/IPsec and Geneve"
                        )

                        keys(0x11, ord("4"))
                        copy_tool("[LPM] 10.20.30.0/24  access")
                        paste_control(
                            1,
                            "0.0.0.0/0 default\n10.20.0.0/16 core\n10.20.30.0/24 via A\n10.20.30.0/24 via B",
                        )
                        copy_tool(
                            "[LPM] 10.20.30.0/24  via A",
                            "[LPM] 10.20.30.0/24  via B",
                            "Несколько равных",
                        )
                        save_screenshot(hwnd, Path("smoke-results/routes-night.png"))
                        paste("192.0.2.5")
                        copy_tool("[LPM] 0.0.0.0/0  default")
                        paste_control(1, "10.0.0.0/8 core")
                        copy_tool("Совпадений нет")
                        paste_control(1, "10.1.2.3/24")
                        assert_invalid_copy()
                        checks.append(
                            "Routes: LPM, equal-prefix candidates, default, no match and invalid CIDR"
                        )
                        paste_control(1, "0.0.0.0/0 default\n10.20.30.0/24 access")
                        focus_control(1)
                        field_hwnd = expanded_field(
                            "Маршруты", "0.0.0.0/0 default\n10.20.30.0/24 access"
                        )
                        write_clipboard("0.0.0.0/0 expanded default\n10.20.30.0/24 expanded access")
                        keys(0x11, ord("V"))
                        close_field(field_hwnd)
                        paste("10.20.30.40")
                        route_report = copy_tool("[LPM] 10.20.30.0/24  expanded access")
                        focus_control(3)
                        field_hwnd = expanded_field(
                            "Совпадения маршрутов", route_report.replace("\r\n", "\n")
                        )
                        keys(ord("X"))
                        keys(0x11, ord("A"))
                        keys(0x11, ord("C"))
                        assert (read_clipboard() or "").replace(
                            "\r\n", "\n"
                        ) == route_report.replace("\r\n", "\n")
                        close_field(field_hwnd)
                        checks.append(
                            "Routes expansion EXE: edits synchronize to live results; expanded output is readonly and copies the exact report"
                        )

                        keys(0x11, ord("5"))
                        copy_tool(
                            "запрос и ответ разрешены", "198.51.100.20:443 -> 192.0.2.10:53000"
                        )
                        save_screenshot(hwnd, Path("smoke-results/acl-request-reply-night.png"))
                        acl_report = copy_tool("запрос и ответ разрешены")
                        focus_control(20)
                        field_hwnd = expanded_field(
                            "Заключение ACL", acl_report.replace("\r\n", "\n")
                        )
                        close_field(field_hwnd)
                        checks.append(
                            "ACL conclusion EXE: local expansion shortcut opens the exact full readonly conversation report"
                        )
                        paste_control(11, "")
                        paste_control(
                            7,
                            "edge#show ip access-lists WEB\nExtended IP access list WEB\n"
                            " 180 permit tcp any any eq www 443 log (2 matches)\n"
                            " 190 deny ip any any\nedge#",
                        )
                        for port in ("80", "443"):
                            paste_control(4, port)
                            copy_tool("ACL in: WEB; запрос", "РАЗРЕШЁН: sequence 180")
                        paste_control(4, "81")
                        copy_tool("БЛОКИРУЕТСЯ: sequence 190")
                        checks.append(
                            "ACL port lists EXE: full Cisco paste accepts www/443 alternatives and rejects an unlisted destination"
                        )
                        paste_control(4, "443")
                        paste_control(
                            7, "180 permit tcp any eq 22 53000 any eq www 443\n190 deny ip any any"
                        )
                        for port in ("22", "53000"):
                            paste_control(3, port)
                            copy_tool("РАЗРЕШЁН: sequence 180")
                        paste_control(3, "53")
                        copy_tool("БЛОКИРУЕТСЯ: sequence 190")
                        paste_control(
                            7, "180 permit tcp any neq 22 53000 any eq www 443\n190 deny ip any any"
                        )
                        copy_tool("РАЗРЕШЁН: sequence 180")
                        for port in ("22", "53000"):
                            paste_control(3, port)
                            copy_tool("БЛОКИРУЕТСЯ: sequence 190")
                        paste_control(3, "")
                        copy_tool("НЕДОСТАТОЧНО ДАННЫХ", "Неизвестен порт источника")
                        checks.append(
                            "ACL port lists EXE: source eq alternatives, neq exclusions and an unknown client port keep their exact semantics"
                        )
                        paste_control(0, "203.0.113.198")
                        paste_control(1, "198.51.100.30")
                        paste_control(
                            7,
                            "ip access-list extended SERVICE-FROM\n"
                            "10 permit tcp 198.51.100.0 0.0.0.255 any established\n"
                            "160 permit ip any any log",
                        )
                        interface_out = (
                            "ip access-list extended SERVICE-TO\n10 permit tcp any any established\n"
                            "180 permit tcp 192.0.2.0 0.0.0.255 host 198.51.100.20 eq www 443\n"
                            "190 permit tcp 192.0.2.0 0.0.0.255 any eq 22 3389\n"
                            "250 permit ip any any log"
                        )
                        paste_control(11, interface_out)
                        # Finish both debounced pastes before tabbing to the interface selector.
                        copy_tool(
                            "со стороны источника",
                            "ACL in: SERVICE-FROM; запрос",
                            "РАЗРЕШЁН: sequence 160",
                            "ACL out: SERVICE-TO; ответ",
                        )
                        select_choice(6, 1)  # Interface next to the destination subnet.
                        report = copy_tool(
                            "со стороны назначения",
                            "ACL out: SERVICE-TO; запрос",
                            "РАЗРЕШЁН: sequence 250",
                            "ACL in: SERVICE-FROM; ответ",
                            "запрос и ответ разрешены",
                        )
                        request_part, reply_part = report.split("Ответ: TCP", 1)
                        assert "sequence 250" in request_part and "sequence 10" in reply_part
                        save_screenshot(hwnd, Path("smoke-results/acl-interface-night.png"))
                        select_choice(6, 0)
                        copy_tool(
                            "ACL in: SERVICE-FROM; запрос",
                            "РАЗРЕШЁН: sequence 160",
                            "ACL out: SERVICE-TO; ответ",
                        )
                        select_choice(6, 1)
                        copy_tool("ACL out: SERVICE-TO; запрос", "РАЗРЕШЁН: sequence 250")
                        checks.append(
                            "ACL interface EXE: unchanged in/out fields remap request/reply when the interface side changes; names and directions identify the real rules"
                        )
                        paste_control(11, interface_out.replace("250 permit", "250 deny"))
                        report = copy_tool(
                            "ACL out: SERVICE-TO; запрос", "БЛОКИРУЕТСЯ: sequence 250"
                        )
                        assert "БЛОКИРУЕТСЯ: sequence 250" in report.split("Ответ: TCP", 1)[0]
                        focus_control(14)
                        keys(0x20)
                        copy_tool("ACL out: не назначена", "запрос и ответ разрешены")
                        focus_control(14)
                        keys(0x20)
                        copy_tool("БЛОКИРУЕТСЯ: sequence 250")
                        checks.append(
                            "ACL interface EXE: destination out deny blocks the request; its absent flag skips and restores only that same list"
                        )
                        focus_control(15)  # HTTPS example restores the default source-side setup.
                        keys(0x20)
                        copy_tool("со стороны источника", "запрос и ответ разрешены")
                        paste_control(11, "10 deny ip any any")
                        blocked_reply = copy_tool(
                            "БЛОКИРУЕТСЯ: sequence 10, строка 1", "ACL блокируют"
                        )
                        request_part, reply_part = blocked_reply.split("Ответ: ", 1)
                        assert "РАЗРЕШЁН: sequence 10, строка 2" in request_part
                        assert "БЛОКИРУЕТСЯ: sequence 10, строка 1" in reply_part
                        checks.append(
                            "ACL EXE: request/reply address and port reversal; reply deny identifies exact rule"
                        )
                        paste_control(11, "")
                        paste_control(7, "permit tcp any any eq 80")
                        copy_tool("Неявный deny", "обратный поток не проверен")
                        checks.append("ACL EXE: implicit deny and empty reverse list are explicit")
                        paste_control(7, "20 permit ip any any\n10 deny tcp any any eq 443")
                        copy_tool("БЛОКИРУЕТСЯ: sequence 10, строка 2")
                        paste_control(7, "permit tcp any eq 53000 any eq 443\npermit ip any any")
                        paste_control(3, "")
                        copy_tool("НЕДОСТАТОЧНО ДАННЫХ", "Неизвестен порт источника")
                        checks.append(
                            "ACL EXE: sequence order and unknown source port do not produce false permit"
                        )
                        paste_control(7, "permit ip any any\npermit tcp any any time-range DAY")
                        time.sleep(0.3)  # Allow the 180-ms editor debounce to finish.
                        assert_invalid_copy()
                        paste_control(7, "permit ip any any")
                        copy_tool("запрос разрешён", "обратный поток не проверен")
                        paste("bad")
                        assert_invalid_copy()
                        paste("192.0.2.10")
                        copy_tool("запрос разрешён")
                        checks.append(
                            "ACL EXE: unsupported conditions and invalid flow clear stale output and recover"
                        )
                        paste_control(
                            7,
                            "  10 permit ip any any (845 matches)  \n 20 deny ip any any (1 match) ",
                        )
                        clean_report = copy_tool(
                            "РАЗРЕШЁН: sequence 10, строка 1", "\n  10 permit ip any any\n"
                        )
                        assert "matches" not in clean_report and "(1 match)" not in clean_report
                        focus_control(7)
                        keys(0x11, ord("A"))
                        keys(0x11, ord("C"))
                        wait_until(
                            lambda: (read_clipboard() or "").replace("\r\n", "\n")
                            == "10 permit ip any any\n20 deny ip any any"
                        )
                        checks.append(
                            "ACL EXE: Ctrl+V trims each line and removes Cisco match counters"
                        )
                        focus_control(9)  # Interface selector, request editor, Paste, Expand.
                        keys(0x20)
                        expanded = wait_until(
                            lambda: find_window(isolated.resolve(), "ACL in - Network Tools")
                        )
                        user32.SetForegroundWindow(expanded)
                        wait_until(lambda: user32.GetForegroundWindow() == expanded)
                        work_area = wt.RECT()
                        user32.SystemParametersInfoW.argtypes = [
                            wt.UINT,
                            wt.UINT,
                            wt.LPVOID,
                            wt.UINT,
                        ]
                        user32.SystemParametersInfoW.restype = wt.BOOL
                        assert user32.SystemParametersInfoW(0x30, 0, ct.byref(work_area), 0)
                        expanded_bounds = wt.RECT()
                        assert user32.GetWindowRect(expanded, ct.byref(expanded_bounds))
                        frame_margin = user32.GetSystemMetrics(33) + user32.GetSystemMetrics(92)
                        assert expanded_bounds.bottom <= work_area.bottom + frame_margin, (
                            "Expanded editor covers the Windows taskbar area"
                        )
                        keys(0x11, ord("L"))
                        keys(0x11, ord("A"))
                        write_clipboard("  42 permit ip any any (2 matches)  ")
                        keys(0x11, ord("V"))
                        time.sleep(0.3)
                        keys(0x11, ord("A"))
                        keys(0x11, ord("C"))
                        wait_until(lambda: read_clipboard() == "42 permit ip any any")
                        keys(0x27)
                        save_screenshot(expanded, Path("smoke-results/acl-expanded-night.png"))
                        keys(0x1B)
                        wait_until(
                            lambda: not find_window(isolated.resolve(), "ACL in - Network Tools")
                        )
                        user32.SetForegroundWindow(hwnd)
                        copy_tool("РАЗРЕШЁН: sequence 42, строка 1", "\n  42 permit ip any any\n")
                        checks.append(
                            "ACL EXE: large editor opens, accepts clean paste and keeps edits on Escape"
                        )

                        def dismiss_missing_groups():
                            title = "Группы ACL - Network Tools"
                            prompt = wait_until(lambda: find_window(isolated.resolve(), title))
                            user32.SetForegroundWindow(prompt)
                            wait_until(lambda: user32.GetForegroundWindow() == prompt)
                            keys(0x1B)
                            wait_until(lambda: not find_window(isolated.resolve(), title))
                            user32.SetForegroundWindow(hwnd)
                            wait_until(lambda: user32.GetForegroundWindow() == hwnd)

                        paste_control(
                            7,
                            "\n".join(
                                ["! preserved line"] * 18
                                + ["200 permit udp object-group CONFERENCE_NET eq 8801 any"]
                            ),
                        )
                        dismiss_missing_groups()
                        assert_invalid_copy()
                        focus_control(9)
                        keys(0x20)
                        expanded = wait_until(
                            lambda: find_window(isolated.resolve(), "ACL in - Network Tools")
                        )
                        user32.SetForegroundWindow(expanded)
                        wait_until(lambda: user32.GetForegroundWindow() == expanded)
                        save_screenshot(
                            expanded, Path("smoke-results/acl-error-expanded-night.png")
                        )
                        keys(0x1B)
                        wait_until(
                            lambda: not find_window(isolated.resolve(), "ACL in - Network Tools")
                        )
                        user32.SetForegroundWindow(hwnd)
                        focus_control(10)
                        keys(0x20)
                        copy_tool("ACL запроса явно не назначена", "обратный поток не проверен")
                        focus_control(10)
                        keys(0x20)
                        time.sleep(0.3)
                        assert_invalid_copy()
                        paste_control(7, "permit ip any any")
                        paste_control(11, "deny ip any any")
                        copy_tool("ACL блокируют")
                        focus_control(14)
                        keys(0x20)
                        copy_tool("запрос и ответ разрешены", "ACL ответа явно не назначена")
                        focus_control(14)
                        keys(0x20)
                        copy_tool("ACL блокируют", "\n  deny ip any any\n")
                        checks.append(
                            "ACL EXE: absent-direction flags retain lists, skip only that ACL and restore its decision"
                        )
                        paste_control(11, "")
                        paste_control(
                            7,
                            "edge#sh ip access-lists ADMIN\nExtended IP access list ADMIN\n"
                            " 10 permit ip any any (27 matches)\n 20 deny ip any any (1 match)\nedge#",
                        )
                        copy_tool("РАЗРЕШЁН: sequence 10, строка 2")
                        focus_control(7)
                        keys(0x11, ord("A"))
                        keys(0x11, ord("C"))
                        wait_until(
                            lambda: (read_clipboard() or "").replace("\r\n", "\n")
                            == "ip access-list extended ADMIN\n10 permit ip any any\n20 deny ip any any"
                        )
                        checks.append(
                            "ACL EXE: full show output removes prompts/commands/counters and preserves ACL identity"
                        )
                        select_choice(2, 1)  # UDP
                        # UDP disables ACK; Tk skips it during Tab traversal from here on.
                        paste_control(3, "8801")
                        paste_control(4, "9000")
                        paste_control(
                            6,
                            "200 permit udp object-group CONFERENCE_NET eq 8801 object-group SERVERS\n"
                            "300 deny ip any any",
                        )
                        dismiss_missing_groups()
                        paste_control(
                            10,
                            "10 permit udp object-group SERVERS eq 9000 object-group CONFERENCE_NET eq 8801\n"
                            "20 deny ip any any",
                        )
                        time.sleep(0.3)
                        assert_invalid_copy()
                        object_values = (
                            "edge#show object-group\nNetwork object group CONFERENCE_NET\n"
                            " group-object OFFICE_NET\nNetwork object group OFFICE_NET\n"
                            " host 192.0.2.10\nNetwork object group SERVERS\n"
                            " 198.51.100.0 255.255.255.0\nedge#"
                        )

                        def edit_ip_groups(value, screenshot=None):
                            focus_control(16)  # Example, Clear ACL, IP groups; ACK disabled in UDP.
                            keys(0x20)
                            objects_window = wait_until(
                                lambda: find_window(
                                    isolated.resolve(), "Группы ACL - Network Tools"
                                )
                            )
                            user32.SetForegroundWindow(objects_window)
                            wait_until(lambda: user32.GetForegroundWindow() == objects_window)
                            bounds = wt.RECT()
                            assert user32.GetWindowRect(objects_window, ct.byref(bounds))
                            assert bounds.bottom <= work_area.bottom + frame_margin
                            keys(0x11, ord("L"))
                            write_clipboard(value)
                            keys(0x11, ord("V"))
                            time.sleep(0.3)
                            keys(0x11, ord("A"))
                            keys(0x11, ord("C"))
                            from mac_converter.acl_objects import normalize_object_paste

                            wait_until(
                                lambda: (read_clipboard() or "").replace("\r\n", "\n")
                                == normalize_object_paste(value)
                            )
                            keys(0x27)
                            if screenshot:
                                save_screenshot(objects_window, Path(screenshot))
                            keys(0x1B)
                            wait_until(
                                lambda: not find_window(
                                    isolated.resolve(), "Группы ACL - Network Tools"
                                )
                            )
                            user32.SetForegroundWindow(hwnd)
                            wait_until(lambda: user32.GetForegroundWindow() == hwnd)

                        edit_ip_groups(object_values, "smoke-results/acl-objects-night.png")
                        copy_tool(
                            "запрос и ответ разрешены",
                            "sequence 200, строка 1",
                            "IP-группа CONFERENCE_NET источника",
                            "IP-группа CONFERENCE_NET назначения",
                            "198.51.100.20 входит в 198.51.100.0/24",
                        )
                        save_screenshot(hwnd, Path("smoke-results/acl-objects-resolved-night.png"))
                        checks.append(
                            "ACL EXE: IP group window accepts show output/nesting; groups match both directions and keep sequence"
                        )
                        edit_ip_groups(
                            object_values.replace("host 192.0.2.10", "host 203.0.113.10")
                        )
                        copy_tool("ACL блокируют", "БЛОКИРУЕТСЯ: sequence 300")
                        checks.append(
                            "ACL EXE: changing group membership rechecks request/reply and retains the editor across reopen"
                        )
                        edit_ip_groups(
                            "object-group network CONFERENCE_NET\ngroup-object CONFERENCE_NET"
                        )
                        assert_invalid_copy()
                        edit_ip_groups(object_values)
                        copy_tool("запрос и ответ разрешены")
                        checks.append(
                            "ACL EXE: cyclic group clears stale conclusion; restoring definitions recovers without restart"
                        )
                        keys(0x11, ord("7"))
                        assert_invalid_copy()
                        paste("192.0.2.0/24")
                        arp_values = (
                            "switch#show ip arp 192.0.2.1\n"
                            "Protocol Address Age Hardware Addr Type Interface\n"
                            "  Internet 192.0.2.1 0 0011.2233.4401 ARPA Vlan10\n"
                            "  Internet 192.0.2.2 - Incomplete ARPA Vlan10\n"
                            "switch#\n"
                        )
                        paste_control(4, arp_values)
                        copy_tool("Подсеть: 192.0.2.0/24", "Кандидатов по ARP: 250")
                        focus_control(4)
                        keys(0x11, ord("A"))
                        keys(0x11, ord("C"))
                        cleaned_arp = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value.startswith("Internet")
                            else None
                        )
                        assert "switch#" not in cleaned_arp and "Protocol" not in cleaned_arp
                        assert len(cleaned_arp.splitlines()) == 2 and "Incomplete" in cleaned_arp
                        checks.append(
                            "Free IP EXE: Ctrl+7/Ctrl+L and ARP paste remove CLI rows and keep incomplete entries occupied"
                        )
                        write_clipboard("free IP page sentinel")
                        focus_control(9)
                        keys(0x20)
                        first_page = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value.startswith("192.0.2.3")
                            else None
                        ).splitlines()
                        assert len(first_page) == 100
                        assert "192.0.2.33" not in first_page and "192.0.2.34" not in first_page
                        write_clipboard("free IP all sentinel")
                        focus_control(10)
                        keys(0x20)
                        all_ips = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value.endswith("192.0.2.254")
                            else None
                        ).splitlines()
                        assert len(all_ips) == 250 and len(set(all_ips)) == 250
                        save_screenshot(hwnd, Path("smoke-results/free-ips-night.png"))
                        checks.append(
                            "Free IP EXE: default .33/.34 exclusions, current-page and all-address clipboard output"
                        )
                        focus_control(5)
                        field_hwnd = expanded_field("Кандидаты по ARP", "\n".join(first_page))
                        close_field(field_hwnd)
                        focus_control(4)
                        field_hwnd = expanded_field("ARP-список", cleaned_arp.replace("\r\n", "\n"))
                        write_clipboard(
                            arp_values + "Internet 192.0.2.3 0 0011.2233.4403 ARPA Vlan10\n"
                        )
                        keys(0x11, ord("V"))
                        close_field(field_hwnd)
                        copy_tool("Кандидатов по ARP: 249")
                        paste_control(4, arp_values)
                        copy_tool("Кандидатов по ARP: 250")
                        checks.append(
                            "Free IP expansion EXE: readonly candidate list copies exact IPs; expanded ARP edits normalize and update the calculation"
                        )
                        paste_control(2, ".33,.34,.50-.60,192.0.2.100-192.0.2.110")
                        copy_tool("Исключения охватывают: 24", "Кандидатов по ARP: 228")
                        paste_control(13, "3")  # Prev disabled; Next, jump entry, jump button.
                        focus_control(14)
                        keys(0x20)
                        copy_tool("Страница 3 / 3", "Кандидатов по ARP: 228")
                        write_clipboard("last free IP page sentinel")
                        focus_control(9)
                        keys(0x20)
                        last_page = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value.endswith("192.0.2.254")
                            else None
                        ).splitlines()
                        assert len(last_page) == 28
                        save_screenshot(hwnd, Path("smoke-results/free-ips-exclusions-night.png"))
                        checks.append(
                            "Free IP EXE: comma lists, short/full inclusive ranges and last-page jump/copy"
                        )
                        paste_control(2, ".80-.50")
                        assert_invalid_copy()
                        paste_control(2, ".33, .34")
                        copy_tool("Кандидатов по ARP: 250")
                        paste("0.0.0.0/1")
                        copy_tool("Подсеть: 0.0.0.0/1", "Кандидатов по ARP: 2130706430")
                        paste("192.0.2.0/24")
                        copy_tool("Кандидатов по ARP: 250")
                        checks.append(
                            "Free IP EXE: invalid exclusions clear stale output and recover; /1 calculates without enumerating the network"
                        )
                        paste_control(3, "192.0.2.3")
                        copy_tool(
                            "Проверка IPv4: 192.0.2.3",
                            "Результат: Кандидат на свободный по ARP",
                            "Кандидатов по ARP: 250",
                        )
                        for address in ("192.0.2.1", "192.0.2.2"):
                            paste_control(3, address)
                            copy_tool(f"Проверка IPv4: {address}", "Результат: Найден в ARP")
                        checks.append(
                            "Free IP address check EXE: exact ARP membership keeps present and incomplete neighbors unavailable; absent host becomes a candidate"
                        )
                        for address, status in (
                            ("192.0.2.33", "Исключён из назначения"),
                            ("192.0.2.34", "Исключён из назначения"),
                            ("192.0.2.0", "Адрес сети"),
                            ("192.0.2.255", "Broadcast"),
                            ("198.51.100.1", "Вне выбранной подсети"),
                        ):
                            paste_control(3, address)
                            copy_tool(
                                f"Проверка IPv4: {address}",
                                f"Результат: {status}",
                                "Кандидатов по ARP: 250",
                            )
                        checks.append(
                            "Free IP address check EXE: exclusions, network/broadcast and outside-subnet addresses are never candidates just because ARP lacks them"
                        )
                        paste_control(3, "192.0.2.3")
                        paste_control(
                            4, arp_values + "Internet 192.0.2.3 0 0011.2233.4403 ARPA Vlan10\n"
                        )
                        copy_tool(
                            "Проверка IPv4: 192.0.2.3",
                            "Результат: Найден в ARP",
                            "Кандидатов по ARP: 249",
                        )
                        paste_control(4, arp_values)
                        copy_tool(
                            "Результат: Кандидат на свободный по ARP", "Кандидатов по ARP: 250"
                        )
                        paste_control(2, ".33,.34,.3")
                        copy_tool("Результат: Исключён из назначения", "Кандидатов по ARP: 249")
                        paste_control(2, ".33,.34")
                        copy_tool(
                            "Результат: Кандидат на свободный по ARP", "Кандидатов по ARP: 250"
                        )
                        save_screenshot(hwnd, Path("smoke-results/free-ip-address-check-night.png"))
                        paste_control(3, "192.0.2.999")
                        query_error = copy_tool("Проверка IPv4: IPv4:", "Кандидатов по ARP: 250")
                        assert "Результат: Кандидат" not in query_error
                        paste_control(3, "192.0.2.3")
                        paste_control(4, "")
                        assert_invalid_copy()
                        paste_control(4, arp_values)
                        copy_tool(
                            "Результат: Кандидат на свободный по ARP", "Кандидатов по ARP: 250"
                        )
                        paste_control(3, "")
                        query_cleared = copy_tool("Кандидатов по ARP: 250")
                        assert "Проверка IPv4:" not in query_cleared
                        checks.append(
                            "Free IP address check EXE: ARP/exclusion edits recheck the retained query; empty ARP invalidates it and an invalid query preserves the candidate list"
                        )
                        keys(0x11, ord("8"))
                        assert_invalid_copy()
                        from mac_converter.cme_gui import EXAMPLE_CONFIG

                        cme_values = (
                            EXAMPLE_CONFIG.replace("description 31085", "description 32085")
                            + "ephone 38\n description FREE\n!\nephone 47\n description Example spare\n!\nephone-dn 48\n!\n"
                        )

                        def paste_cme_config(value):
                            keys(0x73)  # F4 focuses the configuration, independent of Tab order.
                            keys(0x11, ord("A"))
                            write_clipboard(value)
                            keys(0x11, ord("V"))

                        def read_cme_text(*fragments):
                            write_clipboard("CME selection sentinel")

                            def copied():
                                keys(0x11, ord("A"))
                                keys(0x11, ord("C"))
                                value = read_clipboard()
                                value = value.replace("\r\n", "\n") if value else ""
                                return (
                                    value
                                    if value and all(part in value for part in fragments)
                                    else None
                                )

                            return wait_until(copied)

                        def activate_cme_window(title):
                            window = wait_until(
                                lambda: find_window(isolated.resolve(), title + " - Network Tools")
                            )
                            user32.SetForegroundWindow(window)
                            wait_until(lambda: user32.GetForegroundWindow() == window)
                            return window

                        def return_to_cme(window):
                            keys(0x1B)
                            wait_until(lambda: not user32.IsWindowVisible(window))
                            user32.SetForegroundWindow(hwnd)
                            wait_until(lambda: user32.GetForegroundWindow() == hwnd)

                        def select_cme_search_kind(index, label):
                            def selected():
                                keys(0x1B)
                                select_choice(1, index)
                                focus_control(1)
                                keys(0x11, ord("A"))
                                keys(0x11, ord("C"))
                                return read_clipboard() == label

                            wait_until(selected)

                        def set_cme_bound(index, value):
                            def entered():
                                paste_control(index, value)
                                focus_control(index)
                                write_clipboard("CME bound readback sentinel")
                                keys(0x11, ord("A"))
                                keys(0x11, ord("C"))
                                return read_clipboard() == value

                            wait_until(entered)

                        def select_cme_free_kind(index, label):
                            def selected():
                                focus_control(0)
                                keys(0x10, 0x09)
                                keys(0x28)
                                keys(0x11, 0x24)
                                for _ in range(index):
                                    keys(0x28)
                                keys(0x0D)
                                focus_control(0)
                                keys(0x10, 0x09)
                                keys(0x11, ord("A"))
                                keys(0x11, ord("C"))
                                return read_clipboard() == label

                            wait_until(selected)

                        keys(0x74)  # F5 opens connection settings, no automatic network traffic.
                        ssh_window = activate_cme_window("SSH · Cisco CME")
                        save_screenshot(ssh_window, Path("smoke-results/cme-ssh.png"))
                        return_to_cme(ssh_window)
                        checks.append("CME SSH dialog opens and cancels without a connection")
                        paste_cme_config(cme_values)
                        paste("585")
                        cme_lookup = copy_tool(
                            "ephone 585: существует в конфигурации",
                            "button 1:85 -> ephone-dn 85",
                            "Описание (description): 32085",
                            "Телефонный номер (number): 31085",
                            "Модель (type): 7942",
                            "MAC-адрес аппарата: 0011.2233.4455",
                            "Если занято (busy): 31900",
                            "Если нет ответа (noan): 31901 timeout 20",
                        )
                        assert "Замечания по всей конфигурации" not in cme_lookup
                        save_screenshot(hwnd, Path("smoke-results/cme-lookup-night.png"))
                        checks.append(
                            "CME EXE: lookup maps phone/button/DN, preserves number and description and displays busy/no-answer forwarding without global warnings"
                        )
                        user32.ShowWindow(hwnd, 3)  # Maximize the actual main application.
                        wait_until(lambda: user32.IsZoomed(hwnd))
                        paste("585")
                        assert copy_tool("ephone 585: существует в конфигурации") == cme_lookup
                        save_screenshot(
                            hwnd, Path("smoke-results/cme-workspace-maximized-night.png")
                        )
                        checks.append(
                            "CME layout EXE: main window maximizes with the adjustable input/result workspace and retains the current report"
                        )
                        config_hwnd, input_area = cme_field(0)
                        before = window_bounds(config_hwnd)
                        area = window_bounds(input_area)
                        drag_pointer((area.left + area.right) // 2, area.bottom - 4, 0, 24)
                        after = window_bounds(config_hwnd)
                        assert after.bottom - after.top > before.bottom - before.top + 12
                        result_hwnd, result_area = cme_field(1)
                        before = window_bounds(result_hwnd)
                        area = window_bounds(result_area)
                        drag_pointer((area.left + area.right) // 2, area.top + 4, 0, -24)
                        after = window_bounds(result_hwnd)
                        assert after.bottom - after.top > before.bottom - before.top + 12
                        area = window_bounds(result_area)
                        drag_pointer(area.right - 4, (area.top + area.bottom) // 2, -120, 0)
                        narrower = window_bounds(result_hwnd)
                        assert narrower.right - narrower.left < after.right - after.left - 95
                        area = window_bounds(input_area)
                        before = window_bounds(config_hwnd)
                        drag_pointer(area.right - 4, area.bottom - 4, -90, 18)
                        after = window_bounds(config_hwnd)
                        assert after.right - after.left < before.right - before.left - 70
                        assert after.bottom - after.top > before.bottom - before.top + 8
                        save_screenshot(hwnd, Path("smoke-results/fields-resized-night.png"))
                        reset_field_width(result_area, result_hwnd, narrower.right - narrower.left)
                        assert copy_tool("ephone 585: существует в конфигурации") == cme_lookup
                        checks.append(
                            "Field resizing EXE: native mouse drags resize CUCME input and result vertically, horizontally and diagonally; double-click restores automatic width without changing data"
                        )
                        keys(0x75)
                        keys(0x11, 0x0D)
                        report_hwnd = activate_cme_window("Отчёт CUCME")
                        wait_until(lambda: user32.IsZoomed(report_hwnd))
                        assert copy_tool("ephone 585: существует в конфигурации") == cme_lookup
                        write_clipboard("readonly CME report sentinel")
                        keys(0x11, ord("V"))
                        assert copy_tool("ephone 585: существует в конфигурации") == cme_lookup
                        save_screenshot(report_hwnd, Path("smoke-results/cme-report-night.png"))
                        return_to_cme(report_hwnd)
                        checks.append(
                            "CME report EXE: local result expansion and Ctrl+Enter open a maximized readonly report with exact copy and Escape"
                        )
                        keys(0x73)  # F4, then expand the editable input.
                        keys(0x11, 0x0D)
                        input_hwnd = activate_cme_window("Конфигурация CUCME")
                        assert (
                            read_cme_text("telephony-service", "Example Alex Office") == cme_values
                        )
                        changed_cme = cme_values.replace(
                            "call-forward busy 31900", "call-forward busy 31999"
                        )
                        keys(0x11, ord("A"))
                        write_clipboard(changed_cme)
                        keys(0x11, ord("V"))
                        save_screenshot(
                            input_hwnd, Path("smoke-results/cme-config-editor-night.png")
                        )
                        return_to_cme(input_hwnd)
                        copy_tool("Если занято (busy): 31999")
                        keys(0x73)
                        assert read_cme_text("call-forward busy 31999") == changed_cme
                        paste_cme_config(cme_values)
                        paste("585")
                        assert copy_tool("Если занято (busy): 31900") == cme_lookup
                        checks.append(
                            "CME input EXE: F4/Ctrl+Enter expand an editable configuration, edits synchronize back and preserve exact input after closing"
                        )
                        keys(0x77)  # F8 diagnostics, separate from the report.
                        notes_hwnd = activate_cme_window("Замечания CUCME")
                        notes = read_cme_text(
                            "ephone 38 существует",
                            "Описание (description): FREE",
                            "Телефонный номер (number): 31085",
                            "Описание (description): 32085",
                        )
                        assert "number задаёт телефонный номер" in notes
                        write_clipboard("readonly notes sentinel")
                        keys(0x11, ord("V"))
                        assert read_cme_text("ephone 38 существует") == notes
                        save_screenshot(notes_hwnd, Path("smoke-results/cme-notes-night.png"))
                        return_to_cme(notes_hwnd)
                        checks.append(
                            "CME notes EXE: F8 opens separate maximized readonly diagnostics containing FREE description, actual differing fields and explanations"
                        )
                        select_cme_search_kind(2, "Номер ephone-dn")
                        paste("85")
                        copy_tool(
                            "ephone 585: существует в конфигурации", "ephone-dn 85: существует"
                        )
                        select_cme_search_kind(3, "Телефон")
                        paste("32085")
                        copy_tool("ephone 585: существует", "Описание (description): 32085")
                        select_cme_search_kind(4, "Имя / label")
                        paste("Example A.")
                        copy_tool("Имя (name): Example Alex; подпись (label): Example A.")
                        paste("office")
                        copy_tool("Example Alex Office", "button 1:85")
                        checks.append(
                            "CME EXE: DN, description telephone and partial name/label/phone-description queries retain all mapping fields"
                        )
                        focus_control(0)
                        keys(0x10, 0x09)
                        keys(0x20)  # Free mode.
                        set_cme_bound(0, "46")
                        set_cme_bound(1, "49")
                        pair_report = copy_tool("Номера секций 46-49", "47\t✗ 47", "48\t✓ 48")
                        keys(0x75)  # F6 focuses the real table, not its hidden text export.
                        table_text = read_cme_text(
                            "Номер\tephone\tephone-dn", "46\t✓ 46", "47\t✗ 47", "48\t✓ 48"
                        )
                        rows = table_text.splitlines()
                        assert [row.split("\t")[0] for row in rows[1:]] == ["46", "49", "47", "48"]
                        assert rows[3].split("\t")[2].startswith("✓ 47")
                        assert rows[4].split("\t")[2].startswith("✗ 48")
                        save_screenshot(hwnd, Path("smoke-results/cme-pairs-night.png"))
                        keys(0x11, 0x0D)
                        report_hwnd = activate_cme_window("Отчёт CUCME")
                        assert copy_tool("Номера секций 46-49") == pair_report
                        assert read_cme_text("Номер\tephone\tephone-dn", "47\t✗ 47") == table_text
                        save_screenshot(
                            report_hwnd, Path("smoke-results/cme-pairs-expanded-night.png")
                        )
                        return_to_cme(report_hwnd)
                        checks.append(
                            "CME table EXE: native Treeview and expanded view align both-free and independently occupied ephone/DN cells; selection copies TSV"
                        )
                        # From the first bound, Shift+Tab reaches Resource, then the filter.
                        for index, expected in (
                            (1, ["46", "49"]),
                            (2, ["47", "48"]),
                            (0, ["46", "49", "47", "48"]),
                        ):
                            focus_control(0)
                            keys(0x10, 0x09)
                            keys(0x10, 0x09)
                            keys(0x28)
                            keys(0x11, 0x24)
                            for _ in range(index):
                                keys(0x28)
                            keys(0x0D)
                            keys(0x75)
                            filtered = read_cme_text("Номер\tephone\tephone-dn")
                            assert [
                                row.split("\t")[0] for row in filtered.splitlines()[1:]
                            ] == expected
                        checks.append(
                            "CME filters EXE: free pairs and partial pairs can be isolated and the grouped view restored"
                        )
                        set_cme_bound(0, "584")
                        set_cme_bound(1, "586")
                        mac_report = copy_tool(
                            "Номера секций 584-586", "MAC ephone", "0011.2233.4455"
                        )
                        keys(0x75)
                        mac_table = read_cme_text(
                            "Номер\tephone\tephone-dn\tMAC ephone", "585\t✗ 585"
                        )
                        mac_rows = mac_table.splitlines()
                        assert len(mac_rows) == 4
                        assert mac_rows[3].split("\t")[3] == "0011.2233.4455"
                        assert mac_rows[1].split("\t")[3] == mac_rows[2].split("\t")[3] == "-"
                        keys(0x23)  # End: both-unavailable ephone is the last row.
                        mac_body, _ = cme_field(1)
                        mac_bounds = window_bounds(mac_body)
                        assert mac_bounds.bottom - mac_bounds.top >= 140, (
                            "Compact CUCME table has no room for its headings and MAC rows"
                        )
                        save_screenshot(hwnd, Path("smoke-results/cme-mac-table-night.png"))
                        keys(0x11, 0x0D)
                        report_hwnd = activate_cme_window("Отчёт CUCME")
                        assert copy_tool("MAC ephone", "0011.2233.4455") == mac_report
                        assert read_cme_text("Номер\tephone\tephone-dn\tMAC ephone") == mac_table
                        save_screenshot(
                            report_hwnd, Path("smoke-results/cme-mac-expanded-night.png")
                        )
                        return_to_cme(report_hwnd)
                        checks.append(
                            "CME MAC EXE: ephone MAC column is present in the native and expanded tables and TSV; uncreated ephones have no invented address"
                        )
                        set_cme_bound(0, "1")
                        set_cme_bound(1, "1000")
                        copy_tool("Номера секций 1-1000", "Страница 1 / 10")
                        keys(0x75)
                        for _ in range(3):
                            keys(0x09)  # Table, report, all rows, Next (Previous disabled).
                        keys(0x20)
                        copy_tool("Страница 2 / 10")
                        checks.append(
                            "CME table EXE: a thousand section numbers use ten bounded pages and the Next action updates the report"
                        )
                        select_cme_free_kind(1, "Телефонные номера")
                        set_cme_bound(0, "31084")
                        set_cme_bound(1, "31086")
                        copy_tool("Свободные телефонные номера: 2")
                        keys(0x75)
                        keys(0x09)
                        keys(0x09)  # Output, Copy report, All numbers.
                        keys(0x20)
                        wait_until(
                            lambda: (value := read_clipboard()) is not None
                            and value.replace("\r\n", "\n") == "31084\n31086"
                        )
                        set_cme_bound(0, "bad")
                        assert_invalid_copy()
                        checks.append(
                            "CME EXE: free telephone mode retains numeric copy and invalid ranges disable stale copying"
                        )
                        limited_cme = (
                            cme_values
                            + "voice register global\n max-dn 20\n!\nephone-template 1\n codec g711ulaw\n!\n"
                        )
                        paste_cme_config(limited_cme)
                        select_cme_free_kind(0, "ephone / ephone-dn")
                        set_cme_bound(0, "46")
                        set_cme_bound(1, "49")
                        copy_tool("Номера секций 46-49", "47\t✗ 47", "48\t✓ 48")
                        select_cme_free_kind(1, "Телефонные номера")
                        assert_invalid_copy()
                        keys(0x77)
                        notes_hwnd = activate_cme_window("Замечания CUCME")
                        read_cme_text(
                            "Это ограничение приложения, а не ошибка конфига",
                            "Выберите «ephone / ephone-dn»",
                            "voice register global (строка",
                        )
                        save_screenshot(notes_hwnd, Path("smoke-results/cme-limit-notes-night.png"))
                        return_to_cme(notes_hwnd)
                        checks.append(
                            "CME limit EXE: SIP/templates allow section tables; telephone limitations show an actionable explanation with source lines in separate notes"
                        )
                        paste_cme_config(cme_values.replace("button 1:85", "button bad"))
                        assert_invalid_copy()
                        keys(0x77)
                        notes_hwnd = activate_cme_window("Замечания CUCME")
                        read_cme_text("Текст строки", "button bad", "Исправьте указанную строку")
                        return_to_cme(notes_hwnd)
                        paste_cme_config(cme_values)
                        # Return to search using the radios above the first range bound.
                        focus_control(0)
                        for _ in range(3):
                            keys(0x10, 0x09)
                        keys(0x20)
                        select_cme_search_kind(1, "Номер ephone")
                        paste("585")
                        assert copy_tool("ephone 585: существует в конфигурации") == cme_lookup
                        keys(0x73)
                        assert read_cme_text("button 1:85") == cme_values
                        # From the config: expand, paste, Clear.
                        for _ in range(3):
                            keys(0x10, 0x09)
                        keys(0x20)
                        assert_invalid_copy()
                        paste_cme_config(cme_values)
                        copy_tool("ephone 585: существует в конфигурации")
                        checks.append(
                            "CME EXE: physical parse errors are explained in notes; correction, explicit Clear and repaste preserve configuration semantics"
                        )
                        user32.ShowWindow(
                            hwnd, 9
                        )  # Restore the default app size for the other tools.
                        # These are disposable test secrets; never print or capture them unmasked.
                        keys(0x11, ord("6"))
                        password_test_started = True
                        assert_invalid_copy()
                        focus_control(7)  # Length, symbols, four groups, exclusions, Generate.
                        keys(0x20)
                        write_clipboard("password copy sentinel")
                        keys(0x11, 0x10, ord("C"))
                        generated = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value != "password copy sentinel"
                            else None
                        )
                        from mac_converter.passwords import PasswordOptions

                        groups = PasswordOptions().groups()
                        assert len(generated) == 20
                        assert all(set(generated) & set(group) for group in groups)
                        assert set(generated) <= set("".join(groups))
                        save_screenshot(hwnd, Path("smoke-results/passwords-night.png"))
                        checks.append(
                            "Passwords: default length 20, required groups/exclusions, masked output and Copy"
                        )
                        focus_control(7)
                        keys(0x20)
                        write_clipboard("regenerate sentinel")
                        keys(0x11, 0x10, ord("C"))
                        second = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value != "regenerate sentinel"
                            else None
                        )
                        assert len(second) == 20 and second != generated
                        checks.append("Passwords: Generate again produces a fresh random result")
                        # Wait for real app timer, pumping Windows messages for clipboard ownership.
                        wait_until(lambda: read_clipboard() is None, timeout=40)
                        checks.append(
                            "Passwords: actual 30-second clipboard timer clears its own value"
                        )
                        paste("24")
                        assert_invalid_copy()
                        focus_control(7)
                        keys(0x20)
                        write_clipboard("length sentinel")
                        keys(0x11, 0x10, ord("C"))
                        resized = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value != "length sentinel"
                            else None
                        )
                        assert len(resized) == 24
                        write_clipboard("replacement clipboard content")
                        checks.append(
                            "Passwords: policy change clears old output; generation respects length 24"
                        )
                        # Clear must preserve the replacement content.
                        focus_control(10)  # Length … Generate, result, Copy, Clear.
                        keys(0x20)
                        assert read_clipboard() == "replacement clipboard content"
                        checks.append(
                            "Passwords: Clear removes output and preserves another clipboard value"
                        )
                        paste("7")
                        assert_invalid_copy()
                        paste("20")
                        checks.append("Passwords: invalid length disables copying and recovers")

                        from mac_converter.passwords import DEFAULT_SYMBOLS

                        paste_control(1, "!@")
                        focus_control(8)  # The enabled Reset button adds one Tab stop.
                        keys(0x20)
                        write_clipboard("custom symbols sentinel")
                        keys(0x11, 0x10, ord("C"))
                        custom = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value != "custom symbols sentinel"
                            else None
                        )
                        custom_groups = PasswordOptions(symbol_chars="!@").groups()
                        assert len(custom) == 20
                        assert all(set(custom) & set(group) for group in custom_groups)
                        assert set(custom) <= set("".join(custom_groups))
                        save_screenshot(hwnd, Path("smoke-results/passwords-custom-night.png"))
                        focus_control(2)  # Length, symbols, Reset.
                        keys(0x20)
                        focus_control(1)
                        keys(0x11, ord("A"))
                        keys(0x11, ord("C"))
                        wait_until(lambda: read_clipboard() == DEFAULT_SYMBOLS)
                        assert_invalid_copy()
                        checks.append(
                            "Passwords: keyboard Reset restores the exact default symbols and clears stale output"
                        )
                        paste_control(1, "letters")
                        assert_invalid_copy()
                        focus_control(2)
                        keys(0x20)
                        focus_control(7)  # Reset is disabled again and skipped by Tab.
                        keys(0x20)
                        write_clipboard("reset recovery sentinel")
                        keys(0x11, 0x10, ord("C"))
                        restored = wait_until(
                            lambda: value
                            if (value := read_clipboard()) and value != "reset recovery sentinel"
                            else None
                        )
                        assert len(restored) == 20
                        assert all(set(restored) & set(group) for group in groups)
                        assert set(restored) <= set("".join(groups))
                        save_screenshot(hwnd, Path("smoke-results/passwords-night.png"))
                        checks.append(
                            "Passwords: Reset recovers invalid symbols and generates with the default policy"
                        )

                        for tool, help_name in (
                            (4, "Маршруты"),
                            (5, "ACL"),
                            (6, "Пароли"),
                            (7, "Свободные IP"),
                            (8, "CUCME"),
                        ):
                            keys(0x11, ord(str(tool)))
                            keys(0x70)  # F1.
                            help_hwnd = wait_until(
                                lambda: find_window(isolated.resolve(), f"Помощь - {help_name}")
                            )
                            user32.SetForegroundWindow(help_hwnd)
                            wait_until(lambda: user32.GetForegroundWindow() == help_hwnd)
                            write_clipboard("help copy sentinel")

                            def copied_help():
                                # Foreground activation can precede Tk's after_idle text focus.
                                # Retry the same user action; keep all content assertions below.
                                keys(0x11, ord("A"))
                                keys(0x11, ord("C"))
                                value = read_clipboard()
                                return value if value and "Как использовать" in value else None

                            help_text = wait_until(copied_help)
                            assert "Пример" in help_text and "Что учитывать" in help_text
                            if tool == 4:
                                assert "10.20.30.0/24" in help_text and "[LPM]" in help_text
                            elif tool == 5:
                                assert (
                                    "permit/deny" in help_text
                                    and "ACL ответа" in help_text
                                    and "0.0.255.254" in help_text
                                )
                            elif tool == 7:
                                assert (
                                    ".33" in help_text
                                    and "250" in help_text
                                    and "IPAM/DHCP" in help_text
                                )
                            elif tool == 8:
                                assert (
                                    "ephone-dn" in help_text
                                    and "description" in help_text
                                    and "max-ephones" in help_text
                                )
                            save_screenshot(help_hwnd, Path(f"smoke-results/help-tool-{tool}.png"))
                            keys(0x1B)  # Escape.
                            wait_until(lambda: not user32.IsWindowVisible(help_hwnd))
                            user32.SetForegroundWindow(hwnd)
                            wait_until(lambda: user32.GetForegroundWindow() == hwnd)
                        checks.append(
                            "Context help: F1, route/ACL/password/free-IP/CUCME examples, readonly copy and Escape"
                        )
                        keys(0x11, ord("6"))
                        paste("20")
                        focus_control(7)
                        keys(0x20)
                        write_clipboard("close copy sentinel")
                        keys(0x11, 0x10, ord("C"))
                        wait_until(
                            lambda: (value := read_clipboard()) and value != "close copy sentinel"
                        )
                        expect_clipboard_clear_on_close = True

                    except BaseException as error:
                        target = Path("smoke-results")
                        target.mkdir(exist_ok=True)
                        windows = describe_windows(isolated.resolve())
                        if password_test_started:
                            for window in windows:
                                window["text"] = ["<redacted: password test>"]
                        diagnostic = {
                            "error": str(error),
                            "process_exit": process.poll(),
                            "windows": windows,
                            "clipboard": "<redacted: password test>"
                            if password_test_started
                            else read_clipboard(),
                            "completed_checks": checks,
                            "execution_tokens": execution_tokens,
                        }
                        (target / "failure.json").write_text(
                            json.dumps(diagnostic, indent=2), encoding="utf-8"
                        )
                        print(f"EXE smoke failure: {json.dumps(diagnostic)}", flush=True)
                        if windows:
                            try:
                                save_screenshot(windows[0]["hwnd"], target / "failure.png")
                            except Exception as capture_error:
                                print(
                                    f"Failure screenshot unavailable: {capture_error}", flush=True
                                )
                        raise
                    finally:
                        failed = sys.exc_info()[0] is not None
                        if hwnd:
                            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)
                        try:
                            if not failed and expect_clipboard_clear_on_close:
                                assert read_clipboard() is None, (
                                    "Close did not clear its password from clipboard"
                                )
                                checks.append(
                                    "Passwords: window close clears owned clipboard before process exit"
                                )
                            if not failed:
                                assert process.returncode == 0, (
                                    f"EXE exited with {process.returncode}"
                                )
                        finally:
                            if isinstance(process, LimitedProcess):
                                process.close()
            checks.append("Close and restart: exit code 0")
            assert list(application.iterdir()) == [isolated], "EXE wrote files beside itself"
            checks.append("Portable application folder still contains only the EXE")
    finally:
        if previous_text is not None:
            write_clipboard(previous_text)
        user32.DestroyWindow(owner)
    return checks, execution_tokens


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Run this harness with Windows Python on an interactive desktop")
    binary = args.binary.resolve()
    checks = verify_binary(binary)
    ui_checks, execution_tokens = run_ui_checks(binary)
    checks.extend(ui_checks)
    report = {
        "binary": binary.name,
        "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "passed": True,
        "environment": {"python": sys.version, "platform": sys.platform},
        "checks": checks,
        "execution_tokens": execution_tokens,
        "limit": "Tested on a Windows runner using a non-elevated medium token; clean Windows client, Defender and SmartScreen behavior are not covered.",
    }
    target = Path("smoke-results")
    target.mkdir(exist_ok=True)
    (target / "windows-exe.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"EXE smoke: {len(checks)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
