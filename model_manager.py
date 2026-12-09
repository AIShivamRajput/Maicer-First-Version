"""Local model locations and Hugging Face downloads."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

ProgressCallback = Callable[[str, int, int], None]


class ModelManager:
    SPEECH_REPO = "ggerganov/whisper.cpp"
    SPEECH_FILE = "ggml-base.en.bin"
    CODE_REPO = "Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF"
    CODE_FILE = "qwen2.5-coder-1.5b-instruct-q4_k_m.gguf"
    FALLBACK_REPO = "Systran/faster-whisper-base.en"

    def __init__(self) -> None:
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        self.models_dir = base / "VoxCode" / "models"
        self.speech_path = self.models_dir / self.SPEECH_FILE
        self.code_path = self.models_dir / self.CODE_FILE
        self.fallback_path = self.models_dir / "faster-whisper-base.en"

    def primary_models_exist(self) -> bool:
        return self.speech_path.is_file() and self.code_path.is_file()

    def ensure_primary_models(self, progress: ProgressCallback | None = None) -> None:
        self.models_dir.mkdir(parents=True, exist_ok=True)
        if not self.speech_path.is_file():
            self._download_file(self.SPEECH_REPO, self.SPEECH_FILE, progress)
        if not self.code_path.is_file():
            self._download_file(self.CODE_REPO, self.CODE_FILE, progress)

    def ensure_fallback_model(self, progress: ProgressCallback | None = None) -> Path:
        if not (self.fallback_path / "model.bin").is_file():
            from huggingface_hub import snapshot_download

            self.models_dir.mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id=self.FALLBACK_REPO,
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
