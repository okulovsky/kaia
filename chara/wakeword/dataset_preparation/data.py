import hashlib
import random
import re
import wave
from collections import Counter, defaultdict
from pathlib import Path

from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.phrases import (
    tokenize,
)
from chara import logger

from ..generation.io import read_json, sha256


def inspect_source(source_dir, model_name):
    root = Path(source_dir).resolve()
    metadata = {}
    if (root / "recordings.json").is_file():
        metadata = read_json(root / "recordings.json")
        if metadata["model_name"] != model_name:
            raise ValueError("Source model_name differs from the requested model")
        rows = metadata["recordings"]
    else:
        rows = [
            {"path": path.relative_to(root).as_posix(), "label": label}
            for label in ("positive", "negative")
            for path in sorted((root / label).rglob("*"))
            if path.suffix.lower() == ".wav"
        ]
    samples = [_inspect_one(root, row) for row in rows]
    ids = [sample["sample_id"] for sample in samples]
    if len(ids) != len(set(ids)) or {s["class_label"] for s in samples} != {
        "positive",
        "negative",
    }:
        raise ValueError("Source requires unique IDs and both classes")
    return {"samples": samples, "positive_phrases": metadata.get("positive_phrases")}


def _inspect_one(root, row):
    path = (root / row["path"]).resolve()
    if not path.is_relative_to(root) or row["label"] not in ("positive", "negative"):
        raise ValueError("Invalid source path or label")
    with wave.open(str(path), "rb") as audio:
        duration = audio.getnframes() / audio.getframerate()
        frame_size = audio.getnchannels() * audio.getsampwidth()
        if len(audio.readframes(audio.getnframes())) != audio.getnframes() * frame_size:
            raise ValueError(f"Truncated WAV: {path}")
    if not 0 < duration <= 2:
        raise ValueError(f"{path}: expected up to 2 seconds, got {duration:.3f}")
    sample_id = row.get("sample_id", hashlib.sha256(row["path"].encode()).hexdigest())
    if not isinstance(sample_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", sample_id):
        raise ValueError(f"Unsafe sample ID: {sample_id!r}")
    return {
        "sample_id": sample_id,
        "lineage_id": sample_id,
        "source_path": str(path),
        "source_sha256": sha256(path),
        "class_label": row["label"],
        "phrase": row.get("phrase"),
    }


def split_samples(source, settings):
    samples = [dict(sample) for sample in source["samples"]]
    rng = random.Random(settings.seed)
    for label in ("positive", "negative"):
        _split_class_samples(samples, label, source, settings, rng)
    _validate_positive_split_sizes(samples, settings)
    return samples


def _split_class_samples(samples, label, source, settings, rng):
    group = [sample for sample in samples if sample["class_label"] == label]
    target = _validation_sample_count(label, len(group), settings.validation_fraction)
    if label == "positive" and source["positive_phrases"]:
        _stratify(group, source["positive_phrases"], target, rng)
    else:
        _assign_random_split(group, target, rng)


def _validation_sample_count(label, sample_count, validation_fraction):
    if sample_count < 2:
        raise ValueError(f"{label} requires at least two recordings")
    return max(1, min(sample_count - 1, int(sample_count * validation_fraction)))


def _assign_random_split(samples, validation_count, rng):
    rng.shuffle(samples)
    for index, sample in enumerate(samples):
        sample["split"] = "test" if index < validation_count else "train"


def _validate_positive_split_sizes(samples, settings):
    counts = Counter(s["split"] for s in samples if s["class_label"] == "positive")
    for split, minimum in (
        ("train", settings.minimum_positive_train),
        ("test", settings.minimum_positive_validation),
    ):
        if counts[split] < minimum:
            raise ValueError(
                f"positive/{split}: {counts[split]} available, minimum {minimum}"
            )


def _stratify(samples, phrases, target, rng):
    groups = defaultdict(list)
    for sample in samples:
        if not isinstance(sample["phrase"], str):
            raise TypeError("Generated positives require phrase metadata")
        groups[tokenize(sample["phrase"])].append(sample)
    expected = {tokenize(phrase) for phrase in phrases}
    if (
        not expected
        or any(not phrase for phrase in expected)
        or set(groups) != expected
    ):
        raise ValueError("Missing or unexpected positive variants")
    selected, remaining = [], []
    for phrase in sorted(groups):
        group = groups[phrase]
        rng.shuffle(group)
        group[-1]["split"] = "train"
        if len(group) == 1:
            logger.info(f"Warning: {phrase} has one recording, assigned to train")
        else:
            selected.append(group[0])
            remaining.extend(group[1:-1])
    rng.shuffle(remaining)
    selected.extend(remaining[: max(0, target - len(selected))])
    selected_ids = {sample["sample_id"] for sample in selected}
    for sample in samples:
        sample["split"] = "test" if sample["sample_id"] in selected_ids else "train"


def validate_processed(path):
    with wave.open(str(path), "rb") as audio:
        if (
            audio.getnchannels(),
            audio.getsampwidth(),
            audio.getframerate(),
            audio.getnframes(),
        ) != (1, 2, 16000, 32000):
            raise ValueError(f"Expected mono PCM16 16kHz, 32000 samples: {path}")
        if len(audio.readframes(32000)) != 64000:
            raise ValueError(f"Truncated prepared WAV: {path}")
