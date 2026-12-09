"""Windows tray application entry point."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw

from audio_hotkey import AudioHotkey
from engine import VoiceEngine
from model_manager import ModelManager


class MaicerApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Maicer")
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.models = ModelManager()
        self.plain_dictation = threading.Event()
        self.hotkey: AudioHotkey | None = None
        self.tray = None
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
        try:
            self.dot.attributes("-transparentcolor", "#202124")
        except tk.TclError:
            pass
        self.dot.geometry(f"22x22+{self.root.winfo_screenwidth() // 2 - 11}+12")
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
        self.dot_canvas = tk.Canvas(
            self.dot, width=22, height=22, highlightthickness=0, bg="#202124"
        )
        self.dot_canvas.pack()
        self.dot_circle = self.dot_canvas.create_oval(5, 5, 17, 17, fill="#e53935", outline="")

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
            engine = VoiceEngine(self.models, progress=self._report_progress)
            self.events.put(("engine_ready", engine))
        except Exception as error:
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
                    self.hotkey = AudioHotkey(
                        payload,
                        self.plain_dictation.is_set,
                        lambda state: self.events.put(("state", state)),
                        lambda error: self.events.put(("error", error)),
                    )
                    self.hotkey.start()
                elif event == "state":
                    self._set_status(str(payload))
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
                elif event == "quit":
                    self._quit()
                    return
        except queue.Empty:
            pass
        self.root.after(80, self._drain_events)

    def _set_status(self, state: str) -> None:
        if state == "listening":
            color = "#e53935"
        elif state == "processing":
            color = "#ffb300"
        else:
            self.dot.withdraw()
            return
        self.dot_canvas.itemconfigure(self.dot_circle, fill=color)
        self.dot.deiconify()
        self.dot.lift()

    def _start_tray(self) -> None:
        import pystray

        menu = pystray.Menu(
            pystray.MenuItem("Open Models Folder", self._open_models_folder),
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

    def _mode_label(self, item) -> str:
        if self.plain_dictation.is_set():
            return "Mode: Plain Dictation (switch to Smart)"
        return "Mode: Smart Code/Chat (switch to Plain Dictation)"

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
