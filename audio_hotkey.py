"""Configurable push-to-talk recording and transcription orchestration."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from typing import Literal

import numpy as np
import sounddevice as sd
from pynput import keyboard

from engine import VoiceEngine
from injector import (
    StreamingTextInjector,
    WindowContext,
    capture_selected_text,
    get_active_window_context,
    get_last_pasted_text,
    undo_last_paste,
)

logger = logging.getLogger(__name__)


class AudioHotkey:
    SAMPLE_RATE = 16_000
    MIN_HOLD_SECONDS = 0.3
    HOTKEY_MODES: Mapping[keyboard.Key, Literal["plain", "code", "smart"]] = {
        keyboard.Key.ctrl_r: "plain",
        keyboard.Key.alt_r: "code",
    }
    ACTION_SHORTCUTS: Mapping[object, Literal["undo", "rerun"]] = {
        keyboard.Key.f9: "undo",
        keyboard.Key.f10: "rerun",
    }

    def __init__(
        self,
        engine: VoiceEngine,
        get_plain_dictation: Callable[[], bool],
        on_state: Callable[[str], None],
        on_error: Callable[[str], None],
        hotkey_modes: Mapping[
            keyboard.Key, Literal["plain", "code", "smart"]
        ] | None = None,
        on_preview: Callable[[str], None] | None = None,
        action_shortcuts: Mapping[object, Literal["undo", "rerun"]] | None = None,
        microphone_device: int | None = None,
        noise_suppression: bool = True,
        whisper_gain_boost: bool = False,
    ) -> None:
        self._engine = engine
        self._get_plain_dictation = get_plain_dictation
        self._on_state = on_state
        self._on_error = on_error
        self._on_preview = on_preview or (lambda text: None)
        self._microphone_device = microphone_device
        self._noise_suppression = noise_suppression
        self._whisper_gain_boost = whisper_gain_boost
        self._noise_floor = 0.003
        self._hotkey_modes = self.HOTKEY_MODES if hotkey_modes is None else hotkey_modes
        self._action_shortcuts = (
            self.ACTION_SHORTCUTS if action_shortcuts is None else action_shortcuts
        )
        if set(self._hotkey_modes).intersection(self._action_shortcuts):
            raise ValueError("Push-to-talk and action shortcuts must use different keys.")
        self._listener: keyboard.Listener | None = None
        self._stream: sd.InputStream | None = None
        self._chunks: list[np.ndarray] = []
        self._pressed_at = 0.0
        self._pressed = False
        self._lock = threading.Lock()
        self._recording_context: WindowContext | None = None
        self._selected_text: str | None = None
        self._recording_mode: Literal["plain", "code", "smart"] = "plain"
        self._replace_previous_block = False
        self._pressed_key = None
        self._preview_stop = threading.Event()
        self._preview_thread: threading.Thread | None = None
        self._action_keys_down: set[object] = set()
        self._action_running = threading.Event()
        self._operation_lock = threading.Lock()
        self._last_audio: np.ndarray | None = None
        self._last_pasted_char_count = 0

    def start(self) -> None:
        try:
            self._listener = keyboard.Listener(
                on_press=self._guard_press, on_release=self._guard_release
            )
            self._listener.start()
        except Exception as error:
            logger.exception("Could not start the hotkey listener")
            self._on_error(f"Hotkey listener could not start: {error}")
            self._on_state("idle")

    def stop(self) -> None:
        try:
            if self._listener:
                self._listener.stop()
            if self._stream:
                self._stream.stop()
                self._stream.close()
                self._stream = None
        except Exception:
            logger.exception("Could not stop audio capture cleanly")
            self._on_error("Audio capture could not stop cleanly; see the application log.")
        finally:
            self._reset_recording()
            self._on_state("idle")

    def _guard_press(self, key) -> None:
        try:
            self._on_press(key)
        except Exception as error:
            self._handle_callback_error("Hotkey press failed", error)

    def _guard_release(self, key) -> None:
        try:
            self._on_release(key)
        except Exception as error:
            self._handle_callback_error("Hotkey release failed", error)

    def _reset_recording(self) -> None:
        self._preview_stop.set()
        with self._lock:
            self._pressed = False
            self._chunks = []
            self._recording_context = None
            self._selected_text = None
            self._replace_previous_block = False
            self._pressed_key = None
            stream, self._stream = self._stream, None
        if stream:
            threading.Thread(
                target=self._close_stream,
                args=(stream,),
                daemon=True,
            ).start()

    @staticmethod
    def _close_stream(stream: sd.InputStream) -> None:
        try:
            stream.stop()
            stream.close()
        except Exception:
            logger.exception("Could not close the audio stream during recovery")

    def _handle_callback_error(self, message: str, error: Exception) -> None:
        logger.exception(message, exc_info=error)
        self._reset_recording()
        self._on_error(f"{message}: {error}")
        self._on_state("idle")

    def _on_press(self, key) -> None:
        action = self._action_shortcuts.get(key)
        if action:
            with self._lock:
                if (
                    self._pressed
                    or key in self._action_keys_down
                    or self._action_running.is_set()
                ):
                    return
                self._action_keys_down.add(key)
                self._action_running.set()
            try:
                threading.Thread(
                    target=self._run_action, args=(action,), daemon=True
                ).start()
            except Exception:
                self._action_running.clear()
                with self._lock:
                    self._action_keys_down.discard(key)
                raise
            return
        if key not in self._hotkey_modes:
            return
        with self._lock:
            if self._pressed:
                return
            mode = self._hotkey_modes[key]
            if mode == "plain" and not self._get_plain_dictation():
                mode = "smart"
            try:
                context = get_active_window_context()
            except Exception as error:
                logger.exception("Could not identify the active application")
                self._on_error(f"Could not identify the active application: {error}")
                return
            selected_text = None
            replace_previous_block = False
            if mode != "code":
                try:
                    selected_text = capture_selected_text(context)
                except Exception as error:
                    logger.exception("Could not check the current text selection")
                    self._on_error(f"Could not check the current text selection: {error}")
            else:
                previous_text = get_last_pasted_text(context)
                if previous_text:
                    selected_text = previous_text
                    replace_previous_block = True
            self._pressed = True
            self._pressed_at = time.monotonic()
            self._preview_stop.clear()
            self._chunks = []
            self._recording_context = context
            self._selected_text = selected_text
            self._recording_mode = mode
            self._replace_previous_block = replace_previous_block
            self._pressed_key = key
            try:
                self._stream = sd.InputStream(
                    samplerate=self.SAMPLE_RATE,
                    channels=1,
                    dtype="float32",
                    device=self._microphone_device,
                    callback=self._capture_audio,
                )
                self._stream.start()
            except Exception as error:
                self._pressed = False
                self._stream = None
                self._pressed_key = None
                self._recording_context = None
                self._selected_text = None
                self._replace_previous_block = False
                logger.exception("Microphone could not start")
                self._on_error(f"Microphone could not start: {error}")
                return
        self._on_state("code" if mode == "code" else "listening")
        self._beep(880)
        self._preview_thread = threading.Thread(target=self._preview_loop, daemon=True)
        self._preview_thread.start()

    def _on_release(self, key) -> None:
        with self._lock:
            if key in self._action_shortcuts:
                self._action_keys_down.discard(key)
            if not self._pressed or key != self._pressed_key:
                return
            held_for = time.monotonic() - self._pressed_at
            self._pressed = False
            self._preview_stop.set()
            self._pressed_key = None
            stream = self._stream
            self._stream = None
            chunks, self._chunks = self._chunks, []
        try:
            if stream:
                stream.stop()
                stream.close()
        except Exception as error:
            logger.exception("Microphone could not stop cleanly")
            self._on_error(f"Microphone could not stop cleanly: {error}")

        self._beep(660)
        if held_for < self.MIN_HOLD_SECONDS:
            self._recording_context = None
            self._selected_text = None
            self._replace_previous_block = False
            self._send_preview("")
            self._on_state("idle")
            return
        audio = np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)
        if audio.size:
            with self._lock:
                self._last_audio = audio.copy()
        self._on_state("thinking")
        recording_context = self._recording_context
        selected_text = self._selected_text
        recording_mode = self._recording_mode
        replace_previous_block = self._replace_previous_block
        self._recording_context = None
        self._selected_text = None
        self._replace_previous_block = False
        threading.Thread(
            target=self._process,
            args=(
                audio,
                recording_context,
                selected_text,
                recording_mode,
                replace_previous_block,
            ),
            daemon=True,
        ).start()

    def _preview_loop(self) -> None:
        last_sample_count = 0
        last_preview = ""
        while not self._preview_stop.wait(0.8):
            with self._lock:
                if not self._pressed:
                    return
                audio = np.concatenate(self._chunks) if self._chunks else None
                context = self._recording_context
            if audio is None or audio.size < self.SAMPLE_RATE // 2:
                continue
            if audio.size - last_sample_count < self.SAMPLE_RATE // 2:
                continue
            last_sample_count = audio.size
            try:
                preview = self._engine.transcribe(
                    audio,
                    initial_prompt=self._initial_prompt(context),
                )
            except Exception:
                logger.exception("Could not transcribe the live audio preview")
                continue
            if (
                preview
                and preview != last_preview
                and not self._preview_stop.is_set()
            ):
                last_preview = preview
                self._send_preview(preview)

    def _send_preview(self, text: str) -> None:
        try:
            self._on_preview(text)
        except Exception:
            logger.exception("Could not update the live transcription preview")

    def _capture_audio(self, indata, frames, time_info, status) -> None:
        try:
            if status:
                logger.warning("Audio capture warning: %s", status)
                self._on_error(f"Audio capture warning: {status}")
            samples = indata[:, 0].astype(np.float32, copy=True)
            if self._whisper_gain_boost:
                samples = np.clip(samples * 2.5, -1.0, 1.0)
            if self._noise_suppression:
                rms = float(np.sqrt(np.mean(np.square(samples))))
                if rms < 0.006:
                    self._noise_floor = self._noise_floor * 0.96 + rms * 0.04
                    samples.fill(0.0)
                else:
                    threshold = max(0.002, self._noise_floor * 2.0)
                    samples[np.abs(samples) < threshold] *= 0.15
                    if rms < 0.025:
                        self._noise_floor = self._noise_floor * 0.995 + rms * 0.005
            with self._lock:
                if self._pressed:
                    self._chunks.append(samples)
        except Exception as error:
            self._handle_callback_error("Audio capture callback failed", error)

    def _process(
        self,
        audio: np.ndarray,
        recording_context: WindowContext | None,
        selected_text: str | None,
        recording_mode: Literal["plain", "code", "smart"],
        replace_previous_block: bool,
    ) -> None:
        with self._operation_lock:
            self._process_locked(
                audio,
                recording_context,
                selected_text,
                recording_mode,
                replace_previous_block,
            )

    def _process_locked(
        self,
        audio: np.ndarray,
        recording_context: WindowContext | None,
        selected_text: str | None,
        recording_mode: Literal["plain", "code", "smart"],
        replace_previous_block: bool,
    ) -> None:
        injector: StreamingTextInjector | None = None
        try:
            context = get_active_window_context()
            if (
                selected_text
                and recording_context
                and not recording_context.is_same_window(context)
            ):
                selected_text = None
                replace_previous_block = False
            injector = StreamingTextInjector(
                context,
                replace_last=replace_previous_block,
                track_for_followup=recording_mode == "code",
                indent_code=bool(
                    not selected_text
                    and (
                        recording_mode == "code"
                        or (recording_mode == "smart" and context.is_code_target)
                    )
                    and context.process_name.casefold()
                    not in {"windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe"}
                ),
            )
            text = self._engine.process(
                audio,
                context,
                selected_text=selected_text,
                plain_dictation=recording_mode == "plain",
                force_code=recording_mode == "code",
                on_token=injector.write,
                initial_prompt=self._initial_prompt(context),
            )
            pasted_count = injector.finish(text)
            if pasted_count:
                with self._lock:
                    self._last_pasted_char_count = pasted_count
        except Exception as error:
            if injector:
                injector.abort()
            logger.exception("Voice processing or text injection failed")
            self._on_error(f"Voice processing failed: {error}")
        finally:
            self._send_preview("")
            self._on_state("idle")

    def _run_action(self, action: Literal["undo", "rerun"]) -> None:
        try:
            with self._operation_lock:
                self._on_state("thinking")
                if action == "undo":
                    context = get_active_window_context()
                    with self._lock:
                        expected_character_count = self._last_pasted_char_count
                    undone = undo_last_paste(
                        context, expected_character_count=expected_character_count
                    )
                    with self._lock:
                        self._last_pasted_char_count = 0
                    logger.info("Undid the last %s-character Maicer paste", undone)
                    self._on_state("idle")
                    return

                with self._lock:
                    audio = self._last_audio.copy() if self._last_audio is not None else None
                if audio is None:
                    raise RuntimeError("There is no recent audio recording to re-run.")
                context = get_active_window_context()
                previous_text = get_last_pasted_text(context)
                self._process_locked(
                    audio,
                    context,
                    previous_text,
                    "code",
                    previous_text is not None,
                )
        except Exception as error:
            logger.exception("The configured Maicer shortcut failed")
            self._on_error(f"Shortcut action failed: {error}")
            self._on_state("idle")
        finally:
            self._action_running.clear()
            with self._lock:
                self._action_keys_down.clear()

    @staticmethod
    def _beep(frequency: int) -> None:
        def play() -> None:
            try:
                import winsound

                winsound.Beep(frequency, 45)
            except (ImportError, RuntimeError):
                pass

        threading.Thread(target=play, daemon=True).start()

    @staticmethod
    def _initial_prompt(context: WindowContext | None) -> str:
        identifiers = ["Maicer"]
        if context:
            if context.title:
                identifiers.append(context.title.strip())
            if context.process_name:
                identifiers.append(context.process_name)
            identifiers.extend(
                re.findall(
                    r"[\w.-]+\.(?:py|pyw|ts|tsx|js|jsx|cpp|cc|cxx|c|h|hpp|rs|go|java|cs|rb|php|swift|kt)",
                    context.title,
                    re.I,
                )
            )
        return ", ".join(dict.fromkeys(item for item in identifiers if item))[:500]
