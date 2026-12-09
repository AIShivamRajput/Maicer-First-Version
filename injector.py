"""Paste recognized text into the currently focused Windows application."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass

import pyperclip
from pynput.keyboard import Controller, Key


@dataclass(frozen=True)
class WindowContext:
    hwnd: int
    process_name: str
    title: str

    @property
    def is_code_target(self) -> bool:
        code_processes = {
            "code.exe",
            "cursor.exe",
            "pycharm64.exe",
            "windowsterminal.exe",
            "powershell.exe",
            "pwsh.exe",
            "cmd.exe",
        }
        return self.process_name.casefold() in code_processes

    @property
    def file_extension(self) -> str | None:
        match = re.search(r"\.([A-Za-z0-9]{1,10})(?=$|[\s\-\]])", self.title)
        return f".{match.group(1).lower()}" if match else None

    def is_same_window(self, other: WindowContext) -> bool:
        return (
            self.hwnd == other.hwnd
            and self.process_name.casefold() == other.process_name.casefold()
            and self.title == other.title
        )


def get_active_window_context() -> WindowContext:
    """Return foreground HWND, executable name, and title using pywin32."""
    import win32api
    import win32con
    import win32gui
    import win32process

    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        raise RuntimeError("There is no active application window.")
    title = win32gui.GetWindowText(hwnd)
    _, process_id = win32process.GetWindowThreadProcessId(hwnd)
    process = win32api.OpenProcess(
        win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ,
        False,
        process_id,
    )
    try:
        image_path = win32process.GetModuleFileNameEx(process, 0)
    finally:
        win32api.CloseHandle(process)
    return WindowContext(hwnd, os.path.basename(image_path), title)


def capture_selected_text(context: WindowContext) -> str | None:
    """Copy a current selection, detect a real clipboard change, then restore text."""
    if context.process_name.casefold() in {
        "windowsterminal.exe",
        "powershell.exe",
        "pwsh.exe",
        "cmd.exe",
    }:
        return None

    import win32clipboard

    keyboard = Controller()
    try:
        original_clipboard = pyperclip.paste()
    except pyperclip.PyperclipException:
        original_clipboard = ""

    sequence_before = win32clipboard.GetClipboardSequenceNumber()
    copied_text = ""
    try:
        with keyboard.pressed(Key.ctrl):
            keyboard.press("c")
            keyboard.release("c")
        time.sleep(0.1)
        copied_text = pyperclip.paste()
        has_new_clipboard_data = (
            win32clipboard.GetClipboardSequenceNumber() != sequence_before
        )
    finally:
        pyperclip.copy(original_clipboard)

    return copied_text if has_new_clipboard_data and copied_text else None


def inject_text(text: str, expected_window: WindowContext) -> None:
    if not text:
        return

    active_window = get_active_window_context()
    if not expected_window.is_same_window(active_window):
        raise RuntimeError(
            "The active window changed while Maicer was processing; text was not pasted."
        )

    keyboard = Controller()
    try:
        original_clipboard = pyperclip.paste()
    except pyperclip.PyperclipException:
        original_clipboard = ""

    try:
        pyperclip.copy(text)
        with keyboard.pressed(Key.ctrl):
            keyboard.press("v")
            keyboard.release("v")
        time.sleep(0.1)
    finally:
        pyperclip.copy(original_clipboard)
