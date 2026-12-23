"""Transcripcion de audios, opcional. Usa faster-whisper si esta instalado (pip install faster-whisper)."""

import os
import tempfile

_model = None


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def transcribe(audio: bytes, suffix: str = ".ogg", model_size: str = "small") -> str | None:
    """Devuelve el texto o None si faster-whisper no esta instalado. Todo corre en tu maquina."""
    global _model
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None
    if _model is None:
        _model = WhisperModel(os.environ.get("WHISPER_MODEL", model_size), compute_type="int8")
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(audio)
        path = f.name
    try:
        segs, _ = _model.transcribe(path, language="es")
        return " ".join(s.text.strip() for s in segs).strip() or None
    finally:
        os.unlink(path)
