import hashlib
import json

from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.phrases import (
    tokenize,
)
from chara import CaseCollection, Chara, logger

from .reports import full_report, short_report
from .voice_description_generator import VoiceDescriptionGenerator
from .wake_word_voiceover_case import WakeWordInstance, WakeWordVoiceoverCase

MIN_BATCH_SIZE = 4


class PhraseVoiceoverPipeline:
    def __init__(
        self,
        phrase,
        label,
        index,
        target,
        settings,
        class_accepted=0,
        class_target=None,
    ):
        self.settings = settings
        self.instance = WakeWordInstance(
            settings.language_code, phrase, settings.prefix, settings.suffix
        )
        self.label = label
        self.index = index
        self.target = target
        self.class_accepted = class_accepted
        self.class_target = class_target if class_target is not None else target
        self.voices = VoiceDescriptionGenerator()

    def _seed(self, purpose, iteration, *indices):
        fields = [
            self.settings.seed,
            self.label,
            tokenize(self.instance.wake_word_text),
            iteration,
            purpose,
            *indices,
        ]
        return int.from_bytes(
            hashlib.sha256(json.dumps(fields).encode()).digest()[:4], "big"
        )

    def create_cases(self, iteration, count):
        cases = []
        for sample in range(count):
            group, option = divmod(sample, self.settings.options_per_voice)
            cycle, voice = divmod(group, self.settings.voices_per_batch)
            option += cycle * self.settings.options_per_voice
            seed = self._seed("voice", iteration, voice)
            description = self.voices.describe(seed)
            cases.append(self._case(iteration, voice, option, seed, description))
        return CaseCollection(cases)

    def _case(self, iteration, voice, option, voice_seed, description):
        return WakeWordVoiceoverCase(
            wake_word=self.instance,
            voice_description=description,
            voice_seed=voice_seed,
            synthesis_seed=self._seed("tts", iteration, voice, option),
            label=self.label,
            sample_id=f"{self.label}_{self.index:03d}_{iteration:04d}_{voice:03d}_{option:03d}",
            model=self.settings.model,
        )

    def iteration(self, index, count):
        cases = Chara.call(self.create_cases)(index, count)
        cases = WakeWordVoiceoverCase.pipeline(cases)
        if self.settings.reporting:
            folder = Chara.current.folder
            (folder / "full_report.html").write_text(
                full_report(cases), encoding="utf-8"
            )
            (folder / "short_report.html").write_text(
                short_report(cases), encoding="utf-8"
            )
        return cases

    def __call__(self):
        successes = []
        for index in range(self.settings.max_iterations):
            remaining = self.target - len(successes)
            if remaining <= 0:
                break
            batch_size = min(self.settings.batch_size, max(MIN_BATCH_SIZE, remaining))
            cases = Chara.call(self.iteration, f"iteration_{index:04d}")(
                index, batch_size
            )
            successes.extend(cases.successes)
            logger.info(
                f"{self.label} {self.instance.wake_word_text!r}: "
                f"batch {index + 1}: accepted {len(cases.successes)}/{batch_size}; "
                f"phrase {len(successes)}/{self.target}; "
                f"class {self.class_accepted + len(successes)}/{self.class_target}"
            )
        if len(successes) < self.target:
            logger.info(
                f"Warning: {self.label} {self.instance.wake_word_text!r}: "
                f"accepted {len(successes)} of {self.target} requested recordings"
            )
        return successes
