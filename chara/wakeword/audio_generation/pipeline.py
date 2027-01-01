import re
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from brainbox.deciders import WakewordTraining
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.phrases import (
    contains_target,
    tokenize,
)
from chara import Chara, brainbox_pipeline, logger

from ..common.readiness import check_readiness
from ..generation.io import read_json, write_json
from ..generation.run_state import run_lock
from ..settings import AudioGenerationSettings
from .phrase_pipeline import MIN_BATCH_SIZE, PhraseVoiceoverPipeline

NEGATIVE_SEARCH_VERSION = "phonemenal-v1"
BATCHING_VERSION = "minimum-four-v2"


def _validate_model_name(model_name):
    if not isinstance(model_name, str) or not re.fullmatch(
        r"[a-z][a-z0-9_]*", model_name
    ):
        raise ValueError("model_name must be lowercase snake_case")
    if re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", model_name):
        raise ValueError("model_name must not be a reserved Windows filename")


def _validate_settings(settings, positive_count, negative_count):
    sizes = (
        positive_count,
        negative_count,
        settings.voices_per_batch,
        settings.options_per_voice,
        settings.batch_size,
        settings.max_iterations,
    )
    if any(type(size) is not int or size < 1 for size in sizes):
        raise ValueError(
            "Counts, batch sizes and max_iterations must be positive integers"
        )
    if settings.batch_size < MIN_BATCH_SIZE:
        raise ValueError(f"batch_size must be at least {MIN_BATCH_SIZE}")
    if type(settings.seed) is not int:
        raise ValueError("seed must be an integer")
    if settings.language_code != "en" or settings.model != "mini-v1":
        raise ValueError("Audio generation supports English with Parler mini-v1")
    if any(not isinstance(value, str) for value in (settings.prefix, settings.suffix)):
        raise ValueError("prefix and suffix must be strings")


def _unique_phrases(phrases, seen, forbidden=()):
    for phrase in phrases:
        tokens = tokenize(phrase)
        if tokens and tokens not in seen and not contains_target(tokens, forbidden):
            seen.add(tokens)
            yield phrase.strip()


def _validate_phrases(positives, negatives):
    for phrases in (positives, negatives):
        if not isinstance(phrases, (list, tuple)) or any(
            not isinstance(phrase, str) for phrase in phrases
        ):
            raise ValueError("Phrase lists must contain strings")
    if not positives or any(not tokenize(phrase) for phrase in positives):
        raise ValueError(
            "Supply at least one positive phrase and use words in every variant"
        )
    return list(_unique_phrases(positives, set()))


def _bind_request(run_dir, request):
    path = run_dir / "request.json"
    if path.exists():
        if read_json(path) != request:
            raise ValueError("Generation request changed; choose a different run_dir")
    elif any(item.name != ".wakeword.lock" for item in run_dir.iterdir()):
        raise ValueError(
            "Generation directory contains unrelated data; choose a different run_dir"
        )
    else:
        write_json(path, request)


def generate_audio_dataset(
    model_name: str,
    positive_phrases: list[str],
    positive_count: int,
    negative_count: int = 20,
    custom_negative_phrases: list[str] | None = None,
    settings: AudioGenerationSettings | None = None,
    run_dir: Path | None = None,
) -> Path:
    """Generate short labeled WAV files and return the path to recordings.json."""
    _validate_model_name(model_name)
    settings = settings if settings is not None else AudioGenerationSettings()
    custom = [] if custom_negative_phrases is None else custom_negative_phrases
    positives = _validate_phrases(positive_phrases, custom)
    _validate_settings(settings, positive_count, negative_count)
    if run_dir is None:
        run_dir = (
            Chara.Apis.content_folder / "wakeword" / model_name / "audio-generation"
        )
    run_dir = Path(run_dir).resolve()
    request = {
        "model_name": model_name,
        "positive_phrases": positives,
        "positive_count": positive_count,
        "negative_count": negative_count,
        "custom_negative_phrases": list(custom),
        "negative_search_version": NEGATIVE_SEARCH_VERSION,
        "batching_version": BATCHING_VERSION,
        "settings": asdict(settings),
    }
    return _run(run_dir, request, settings)


