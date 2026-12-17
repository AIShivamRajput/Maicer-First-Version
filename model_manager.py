"""Local model locations and Hugging Face downloads."""

from __future__ import annotations

import base64
import json
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Callable
from urllib.parse import urlparse

ProgressCallback = Callable[[str, int, int], None]

if TYPE_CHECKING:
    from engine import VoiceEngine


class ModelManager:
    SPEECH_REPO = "ggerganov/whisper.cpp"
    WHISPER_MODELS = {
        "tiny.en": ("ggml-tiny.en.bin", "Systran/faster-whisper-tiny.en"),
        "base.en": ("ggml-base.en.bin", "Systran/faster-whisper-base.en"),
        "small.en": ("ggml-small.en.bin", "Systran/faster-whisper-small.en"),
    }
    CODE_MODELS = {
        "1.5B": (
            "Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF",
            "qwen2.5-coder-1.5b-instruct-q4_k_m.gguf",
        ),
        "7B": (
            "Qwen/Qwen2.5-Coder-7B-Instruct-GGUF",
            "qwen2.5-coder-7b-instruct-q4_k_m.gguf",
        ),
    }
    DEFAULT_SETTINGS = {
        "plain_hotkey": "ctrl_r",
        "code_hotkey": "alt_r",
        "undo_hotkey": "f9",
        "rerun_hotkey": "f10",
        "microphone_device": None,
        "whisper_size": "base.en",
        "qwen_tier": "1.5B",
        "indicator_style": "pill",
        "noise_suppression": True,
        "whisper_gain_boost": False,
        "endpoint_url": "",
        "endpoint_model": "",
        "endpoint_api_key": "",
    }

    def __init__(self) -> None:
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        self.settings_dir = base / "Maicer"
        self.settings_path = self.settings_dir / "settings.json"
        self.settings = self._load_settings()
        self.models_dir = self.settings_dir / "models"
        legacy_models_dir = base / "VoxCode" / "models"
        if (
            not any((self.models_dir / item[0]).is_file() for item in self.WHISPER_MODELS.values())
            and not any((self.models_dir / item[1]).is_file() for item in self.CODE_MODELS.values())
            and (
                any((legacy_models_dir / item[0]).is_file() for item in self.WHISPER_MODELS.values())
                or any((legacy_models_dir / item[1]).is_file() for item in self.CODE_MODELS.values())
            )
        ):
            self.models_dir = legacy_models_dir
        self._preloaded_engine = None
        self._preload_lock = threading.Lock()
        self._refresh_model_paths()

    @property
    def endpoint_enabled(self) -> bool:
        return bool(self.settings["endpoint_url"])

    def _refresh_model_paths(self) -> None:
        speech_file, fallback_repo = self.WHISPER_MODELS[self.settings["whisper_size"]]
        self.speech_path = self.models_dir / speech_file
        self.fallback_repo = fallback_repo
        self.fallback_path = self.models_dir / f"faster-whisper-{self.settings['whisper_size']}"
        code_repo, code_file = self.CODE_MODELS[self.settings["qwen_tier"]]
        self.code_repo = code_repo
        self.code_file = code_file
        self.code_path = self.models_dir / code_file

    def _load_settings(self) -> dict[str, object]:
        settings = self.DEFAULT_SETTINGS.copy()
        if not self.settings_path.is_file():
            return settings
        try:
            saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                raise ValueError("Settings must contain a JSON object.")
            settings.update({key: value for key, value in saved.items() if key in settings})
            protected_key = saved.get("endpoint_api_key_protected")
            if protected_key:
                settings["endpoint_api_key"] = self._unprotect_api_key(protected_key)
            self._validate_settings(settings)
            return settings
        except Exception as error:
            raise RuntimeError(f"Could not load Maicer settings from {self.settings_path}: {error}") from error

    def save_settings(self, settings: dict[str, object]) -> None:
        updated = self.DEFAULT_SETTINGS | {
            key: value for key, value in settings.items() if key in self.DEFAULT_SETTINGS
        }
        self._validate_settings(updated)
        saved = updated.copy()
        api_key = str(saved.pop("endpoint_api_key", "") or "")
        saved["endpoint_api_key_protected"] = self._protect_api_key(api_key) if api_key else ""
        self.settings_dir.mkdir(parents=True, exist_ok=True)
        temp_path = self.settings_path.with_suffix(".json.tmp")
        temp_path.write_text(json.dumps(saved, indent=2), encoding="utf-8")
        temp_path.replace(self.settings_path)
        self.settings = updated
        self._refresh_model_paths()
        with self._preload_lock:
            self._preloaded_engine = None

    @classmethod
    def _validate_settings(cls, settings: dict[str, object]) -> None:
        if settings["whisper_size"] not in cls.WHISPER_MODELS:
            raise ValueError("Unsupported Whisper model size.")
        if settings["qwen_tier"] not in cls.CODE_MODELS:
            raise ValueError("Unsupported Qwen model tier.")
        if settings["indicator_style"] not in {"pill", "orb", "waveform"}:
            raise ValueError("Unsupported indicator style.")
        if settings["microphone_device"] is not None and not isinstance(
            settings["microphone_device"], int
        ):
            raise ValueError("The microphone device must be an integer or null.")
        endpoint_url = str(settings["endpoint_url"] or "").strip()
        if endpoint_url:
            parsed = urlparse(endpoint_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError("The custom endpoint must be an http or https URL.")
            if not str(settings["endpoint_model"] or "").strip():
                raise ValueError("A model name is required for the custom endpoint.")

    @staticmethod
    def _protect_api_key(api_key: str) -> str:
        if os.name != "nt":
            raise RuntimeError("API keys can only be saved securely on Windows.")
        import win32crypt

        encrypted = win32crypt.CryptProtectData(
            api_key.encode("utf-8"), "Maicer endpoint key", None, None, None, 0
        )[1]
        return base64.b64encode(encrypted).decode("ascii")

    @staticmethod
    def _unprotect_api_key(protected_key: str) -> str:
        if os.name != "nt":
            raise RuntimeError("Saved API keys can only be decrypted on Windows.")
        import win32crypt

        encrypted = base64.b64decode(protected_key)
        decrypted = win32crypt.CryptUnprotectData(encrypted, None, None, None, 0)[1]
        return decrypted.decode("utf-8")

    def reset_engine(self) -> None:
        with self._preload_lock:
            self._preloaded_engine = None

    def preload_engine(self, progress: ProgressCallback | None = None) -> VoiceEngine:
        """Load and retain both inference models so they remain warm between uses."""
        with self._preload_lock:
            if self._preloaded_engine is None:
                from engine import VoiceEngine

                self._preloaded_engine = VoiceEngine(self, progress=progress)
            return self._preloaded_engine

    def primary_models_exist(self) -> bool:
        return self.speech_path.is_file() and (
            self.endpoint_enabled or self.code_path.is_file()
        )

    def ensure_primary_models(self, progress: ProgressCallback | None = None) -> None:
        self.models_dir.mkdir(parents=True, exist_ok=True)
        if not self.speech_path.is_file():
            self._download_file(
                self.SPEECH_REPO,
                self.WHISPER_MODELS[self.settings["whisper_size"]][0],
                progress,
            )
        if not self.endpoint_enabled and not self.code_path.is_file():
            self._download_file(self.code_repo, self.code_file, progress)

    def ensure_fallback_model(self, progress: ProgressCallback | None = None) -> Path:
        if not (self.fallback_path / "model.bin").is_file():
            from huggingface_hub import snapshot_download

            self.models_dir.mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id=self.fallback_repo,
                local_dir=self.fallback_path,
                tqdm_class=self._progress_tqdm(progress),
            )
        return self.fallback_path

    @staticmethod
    def _progress_tqdm(progress: ProgressCallback | None):
        from tqdm.auto import tqdm

        class DownloadProgress(tqdm):
            def __init__(self, *args, **kwargs):
                self._filename = str(kwargs.get("desc") or "Downloading model")
                super().__init__(*args, **kwargs)
                self._report()

            def update(self, n=1):
                result = super().update(n)
                self._report()
                return result

            def _report(self):
                if progress:
                    progress(self._filename, int(self.n), int(self.total or 0))

        return DownloadProgress

    def _download_file(
        self, repo_id: str, filename: str, progress: ProgressCallback | None
    ) -> Path:
        from huggingface_hub import hf_hub_download

        downloaded = hf_hub_download(
            repo_id=repo_id,
            filename=filename,
            local_dir=self.models_dir,
            tqdm_class=self._progress_tqdm(progress),
        )
        return Path(downloaded)
