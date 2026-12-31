import random
import re
import tempfile
import threading
from pathlib import Path

from foundation_kaia.marshalling import FileLikeHandler

from ..archives import BUDGET, extract_archive, write_archive
from ..io import write_json
from .clip_augmentation import MAX_BACKGROUND_SNR_DB, MIN_BACKGROUND_SNR_DB, augment_clips
from .resources import ResourceInstaller, default_specs

_RNG_LOCK = threading.Lock()
_RECIPE = "openwakeword-augment-wav-v2"


def describe_resources(root):
    return dict(
        ResourceInstaller(Path(root)).load(default_specs()),
        augmentation_recipe=_RECIPE,
        background_snr_db=[MIN_BACKGROUND_SNR_DB, MAX_BACKGROUND_SNR_DB],
    )


def augment(root, parameters, samples, audio):
    root = Path(root)
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.TemporaryDirectory(dir=work)
    try:
        folder = Path(temporary.name)
        names = _sample_names(samples)
        _receive(audio, folder / "input.zip")
        source = extract_archive(folder / "input.zip", folder / "input", names)
        manifest = describe_resources(root)
        if manifest != parameters["resources"]:
            raise ValueError(
                "Augmentation resources changed; choose a new run directory"
            )
        resources = ResourceInstaller(root).paths(manifest)
        with _RNG_LOCK:
            files = _compute(source, folder / "output", samples, parameters, resources)
        report = {
            "sample_ids": [s["sample_id"] for s in samples],
            "resources": manifest,
            "recipe": _RECIPE,
            "parameters": parameters,
        }
        write_json(folder / "augmentation.json", report)
        files["augmentation.json"] = folder / "augmentation.json"
        archive = write_archive(folder / "output.zip", files)
    except Exception:
        temporary.cleanup()
        raise
    return _stream(archive, temporary)


def _sample_names(samples):
    names = []
    for sample in samples:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", sample["sample_id"]):
            raise ValueError("Unsafe sample ID")
        if sample["class_label"] not in ("positive", "negative") or sample[
            "split"
        ] not in ("train", "test"):
            raise ValueError("Invalid sample class or split")
        names.append(sample["sample_id"] + ".wav")
    if not names or len(set(names)) != len(names):
        raise ValueError("Empty or duplicate sample IDs")
    return names


def _receive(audio, path):
    size = 0
    with path.open("wb") as stream:
        for chunk in FileLikeHandler.to_bytes_iterable(audio):
            size += len(chunk)
            if size > BUDGET:
                raise ValueError("Audio upload exceeds budget")
            stream.write(chunk)


def _compute(source, destination, samples, parameters, resources):
    import numpy as np
    import soundfile as sf
    import torch

    seed = parameters["seed"]
    batch_size = parameters["augmentation_batch_size"]
    if (
        type(seed) is not int
        or not 0 <= seed < 2**32
        or type(batch_size) is not int
        or batch_size < 1
    ):
        raise ValueError("Invalid augmentation seed or batch size")
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.set_num_threads(1)
    destination.mkdir()
    files = {}
    for start in range(0, len(samples), batch_size):
        group = samples[start : start + batch_size]
        paths = [source / (s["sample_id"] + ".wav") for s in group]
        for path in paths:
            info = sf.info(path)
            if (info.samplerate, info.channels, info.subtype) != (
                16000,
                1,
                "PCM_16",
            ) or not 0 < info.frames <= 32000:
                raise ValueError(f"Invalid normalized WAV: {path.name}")
        batches = list(
            augment_clips(
                [str(path) for path in paths],
                total_length=32000,
                batch_size=len(paths),
                background_clip_paths=resources["background_paths"],
                RIR_paths=resources["rir_paths"],
            )
        )
        if len(batches) != 1 or batches[0].shape != (len(group), 32000):
            raise ValueError("Augmentation output shape mismatch")
        if batches[0].dtype != np.int16:
            raise ValueError("Expected int16 augmentation output")
        for path, values in zip(paths, batches[0]):
            output = destination / path.name
            sf.write(output, values, 16000, subtype="PCM_16")
            files[path.name] = output
    return files


def _stream(archive, temporary):
    try:
        yield from FileLikeHandler.to_bytes_iterable(archive)
    finally:
        temporary.cleanup()
