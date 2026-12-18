"""Renders the wake word inside a carrier and cuts it back out.

The word is never said alone: Parler has no duration model and spends its first tokens
settling into the described voice, so whatever comes first is mush. It is given a prefix to
waste that on, and a suffix so the end of the word is not the end of the utterance.

Vosk does the cutting rather than Whisper. Whisper's word timings collapse on clips of a
second or two -- it returned segments ending at 0.4s for a 0.94s clip -- and a crop taken
from them misses the word. Vosk aligns per word against a fixed vocabulary, which is what
this needs.

`Verifier` is the same one the voice cloning upsampling uses. It trims prefix and suffix
words off the recognition, tries every trim, and keeps the slice closest to the wake word by
Levenshtein distance, so a rendering that is nearly right is still usable. The cut then lands
midway between the boundary words rather than on them, which puts it in the silence.
"""

import traceback
from pathlib import Path
from typing import Any

from brainbox.deciders import Vosk
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.phrases import (
    tokenize,
)
from chara import BrainBoxCasePipeline, CaseCollection, Chara, Language, logger
from chara.common.tools import Wav
from chara.voice_clone.distillation.upsampling.verifier import Verifier

from .wake_word_voiceover_case import WakeWordVoiceoverCase

# One word of prefix or suffix may be lost or split, and the wake word itself is one word
# against a general vocabulary, so a strict match throws away renderings that are fine.
MAX_ALLOWED_DISTANCE = 3
EXTRA_SKIP = 1


def _verifier(case: WakeWordVoiceoverCase) -> Verifier:
    language = Language.from_code(case.wake_word.wake_word_language_code)
    return Verifier(
        language,
        prefix_max_skip=len(case.wake_word.prefix.split()) + EXTRA_SKIP,
        suffix_max_skip=len(case.wake_word.suffix.split()) + EXTRA_SKIP,
        max_allowed_distance=MAX_ALLOWED_DISTANCE,
    )


def _voiceover_task(case: WakeWordVoiceoverCase):
    from brainbox.deciders import ParlerTts

    return ParlerTts.new_task().voiceover_with_description(
        case.wake_word.text,
        case.voice_description,
        model=case.model,
        seed=case.synthesis_seed,
    )


def _recognition_task(case: WakeWordVoiceoverCase):
    language = Language.from_code(case.wake_word.wake_word_language_code)
    return Vosk.new_task().transcribe_to_array(
        case.generated_file.name, language.vosk_name
    )


def _apply_recognition(case: WakeWordVoiceoverCase, result: Any) -> None:
    case.recognition = result


# Decides whether what was heard in the wake word's place is good enough to keep. The
# verifier only asks whether the slice is close to the wake word; this asks whether it is
# the wake word, and how strict that is depends on what the samples are for.
def _cut_one(
    case: WakeWordVoiceoverCase,
    folder: Path,
) -> None:
    if not case.recognition:
        case.error = "Vosk recognized nothing"
        return
    verification = _verifier(case).verify(
        case.wake_word.wake_word_text, case.recognition
    )
    case.verification = verification
    # Filled whether or not the slice passed: a rejected case is worth looking at, and
    # what was heard in the wake word's place is the whole reason it was rejected.
    case.transcribed_wake_word = " ".join(r["word"] for r in verification.slice)
    if not verification.allowed:
        case.error = (
            f'"{case.wake_word.wake_word_text}" not found, closest was '
            f'"{verification.recognition_as_str}" at distance {verification.distance}'
        )
        return
    if tokenize(case.transcribed_wake_word) != tokenize(case.wake_word.wake_word_text):
        case.error = f"Filtered out: {case.transcribed_wake_word!r}"
        return
    start, end = verification.get_audio_cut()
    cropped = Wav.one(case.generated_file).to_editable()[start:end]
    case.duration = cropped.duration_sec
    if not 0 < case.duration <= 2:
        case.error = f"Expected a crop of up to 2 seconds, got {case.duration:.3f}s"
        return
    path = folder / f"{case.sample_id}.wav"
    path.write_bytes(cropped.to_bytes())
    case.cropped_file = path


def cut(
    cases: CaseCollection[WakeWordVoiceoverCase],
) -> CaseCollection[WakeWordVoiceoverCase]:
    folder = Chara.current.folder / "samples"
    folder.mkdir(parents=True, exist_ok=True)

    for case in cases.successes:
        # One bad recognition must not take the batch with it. `verify` raises when the
        # winning slice is empty, which happens on a short recognition of long words, and
        # the recognition is cached: an uncaught raise here blocks the iteration for good.
        try:
            _cut_one(case, folder)
        except Exception:  # noqa: BLE001 - Keep an individual crop failure in its case.
            case.error = "Cut failed: \n" + traceback.format_exc()

    cut = [case for case in cases.cases if case.cropped_file is not None]
    logger.info(
        f"{len(cut)}/{len(cases.cases)} utterance(s) held the wake word and were cut, "
        f"{sum(c.duration for c in cut):.1f}s"
    )
    return CaseCollection(cases)


def voiceover(
    cases: CaseCollection[WakeWordVoiceoverCase],
) -> CaseCollection[WakeWordVoiceoverCase]:
    return BrainBoxCasePipeline(_voiceover_task, "generated_file", result_to_file=True)(
        cases
    )


def recognition(
    cases: CaseCollection[WakeWordVoiceoverCase],
) -> CaseCollection[WakeWordVoiceoverCase]:
    if not cases.successes:
        return cases
    return BrainBoxCasePipeline(
        _recognition_task,
        _apply_recognition,
        uploader=BrainBoxCasePipeline.Uploader(lambda case: case.generated_file),
    )(cases)


def pipeline(
    cases: CaseCollection[WakeWordVoiceoverCase],
) -> CaseCollection[WakeWordVoiceoverCase]:
    cases = Chara.call(voiceover, "voiceover")(cases)
    cases = Chara.call(recognition, "recognition")(cases)
    return Chara.call(cut, "cut")(cases)
