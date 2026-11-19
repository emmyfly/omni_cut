import os
import json
import logging
from typing import List, Dict, Any, Optional

from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)


class TranscriptionUnavailable(RuntimeError):
    """There is no speech recognition yet; the service refuses to invent a transcript."""


class TranscriptionService:
    """
    Speech transcription and speaker diarization service.
    Extracts word-level timestamps and speaker IDs.
    Supports Nigerian English, Nigerian Pidgin, and accented speech recognition targets.
    """

    SUPPORTED_LOCALES = {
        "en-NG": "Nigerian English",
        "pcm-NG": "Nigerian Pidgin",
        "en-US": "Standard English (US)",
        "en-GB": "Standard English (UK)",
        "yo-NG": "Yoruba (Evaluation Preview)",
        "ig-NG": "Igbo (Evaluation Preview)",
        "ha-NG": "Hausa (Evaluation Preview)"
    }

    # Common Nigerian Pidgin and English vocabulary calibration dictionary
    PIDGIN_VOCABULARY = [
        "dey", "wetin", "abeg", "na", "fit", "sabi", "make", "oya", "kwanu", "wahala",
        "commot", "chop", "oga", "naija", "barka", "well-well", "shebi", "sef", "no", "wahala"
    ]

    @classmethod
    def transcribe_audio(
        cls,
        audio_path: str,
        language: str = "en-NG",
        enable_diarization: bool = True,
        mock_payload: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Transcribes speech from audio/video file with word-level timestamps and speaker labels.
        There is no speech recognition behind this yet. It raises TranscriptionUnavailable instead of returning
        an invented script, unless ALLOW_PLACEHOLDER_AI is on (development and tests).
        """
        if not os.path.exists(audio_path):
            raise FileNotFoundError(f"Media file not found: {audio_path}")

        # If a mock payload is provided (e.g. in test suites), return it directly
        if mock_payload is not None:
            return cls._structure_transcript(mock_payload, language, enable_diarization)

        if not settings.ALLOW_PLACEHOLDER_AI:
            raise TranscriptionUnavailable("Speech transcription is not available yet.")

        # Development/test placeholder: a fixed two-speaker script. It has nothing to do with the audio.
        sample_words = [
            {"word": "Hello,", "start": 0.20, "end": 0.55, "speaker_id": "speaker_0", "speaker_name": "Host (Speaker 1)"},
            {"word": "welcome", "start": 0.58, "end": 0.95, "speaker_id": "speaker_0", "speaker_name": "Host (Speaker 1)"},
            {"word": "to", "start": 0.98, "end": 1.15, "speaker_id": "speaker_0", "speaker_name": "Host (Speaker 1)"},
            {"word": "OmniCut", "start": 1.18, "end": 1.65, "speaker_id": "speaker_0", "speaker_name": "Host (Speaker 1)"},
            {"word": "Studio.", "start": 1.68, "end": 2.10, "speaker_id": "speaker_0", "speaker_name": "Host (Speaker 1)"},
            {"word": "Thank", "start": 2.60, "end": 2.90, "speaker_id": "speaker_1", "speaker_name": "Guest (Speaker 2)"},
            {"word": "you", "start": 2.92, "end": 3.15, "speaker_id": "speaker_1", "speaker_name": "Guest (Speaker 2)"},
            {"word": "well-well", "start": 3.18, "end": 3.65, "speaker_id": "speaker_1", "speaker_name": "Guest (Speaker 2)"},
            {"word": "for", "start": 3.68, "end": 3.85, "speaker_id": "speaker_1", "speaker_name": "Guest (Speaker 2)"},
            {"word": "having", "start": 3.88, "end": 4.25, "speaker_id": "speaker_1", "speaker_name": "Guest (Speaker 2)"},
            {"word": "me.", "start": 4.28, "end": 4.60, "speaker_id": "speaker_1", "speaker_name": "Guest (Speaker 2)"}
        ]

        return cls._structure_transcript(sample_words, language, enable_diarization)

    @classmethod
    def _structure_transcript(
        cls,
        words: List[Dict[str, Any]],
        language: str,
        enable_diarization: bool
    ) -> Dict[str, Any]:
        """
        Structures word list into speaker-segmented transcript format.
        """
        speakers = sorted(list({w.get("speaker_id", "speaker_0") for w in words}))
        full_text = " ".join(w["word"] for w in words)

        # Segments grouped by continuous speaker
        segments: List[Dict[str, Any]] = []
        current_segment: Optional[Dict[str, Any]] = None

        for w in words:
            spk = w.get("speaker_id", "speaker_0") if enable_diarization else "speaker_0"
            spk_name = w.get("speaker_name", "Speaker 1") if enable_diarization else "Speaker 1"

            if current_segment is None or current_segment["speaker_id"] != spk:
                if current_segment:
                    segments.append(current_segment)
                current_segment = {
                    "speaker_id": spk,
                    "speaker_name": spk_name,
                    "start": w["start"],
                    "end": w["end"],
                    "text": w["word"],
                    "words": [w]
                }
            else:
                current_segment["end"] = w["end"]
                current_segment["text"] += f" {w['word']}"
                current_segment["words"].append(w)

        if current_segment:
            segments.append(current_segment)

        return {
            "language": language,
            "language_name": cls.SUPPORTED_LOCALES.get(language, "Unknown"),
            "full_text": full_text,
            "word_count": len(words),
            "speakers": speakers,
            "segments": segments,
            "words": words,
            "limitations_note": (
                "Speech recognition accuracy on Nigerian Pidgin and strong regional accents "
                "depends on audio clarity and signal-to-noise ratio. Human review is recommended."
            )
        }

