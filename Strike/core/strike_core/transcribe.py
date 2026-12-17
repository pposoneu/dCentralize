"""Аудіо із запису та розпізнавання мовлення (локально faster-whisper або OpenAI-сумісний API)."""
from __future__ import annotations

import asyncio
import logging
import subprocess
from pathlib import Path

import httpx

log = logging.getLogger("strike.transcribe")
_model = None


def extract_audio(src: Path, dst: Path) -> Path:
    """Моно Opus 32 кбіт/с: ~14 МБ на годину — зручно для SPILKA і розпізнавання."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "libopus", "-b:a", "32k", str(dst)], check=True)
    return dst


def media_duration(path: Path) -> float:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                              "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True).stdout
        return float(out.strip())
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        return 0.0


def fmt_ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def segments_to_text(segments: list[dict]) -> str:
    return "\n".join(f"[{fmt_ts(s['start'])}] {s['text'].strip()}" for s in segments if s.get("text", "").strip())


def _local(settings, audio: Path) -> list[dict]:
    global _model
    from faster_whisper import WhisperModel  # noqa: PLC0415 — важка залежність, вантажимо лише за потреби

    if _model is None:
        _model = WhisperModel(settings.whisper_model, device="cpu", compute_type="int8",
                              download_root=str(settings.data_dir / "whisper"))
    segs, _info = _model.transcribe(str(audio), language=settings.whisper_language or None, vad_filter=True,
                                    beam_size=5)
    return [{"start": s.start, "end": s.end, "text": s.text} for s in segs]


async def _api(settings, audio: Path) -> list[dict]:
    chunk_sec = 1200
    total = media_duration(audio) or chunk_sec
    segments: list[dict] = []
    async with httpx.AsyncClient(timeout=600) as http:
        offset = 0.0
        while offset < total:
            part = audio.with_name(f"{audio.stem}.part{int(offset)}.ogg")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(offset), "-t", str(chunk_sec), "-i",
                            str(audio), "-c", "copy", str(part)], check=True)
            with part.open("rb") as fh:
                r = await http.post(settings.transcribe_api_url + "/audio/transcriptions",
                                    headers={"Authorization": f"Bearer {settings.transcribe_api_key}"},
                                    data={"model": settings.transcribe_model, "language": settings.whisper_language,
                                          "response_format": "verbose_json"},
                                    files={"file": (part.name, fh, "audio/ogg")})
            part.unlink(missing_ok=True)
            r.raise_for_status()
            data = r.json()
            for s in data.get("segments") or [{"start": 0, "end": chunk_sec, "text": data.get("text", "")}]:
                segments.append({"start": s["start"] + offset, "end": s["end"] + offset, "text": s["text"]})
            offset += chunk_sec
    return segments


async def transcribe(settings, audio: Path) -> list[dict] | None:
    mode = settings.transcribe
    if mode == "off":
        return None
    try:
        if mode == "openai":
            return await _api(settings, audio)
        return await asyncio.to_thread(_local, settings, audio)
    except Exception as e:  # noqa: BLE001
        log.error("Розпізнавання мовлення не вдалося (%s): %s", mode, e)
        return None
