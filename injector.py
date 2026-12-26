"""Paste recognized text into the currently focused Windows application."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass

import pyperclip
from pynput.keyboard import Controller, Key

logger = logging.getLogger(__name__)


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


@dataclass(frozen=True)
class _LastPaste:
    text: str
    cursor_length: int
    context: WindowContext
    indentation: str
    followup: bool


_last_paste: _LastPaste | None = None
_last_paste_lock = threading.Lock()


def _same_window_handle(left: WindowContext, right: WindowContext) -> bool:
    return (
        left.hwnd == right.hwnd
        and left.process_name.casefold() == right.process_name.casefold()
    )


def get_last_pasted_text(expected_window: WindowContext) -> str | None:
    with _last_paste_lock:
        last_paste = _last_paste
    if (
        last_paste
        and last_paste.followup
        and _same_window_handle(last_paste.context, expected_window)
    ):
        return last_paste.text
    return None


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

    try:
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
    except Exception:
        logger.exception("Could not capture selected text")
        raise

    return copied_text if has_new_clipboard_data and copied_text else None


def _read_cursor_indentation(keyboard: Controller, original_clipboard: str) -> str:
    import win32clipboard

    sequence_before = win32clipboard.GetClipboardSequenceNumber()
    selection_created = False
    try:
        keyboard.press(Key.shift)
        try:
            keyboard.press(Key.home)
            keyboard.release(Key.home)
        finally:
            keyboard.release(Key.shift)
        with keyboard.pressed(Key.ctrl):
            keyboard.press("c")
            keyboard.release("c")
        time.sleep(0.05)
        if win32clipboard.GetClipboardSequenceNumber() == sequence_before:
            return ""
        prefix = pyperclip.paste()
        selection_created = not prefix.endswith(("\n", "\r"))
        return re.match(r"[ \t]*", prefix).group()
    finally:
        if selection_created:
            keyboard.press(Key.right)
            keyboard.release(Key.right)
        pyperclip.copy(original_clipboard)


def _select_previous_paste(keyboard: Controller, last_paste: _LastPaste) -> None:
    try:
        _select_text_and_verify(keyboard, last_paste.text, last_paste.cursor_length)
    except Exception:
        logger.exception("Could not select the previous pasted block")
        raise


def _select_text_and_verify(
    keyboard: Controller, expected_text: str, cursor_length: int
) -> None:
    selection_started = False
    try:
        keyboard.press(Key.shift)
        selection_started = True
        try:
            for _ in range(cursor_length):
                keyboard.press(Key.left)
                keyboard.release(Key.left)
        finally:
            keyboard.release(Key.shift)
        with keyboard.pressed(Key.ctrl):
            keyboard.press("c")
            keyboard.release("c")
        time.sleep(0.05)
        selected_text = pyperclip.paste().replace("\r\n", "\n").replace("\r", "\n")
        normalized_expected = expected_text.replace("\r\n", "\n").replace("\r", "\n")
        if selected_text != normalized_expected:
            raise RuntimeError(
                "The cursor moved since the previous code block was pasted; "
                "the existing text was not replaced."
            )
    except Exception:
        if selection_started:
            keyboard.press(Key.right)
            keyboard.release(Key.right)
        raise


def _press_character(keyboard: Controller, character: str) -> None:
    if character == "\n":
        key = Key.enter
    elif character == "\t":
        key = Key.tab
    else:
        keyboard.type(character)
        return
    keyboard.press(key)
    keyboard.release(key)


class StreamingTextInjector:
    def __init__(
        self,
        expected_window: WindowContext,
        *,
        replace_last: bool = False,
        track_for_followup: bool = False,
        indent_code: bool = False,
    ) -> None:
        self._expected_window = expected_window
        self._replace_last = replace_last
        self._track_for_followup = track_for_followup
        self._keyboard = Controller()
        try:
            self._original_clipboard = pyperclip.paste()
        except pyperclip.PyperclipException:
            self._original_clipboard = ""
        self._last_paste = None
        self._replacement_started = False
        self._indentation = ""
        if not _same_window_handle(expected_window, get_active_window_context()):
            raise RuntimeError("The active window changed before text insertion started.")
        if replace_last:
            with _last_paste_lock:
                self._last_paste = _last_paste
            if (
                not self._last_paste
                or not _same_window_handle(self._last_paste.context, expected_window)
            ):
                raise RuntimeError("The previous code block is no longer available to replace.")
            self._indentation = self._last_paste.indentation
        elif indent_code:
            try:
                self._indentation = _read_cursor_indentation(
                    self._keyboard, self._original_clipboard
                )
            except Exception:
                logger.exception("Could not read the cursor line indentation")
                self._indentation = ""
        self._full_text = ""
        self._typed_text = ""
        self._failed_character: str | None = None
        self._typing_error: Exception | None = None
        self._finished = False
        self._at_line_start = False
        self._first_line = True
        self._pending_whitespace = ""

    def write(self, token: str) -> None:
        if self._finished or not token:
            return
        self._ensure_active_window()
        if self._replace_last and not self._replacement_started:
            _select_previous_paste(self._keyboard, self._last_paste)
            self._replacement_started = True

        for character in token.replace("\r\n", "\n").replace("\r", "\n"):
            if character.isspace():
                self._pending_whitespace += character
            else:
                self._emit_pending_whitespace()
                self._emit_character(character)

    def _emit_pending_whitespace(self) -> None:
        pending, self._pending_whitespace = self._pending_whitespace, ""
        for character in pending:
            self._emit_character(character)

    def _emit_character(self, character: str) -> None:
        if character == "\n":
            self._full_text += character
            self._type_or_record(character)
            self._at_line_start = True
            self._first_line = False
            return
        if self._at_line_start and self._indentation:
            self._full_text += self._indentation
            for indent_character in self._indentation:
                self._type_or_record(indent_character)
        self._at_line_start = False
        if self._first_line and self._indentation and character in " \t":
            return
        self._first_line = False
        self._full_text += character
        self._type_or_record(character)

    def _type_or_record(self, character: str) -> None:
        if self._typing_error:
            return
        try:
            _press_character(self._keyboard, character)
            self._typed_text += character
        except Exception as error:
            logger.exception("Simulated text entry failed; switching to clipboard paste")
            self._typing_error = error
            self._failed_character = character

    def _format_text(self, text: str) -> str:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        if not self._indentation:
            return normalized
        lines = normalized.split("\n")
        lines[0] = lines[0].lstrip(" \t")
        return "\n".join(
            [lines[0], *(f"{self._indentation}{line}" if line else "" for line in lines[1:])]
        )

    def _ensure_active_window(self) -> None:
        if not _same_window_handle(self._expected_window, get_active_window_context()):
            raise RuntimeError(
                "The active window changed while Maicer was streaming; "
                "text entry was stopped."
            )

    def _paste_clipboard(self, text: str) -> None:
        pyperclip.copy(text)
        with self._keyboard.pressed(Key.ctrl):
            self._keyboard.press("v")
            self._keyboard.release("v")
        time.sleep(0.1)

    def _replace_partial(self, full_text: str) -> None:
        if self._replace_last and not self._replacement_started:
            _select_previous_paste(self._keyboard, self._last_paste)
            self._replacement_started = True
        candidates = [self._typed_text]
        if self._failed_character:
            candidates.append(self._typed_text + self._failed_character)
        if self._replacement_started and not self._typed_text:
            self._paste_clipboard(full_text)
            return
        if not self._typed_text:
            self._paste_clipboard(full_text)
            return

        for candidate in dict.fromkeys(candidates):
            try:
                _select_text_and_verify(self._keyboard, candidate, len(candidate))
                self._paste_clipboard(full_text)
                return
            except RuntimeError:
                continue
        raise RuntimeError(
            "Could not safely replace the partially streamed text; "
            "the clipboard fallback was not applied."
        )

    def finish(self, text: str) -> int:
        if self._finished:
            return 0
        if not text:
            self._finished = True
            self._restore_clipboard()
            return 0
        try:
            self._ensure_active_window()
            full_text = self._format_text(text)
            if not self._full_text or self._typing_error or self._full_text != full_text:
                self._replace_partial(full_text)
            self._remember(full_text)
            self._finished = True
            return len(full_text)
        except Exception:
            logger.exception("Could not finish streamed text insertion")
            raise
        finally:
            self._restore_clipboard()

    def abort(self) -> None:
        if self._finished:
            return
        self._finished = True
        try:
            active_window_matches = _same_window_handle(
                self._expected_window, get_active_window_context()
            )
        except Exception:
            active_window_matches = False
        if not active_window_matches:
            self._restore_clipboard()
            return
        try:
            if self._replace_last and self._last_paste and self._typed_text:
                self._replace_partial(self._last_paste.text)
            elif self._replacement_started and not self._typed_text:
                self._keyboard.press(Key.right)
                self._keyboard.release(Key.right)
            elif self._typed_text:
                _select_text_and_verify(self._keyboard, self._typed_text, len(self._typed_text))
                self._keyboard.press(Key.backspace)
                self._keyboard.release(Key.backspace)
        except Exception:
            logger.exception("Could not remove partial streamed text")
        finally:
            self._restore_clipboard()

    def _remember(self, text: str) -> None:
        global _last_paste

        with _last_paste_lock:
            _last_paste = _LastPaste(
                text,
                len(text),
                self._expected_window,
                self._indentation,
                self._track_for_followup,
            )

    def _restore_clipboard(self) -> None:
        try:
            pyperclip.copy(self._original_clipboard)
        except Exception:
            logger.exception("Could not restore the clipboard after text insertion")


def undo_last_paste(
    expected_window: WindowContext, expected_character_count: int | None = None
) -> int:
    global _last_paste

    active_window = get_active_window_context()
    if not _same_window_handle(expected_window, active_window):
        raise RuntimeError("The active window changed; the last paste was not undone.")
    with _last_paste_lock:
        last_paste = _last_paste
    if not last_paste or not _same_window_handle(last_paste.context, expected_window):
        raise RuntimeError("There is no recent Maicer paste to undo.")
    if (
        expected_character_count is not None
        and expected_character_count != last_paste.cursor_length
    ):
        raise RuntimeError("The last pasted text no longer matches the tracked character count.")

    original_clipboard = pyperclip.paste()
    keyboard = Controller()
    try:
        _select_previous_paste(keyboard, last_paste)
        keyboard.press(Key.backspace)
        keyboard.release(Key.backspace)
    except Exception:
        logger.exception("Could not undo the last pasted text")
        raise
    finally:
        pyperclip.copy(original_clipboard)
    with _last_paste_lock:
        _last_paste = None
    return last_paste.cursor_length


def _indent_code(text: str, indentation: str) -> str:
    if not indentation:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines:
        lines[0] = lines[0].lstrip(" \t")
    return "\n".join(
        [lines[0], *(f"{indentation}{line}" if line else "" for line in lines[1:])]
    )


def inject_text(
    text: str,
    expected_window: WindowContext,
    *,
    replace_last: bool = False,
    track_for_followup: bool = False,
    indent_code: bool = False,
) -> int:
    global _last_paste

    if not text:
        return 0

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
        last_paste = None
        if replace_last:
            with _last_paste_lock:
                last_paste = _last_paste
            if not last_paste or not last_paste.context.is_same_window(expected_window):
                raise RuntimeError("The previous code block is no longer available to replace.")
            _select_previous_paste(keyboard, last_paste)
            indentation = last_paste.indentation
        elif indent_code:
            indentation = _read_cursor_indentation(keyboard, original_clipboard)
        else:
            indentation = ""
        pasted_text = _indent_code(text, indentation) if (indent_code or replace_last) else text
        try:
            pyperclip.copy(pasted_text)
            with keyboard.pressed(Key.ctrl):
                keyboard.press("v")
                keyboard.release("v")
            time.sleep(0.1)
        finally:
            pyperclip.copy(original_clipboard)
    except Exception:
        logger.exception("Could not inject text into the active window")
        raise
    with _last_paste_lock:
        _last_paste = _LastPaste(
            pasted_text,
            len(pasted_text),
            expected_window,
            indentation,
            track_for_followup,
        )
    return len(pasted_text)
