from dataclasses import dataclass
from pathlib import Path
from typing import Any

from chara import CaseCollection, ICase


@dataclass
class WakeWordInstance:
    wake_word_language_code: str
    wake_word_text: str
    prefix: str = ""
    suffix: str = ""

    @property
    def text(self) -> str:
        return f"{self.prefix}{self.wake_word_text}{self.suffix}"


@dataclass
class WakeWordVoiceoverCase(ICase):
    wake_word: WakeWordInstance
    voice_description: str
    voice_seed: int
    synthesis_seed: int
    label: str
    sample_id: str
    model: str

    generated_file: Path | None = None
    recognition: Any = None
    verification: Any = None
    transcribed_wake_word: str | None = None
    cropped_file: Path | None = None
    duration: float | None = None

    @staticmethod
    def pipeline(
        cases: "CaseCollection[WakeWordVoiceoverCase]",
    ) -> "CaseCollection[WakeWordVoiceoverCase]":
        # Imported here and not at the top: the pipeline is written against this class, so
        # the two modules would otherwise import each other.
        from .wake_word_voiceover_pipeline import pipeline

        return pipeline(cases)
