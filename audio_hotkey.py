"""Right-Ctrl push-to-talk recording and transcription orchestration."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import numpy as np
import sounddevice as sd
from pynput import keyboard

from engine import VoiceEngine
from injector import (
    WindowContext,
    capture_selected_text,
    get_active_window_context,
    inject_text,
)


class AudioHotkey:
    SAMPLE_RATE = 16_000
    MIN_HOLD_SECONDS = 0.3

    def __init__(
        self,
        engine: VoiceEngine,
        get_plain_dictation: Callable[[], bool],
        on_state: Callable[[str], None],
        on_error: Callable[[str], None],
    ) -> None:
        self._engine = engine
        self._get_plain_dictation = get_plain_dictation
        self._on_state = on_state
        self._on_error = on_error
        self._listener: keyboard.Listener | None = None
        self._stream: sd.InputStream | None = None
        self._chunks: list[np.ndarray] = []
        self._pressed_at = 0.0
        self._pressed = False
        self._lock = threading.Lock()
        self._recording_context: WindowContext | None = None
        self._selected_text: str | None = None

    def start(self) -> None:
        self._listener = keyboard.Listener(on_press=self._on_press, on_release=self._on_release)
        self._listener.start()

    def stop(self) -> None:
        if self._listener:
            self._listener.stop()
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def _on_press(self, key) -> None:
        if key != keyboard.Key.ctrl_r:
            return
        with self._lock:
            if self._pressed:
                return
            try:
                context = get_active_window_context()
            except Exception as error:
                self._on_error(f"Could not identify the active application: {error}")
                return
            try:
                selected_text = capture_selected_text(context)
            except Exception as error:
                self._on_error(f"Could not check the current text selection: {error}")
                selected_text = None
            self._pressed = True
            self._pressed_at = time.monotonic()
            self._chunks = []
            self._recording_context = context
            self._selected_text = selected_text
            try:
                self._stream = sd.InputStream(
                    samplerate=self.SAMPLE_RATE,
                    channels=1,
                    dtype="float32",
                    callback=self._capture_audio,
                )
                self._stream.start()
            except Exception as error:
                self._pressed = False
                self._stream = None
                self._on_error(f"Microphone could not start: {error}")
                return
        self._on_state("listening")
        self._beep(880)

    def _on_release(self, key) -> None:
        if key != keyboard.Key.ctrl_r:
            return
        with self._lock:
            if not self._pressed:
                return
            held_for = time.monotonic() - self._pressed_at
            self._pressed = False
            stream = self._stream
            self._stream = None
            try:
                if stream:
                    stream.stop()
                    stream.close()
            except Exception as error:
                self._on_error(f"Microphone could not stop cleanly: {error}")
            chunks, self._chunks = self._chunks, []

        self._beep(660)
        if held_for < self.MIN_HOLD_SECONDS:
            self._recording_context = None
            self._selected_text = None
            self._on_state("idle")
            return
        audio = np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)
        self._on_state("processing")
        recording_context = self._recording_context
        selected_text = self._selected_text
        self._recording_context = None
        self._selected_text = None
        threading.Thread(
            target=self._process,
            args=(audio, recording_context, selected_text),
            daemon=True,
        ).start()

    def _capture_audio(self, indata, frames, time_info, status) -> None:
        if status:
            self._on_error(f"Audio capture warning: {status}")
        self._chunks.append(indata[:, 0].copy())

    def _process(
        self,
        audio: np.ndarray,
        recording_context: WindowContext | None,
        selected_text: str | None,
    ) -> None:
        try:
            context = get_active_window_context()
            if (
                selected_text
                and recording_context
                and not recording_context.is_same_window(context)
            ):
                selected_text = None
            text = self._engine.process(
                audio,
                context,
                selected_text=selected_text,
                plain_dictation=self._get_plain_dictation(),
            )
            inject_text(text, expected_window=context)
        except Exception as error:
            self._on_error(f"Voice processing failed: {error}")
        finally:
            self._on_state("idle")

    @staticmethod
    def _beep(frequency: int) -> None:
        def play() -> None:
            try:
                import winsound

                winsound.Beep(frequency, 45)
            except (ImportError, RuntimeError):
                pass

        threading.Thread(target=play, daemon=True).start()
