"""Windows tray application entry point."""

from __future__ import annotations

import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageTk
from pynput import keyboard
import sounddevice as sd

from audio_hotkey import AudioHotkey
from model_manager import ModelManager

logger = logging.getLogger(__name__)


class MaicerApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Maicer")
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.models = ModelManager()
        self.plain_dictation = threading.Event()
        self.plain_dictation.set()
        self._current_status = "idle"
        self.hotkey: AudioHotkey | None = None
        self._engine = None
        self.tray = None
        self._settings_window = None
        self._create_status_dot()
        self._create_progress_window()
        self.root.after(80, self._drain_events)
        self._start_tray()
        threading.Thread(target=self._prepare_models, daemon=True).start()

    def run(self) -> None:
        self.root.mainloop()

    def _create_status_dot(self) -> None:
        self.dot = tk.Toplevel(self.root)
        self.dot.withdraw()
        self.dot.overrideredirect(True)
        self.dot.attributes("-topmost", True)
        self.dot.configure(bg="#202124")
        try:
            self.dot.attributes("-transparentcolor", "#202124")
        except tk.TclError:
            pass
        if sys.platform == "win32":
            import win32con
            import win32gui

            hwnd = self.dot.winfo_id()
            extended_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(
                hwnd,
                win32con.GWL_EXSTYLE,
                extended_style | win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOOLWINDOW,
            )
        self.indicator_label = tk.Label(
            self.dot, bg="#202124", borderwidth=0, highlightthickness=0
        )
        self.indicator_label.pack()
        self.preview_window = tk.Toplevel(self.root)
        self.preview_window.withdraw()
        self.preview_window.overrideredirect(True)
        self.preview_window.attributes("-topmost", True)
        self.preview_window.configure(bg="#202124")
        self.preview_label = tk.Label(
            self.preview_window,
            text="",
            justify="left",
            anchor="w",
            wraplength=900,
            bg="#202124",
            fg="#ffffff",
            font=("Segoe UI", 12),
        )
        self.preview_label.pack(fill="both", expand=True, padx=14, pady=10)
        self.preview_window.geometry(
            f"900x64+{(self.root.winfo_screenwidth() - 900) // 2}+42"
        )
        if sys.platform == "win32":
            import win32con
            import win32gui

            hwnd = self.preview_window.winfo_id()
            extended_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(
                hwnd,
                win32con.GWL_EXSTYLE,
                extended_style | win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOOLWINDOW,
            )
        self._set_status("idle")

    def _create_progress_window(self) -> None:
        self.progress_window = tk.Toplevel(self.root)
        self.progress_window.title("Preparing Maicer")
        self.progress_window.resizable(False, False)
        self.progress_window.protocol("WM_DELETE_WINDOW", self.progress_window.withdraw)
        frame = ttk.Frame(self.progress_window, padding=16)
        frame.pack(fill="both", expand=True)
        self.progress_label = ttk.Label(frame, text="Preparing local models...")
        self.progress_label.pack(anchor="w", fill="x", pady=(0, 10))
        self.progress_bar = ttk.Progressbar(frame, length=360, mode="determinate", maximum=100)
        self.progress_bar.pack(fill="x")
        self.progress_animation_running = False
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        self.progress_window.geometry(f"+{(screen_width - 400) // 2}+{(screen_height - 105) // 2}")
        self.progress_window.withdraw()

    def _prepare_models(self) -> None:
        try:
            if not self.models.primary_models_exist():
                self.events.put(("show_progress", None))
            self.models.ensure_primary_models(self._report_progress)
            self.events.put(("models_ready", None))
        except Exception as error:
            self.events.put(("fatal_error", str(error)))

    def _load_engine(self) -> None:
        try:
            engine = self.models.preload_engine(progress=self._report_progress)
            self.events.put(("engine_ready", engine))
        except Exception as error:
            logger.exception("Could not preload the speech and code models")
            self.events.put(("fatal_error", str(error)))

    def _report_progress(self, name: str, current: int, total: int) -> None:
        self.events.put(("progress", (name, current, total)))

    def _drain_events(self) -> None:
        try:
            while True:
                event, payload = self.events.get_nowait()
                if event == "show_progress":
                    self.progress_window.deiconify()
                    self.progress_window.lift()
                elif event == "progress":
                    name, current, total = payload
                    self.progress_window.deiconify()
                    self.progress_window.lift()
                    self.progress_label.configure(text=f"Downloading {name}...")
                    if total:
                        if self.progress_animation_running:
                            self.progress_bar.stop()
                            self.progress_animation_running = False
                        self.progress_bar.configure(mode="determinate", maximum=total)
                        self.progress_bar["value"] = min(current, total)
                    else:
                        self.progress_bar.configure(mode="indeterminate")
                        if not self.progress_animation_running:
                            self.progress_bar.start(12)
                            self.progress_animation_running = True
                elif event == "models_ready":
                    self.progress_label.configure(text="Loading speech and code models...")
                    threading.Thread(target=self._load_engine, daemon=True).start()
                elif event == "engine_ready":
                    if self.progress_animation_running:
                        self.progress_bar.stop()
                        self.progress_animation_running = False
                    self.progress_window.withdraw()
                    self._engine = payload
                    self._configure_hotkey()
                elif event == "state":
                    self._set_status(str(payload))
                elif event == "preview":
                    self._set_preview(str(payload))
                elif event == "error":
                    messagebox.showwarning("Maicer", str(payload), parent=self.root)
                elif event == "fatal_error":
                    self.progress_window.withdraw()
                    messagebox.showerror("Maicer could not start", str(payload), parent=self.root)
                    self._quit()
                    return
                elif event == "toggle_mode":
                    if self.plain_dictation.is_set():
                        self.plain_dictation.clear()
                    else:
                        self.plain_dictation.set()
                elif event == "open_settings":
                    self._show_settings()
                elif event == "quit":
                    self._quit()
                    return
        except queue.Empty:
            pass
        except Exception as error:
            logger.exception("Error while updating the application UI")
            self._set_status("idle")
            messagebox.showwarning("Maicer", str(error), parent=self.root)
        self.root.after(80, self._drain_events)

    def _set_status(self, state: str) -> None:
        state = {"processing": "thinking"}.get(state, state)
        if state not in {"idle", "listening", "thinking", "code"}:
            state = "idle"
        self._current_status = state
        image = self._render_indicator(state)
        self._indicator_image = image
        self.indicator_label.configure(image=image)
        width, height = image.width(), image.height()
        x = self.root.winfo_screenwidth() // 2 - width // 2
        self.dot.geometry(f"{width}x{height}+{x}+12")
        self.dot.deiconify()
        self.dot.lift()
        if state not in {"listening", "code"}:
            self.preview_window.withdraw()

    def _render_indicator(self, state: str) -> ImageTk.PhotoImage:
        colors = {
            "idle": "#7f8c8d",
            "listening": "#e53935",
            "thinking": "#f9a825",
            "code": "#42a5f5",
        }
        color = colors[state]
        style = self.models.settings.get("indicator_style", "pill")
        scale = 4
        width, height = (38, 14) if style == "pill" else (24, 24)
        image = Image.new("RGBA", (width * scale, height * scale), (32, 33, 36, 0))
        draw = ImageDraw.Draw(image)
        if style == "orb":
            draw.ellipse((2 * scale, 2 * scale, 22 * scale, 22 * scale), fill=color)
        elif style == "waveform":
            draw.rounded_rectangle(
                (1 * scale, 3 * scale, 37 * scale, 11 * scale),
                radius=4 * scale,
                fill="#303134",
            )
            patterns = {
                "idle": (2, 3, 4, 3, 2),
                "listening": (4, 7, 5, 8, 4),
                "thinking": (3, 5, 7, 5, 3),
                "code": (5, 3, 7, 4, 6),
            }
            for index, bar_height in enumerate(patterns[state]):
                x = (7 + index * 6) * scale
                y = (height - bar_height) * scale // 2
                draw.rounded_rectangle(
                    (x, y, x + 2 * scale, y + bar_height * scale),
                    radius=scale,
                    fill=color,
                )
        else:
            draw.rounded_rectangle(
                (1 * scale, 2 * scale, (width - 1) * scale, (height - 2) * scale),
                radius=(height // 2) * scale,
                fill=color,
            )
        image = image.resize((width, height), Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(image)

    def _set_preview(self, text: str) -> None:
        if self._current_status not in {"listening", "code"}:
            return
        if not text:
            self.preview_window.withdraw()
            return
        self.preview_label.configure(text=text)
        self.preview_window.deiconify()
        self.preview_window.lift()

    def _start_tray(self) -> None:
        import pystray

        menu = pystray.Menu(
            pystray.MenuItem("Open Models Folder", self._open_models_folder),
            pystray.MenuItem("Settings", self._request_settings),
            pystray.MenuItem(self._mode_label, self._toggle_mode),
            pystray.MenuItem("Exit", self._request_quit),
        )
        self.tray = pystray.Icon("Maicer", self._make_tray_image(), "Maicer", menu)
        self.tray.run_detached()

    @staticmethod
    def _make_tray_image() -> Image.Image:
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((4, 4, 60, 60), radius=13, fill="#3559a8")
        draw.ellipse((18, 14, 46, 42), fill="#ffffff")
        draw.rectangle((18, 27, 46, 40), fill="#ffffff")
        draw.arc((18, 26, 46, 52), start=0, end=180, fill="#ffffff", width=5)
        draw.line((32, 48, 32, 54), fill="#ffffff", width=4)
        return image

    def _open_models_folder(self, icon, item) -> None:
        self.models.models_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(self.models.models_dir))
        else:
            subprocess.Popen(["xdg-open", str(self.models.models_dir)])

    def _toggle_mode(self, icon, item) -> None:
        self.events.put(("toggle_mode", None))

    def _request_settings(self, icon, item) -> None:
        self.events.put(("open_settings", None))

    def _configure_hotkey(self) -> None:
        if self.hotkey:
            self.hotkey.stop()
        settings = self.models.settings
        keys = {
            "ctrl_r": keyboard.Key.ctrl_r,
            "ctrl_l": keyboard.Key.ctrl_l,
            "alt_r": keyboard.Key.alt_r,
            "alt_l": keyboard.Key.alt_l,
            "f8": keyboard.Key.f8,
            "f9": keyboard.Key.f9,
            "f10": keyboard.Key.f10,
            "f11": keyboard.Key.f11,
            "f12": keyboard.Key.f12,
        }
        hotkey_modes = {
            keys[str(settings["plain_hotkey"])]: "plain",
            keys[str(settings["code_hotkey"])]: "code",
        }
        action_shortcuts = {
            keys[str(settings["undo_hotkey"])]: "undo",
            keys[str(settings["rerun_hotkey"])]: "rerun",
        }
        self.hotkey = AudioHotkey(
            self._engine,
            self.plain_dictation.is_set,
            lambda state: self.events.put(("state", state)),
            lambda error: self.events.put(("error", error)),
            hotkey_modes=hotkey_modes,
            on_preview=lambda text: self.events.put(("preview", text)),
            action_shortcuts=action_shortcuts,
            microphone_device=settings["microphone_device"],
            noise_suppression=bool(settings["noise_suppression"]),
            whisper_gain_boost=bool(settings["whisper_gain_boost"]),
        )
        self.hotkey.start()

    def _show_settings(self) -> None:
        if self._settings_window and self._settings_window.winfo_exists():
            self._settings_window.deiconify()
            self._settings_window.lift()
            return

        window = tk.Toplevel(self.root)
        self._settings_window = window
        window.title("Maicer Settings")
        window.resizable(False, False)
        frame = ttk.Frame(window, padding=16)
        frame.grid(sticky="nsew")
        combo_controls: dict[str, ttk.Combobox] = {}
        entry_controls: dict[str, ttk.Entry] = {}
        check_controls: dict[str, tk.BooleanVar] = {}
        row = 0

        def add_combo(key: str, label: str, values: list[str], current: str) -> None:
            nonlocal row
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=4)
            control = ttk.Combobox(frame, values=values, state="readonly", width=30)
            control.set(current)
            control.grid(row=row, column=1, sticky="ew", pady=4)
            combo_controls[key] = control
            row += 1

        settings = self.models.settings
        hotkeys = ["ctrl_r", "ctrl_l", "alt_r", "alt_l", "f8", "f9", "f10", "f11", "f12"]
        add_combo("plain_hotkey", "Plain Dictation hotkey", hotkeys, str(settings["plain_hotkey"]))
        add_combo("code_hotkey", "Code Mode hotkey", hotkeys, str(settings["code_hotkey"]))
        add_combo("undo_hotkey", "Undo last paste hotkey", hotkeys, str(settings["undo_hotkey"]))
        add_combo("rerun_hotkey", "Re-run last audio hotkey", hotkeys, str(settings["rerun_hotkey"]))

        device_names = ["Default"]
        self._settings_device_ids = {"Default": None}
        try:
            for index, device in enumerate(sd.query_devices()):
                if device["max_input_channels"] > 0:
                    name = f"{index}: {device['name']}"
                    device_names.append(name)
                    self._settings_device_ids[name] = index
        except Exception as error:
            logger.exception("Could not enumerate microphone devices")
        selected_device = next(
            (
                name
                for name, device_id in self._settings_device_ids.items()
                if device_id == settings["microphone_device"]
            ),
            "Default",
        )
        add_combo("microphone_device", "Microphone", device_names, selected_device)
        add_combo("whisper_size", "Whisper model size", ["tiny.en", "base.en", "small.en"], str(settings["whisper_size"]))
        add_combo("qwen_tier", "Qwen model tier", ["1.5B", "7B"], str(settings["qwen_tier"]))
        add_combo("indicator_style", "Indicator style", ["pill", "orb", "waveform"], str(settings["indicator_style"]))

        for key, label in (
            ("noise_suppression", "Enable noise suppression / voice gating"),
            ("whisper_gain_boost", "Boost close-mic whisper volume"),
        ):
            value = tk.BooleanVar(value=bool(settings[key]))
            ttk.Checkbutton(frame, text=label, variable=value).grid(
                row=row, column=0, columnspan=2, sticky="w", pady=4
            )
            check_controls[key] = value
            row += 1

        for key, label in (
            ("endpoint_url", "OpenAI-compatible endpoint URL"),
            ("endpoint_model", "Endpoint model name"),
            ("endpoint_api_key", "Endpoint API key"),
        ):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=4)
            entry = ttk.Entry(frame, width=33, show="*" if key == "endpoint_api_key" else "")
            entry.insert(0, str(settings[key] or ""))
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            entry_controls[key] = entry
            row += 1

        buttons = ttk.Frame(frame)
        buttons.grid(row=row, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Cancel", command=self._close_settings).pack(side="right")
        ttk.Button(
            buttons,
            text="Save",
            command=lambda: self._save_settings(combo_controls, entry_controls, check_controls),
        ).pack(side="right", padx=(0, 8))
        window.protocol("WM_DELETE_WINDOW", self._close_settings)
        window.update_idletasks()
        window.geometry(f"+{(window.winfo_screenwidth() - window.winfo_width()) // 2}+"
                        f"{(window.winfo_screenheight() - window.winfo_height()) // 2}")

    def _save_settings(self, combos, entries, checks) -> None:
        updated = self.models.settings.copy()
        for key, control in combos.items():
            updated[key] = (
                self._settings_device_ids[control.get()]
                if key == "microphone_device"
                else control.get()
            )
        for key, entry in entries.items():
            updated[key] = entry.get().strip()
        for key, variable in checks.items():
            updated[key] = variable.get()
        if len(
            {
                updated["plain_hotkey"],
                updated["code_hotkey"],
                updated["undo_hotkey"],
                updated["rerun_hotkey"],
            }
        ) != 4:
            messagebox.showerror("Invalid hotkeys", "Each action must use a different key.", parent=self._settings_window)
            return

        model_settings = ("whisper_size", "qwen_tier", "endpoint_url", "endpoint_model", "endpoint_api_key")
        reload_models = any(updated[key] != self.models.settings[key] for key in model_settings)
        try:
            self.models.save_settings(updated)
        except Exception as error:
            logger.exception("Could not save Maicer settings")
            messagebox.showerror("Settings could not be saved", str(error), parent=self._settings_window)
            return

        self._close_settings()
        self._set_status(self._current_status)
        if reload_models:
            if self.hotkey:
                self.hotkey.stop()
                self.hotkey = None
            self.progress_label.configure(text="Applying settings and loading models...")
            self.progress_window.deiconify()
            self.progress_window.lift()
            threading.Thread(target=self._prepare_models, daemon=True).start()
        elif self._engine:
            self._configure_hotkey()

    def _close_settings(self) -> None:
        if self._settings_window and self._settings_window.winfo_exists():
            self._settings_window.destroy()
        self._settings_window = None

    def _mode_label(self, item) -> str:
        if self.plain_dictation.is_set():
            return "Mode: Plain Dictation (switch to Smart Routing)"
        return "Mode: Smart Routing (switch to Plain Dictation)"

    def _request_quit(self, icon, item) -> None:
        self.events.put(("quit", None))

    def _quit(self) -> None:
        if self.hotkey:
            self.hotkey.stop()
        if self.tray:
            self.tray.stop()
        self.root.destroy()


if __name__ == "__main__":
    MaicerApp().run()