def _run(run_dir, request, settings):
    with run_lock(run_dir):
        _bind_request(run_dir, request)
        Chara.start(run_dir / "readiness" / uuid4().hex)
        Chara.call(check_readiness, "readiness")("generation")
        Chara.start(run_dir / "orchestration")
        manifest_path = Chara.call(_generate_dataset)(run_dir, request, settings)
        _validate_recordings(read_json(manifest_path)["recordings"], run_dir)
        return manifest_path


def _find_candidates(positives, custom):
    task = WakewordTraining.new_task().negative_candidates(
        target_phrases=positives, custom_negative_phrases=custom
    )
    batch = Chara.call(brainbox_pipeline)([task])
    results = list(batch.read_all())
    if len(results) != 1 or results[0].error is not None:
        reason = (
            results[0].error if len(results) == 1 else "Expected one BrainBox result"
        )
        raise RuntimeError(f"Negative candidate search failed: {reason}")
    return results[0].result


def _negative_phrases(request):
    candidates = Chara.call(_find_candidates, "find_candidates")(
        request["positive_phrases"],
        request["custom_negative_phrases"],
    )
    if not candidates:
        message = "No eligible negative phrases; supply at least one hard negative in custom_negative_phrases"
        logger.info(f"Warning: {message}")
        raise ValueError(message)
    return candidates[: request["negative_count"]]


def _generate_dataset(run_dir, request, settings):
    negatives = Chara.call(_negative_phrases, "negative_phrases")(request)
    positives = request["positive_phrases"]
    positive = Chara.call(_generate_class, "positive_audio")(
        positives, "positive", request["positive_count"], settings
    )
    negative = Chara.call(_generate_class, "negative_audio")(
        negatives, "negative", request["negative_count"], settings
    )
    return Chara.call(_publish_recordings)(run_dir, request, positive, negative)


def _generate_class(phrases, label, total, settings):
    base, extra = divmod(total, len(phrases))
    plan = [(phrase, base + (index < extra)) for index, phrase in enumerate(phrases)]
    accepted = []
    for index, (phrase, target) in enumerate(plan):
        if target == 0:
            logger.info(
                f"Warning: {label} {phrase!r}: skipping because the planned count is zero"
            )
            continue
        pipeline = PhraseVoiceoverPipeline(
            phrase, label, index, target, settings, len(accepted), total
        )
        accepted.extend(Chara.call(pipeline, f"{label}_{index:03d}")())
        logger.info(
            f"{label}: total {len(accepted)}/{total}; "
            f"phrases processed {index + 1}/{len(plan)}"
        )
    counts = Counter(case.wake_word.wake_word_text for case in accepted)
    totals = [
        {"phrase": phrase, "label": label, "target": target, "accepted": counts[phrase]}
        for phrase, target in plan
    ]
    return accepted, totals


def _publish_recordings(run_dir, request, positive, negative):
    cases = positive[0] + negative[0]
    manifest = {
        "model_name": request["model_name"],
        "positive_phrases": request["positive_phrases"],
        "recordings": [
            {
                "sample_id": case.sample_id,
                "phrase": case.wake_word.wake_word_text,
                "label": case.label,
                "path": case.cropped_file.relative_to(run_dir).as_posix(),
            }
            for case in cases
        ],
        "phrase_totals": positive[1] + negative[1],
    }
    path = run_dir / "recordings.json"
    _validate_recordings(manifest["recordings"], run_dir)
    write_json(path, manifest)
    return path


def _validate_recordings(recordings, run_dir):
    for entry in recordings:
        wav = (run_dir / entry["path"]).resolve()
        if (
            not wav.is_relative_to(run_dir)
            or not wav.is_file()
            or not wav.stat().st_size
        ):
            raise ValueError(
                f"Missing, empty or invalid generated recording: {entry['path']}"
            )
