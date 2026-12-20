"""Extract classifier features from already processed PCM WAVs."""

import re
import tempfile
import wave
from pathlib import Path

from ..archives import extract_archive, write_archive
from ..io import read_json, sha256, write_json
from ..manifests import PARTS, identity

MODEL_NAMES = {"embedding_model.onnx", "melspectrogram.onnx"}
REPORT = "feature-rows.json"


def _extractor(resources):
    from .resources import OPENWAKEWORD_REVISION

    root = (Path(resources) / "generation").resolve()
    manifest = read_json(root / "manifest.json")
    models, paths = [], {}
    for model in manifest["resources"]:
        name = model["id"]
        if model["kind"] != "model" or name not in MODEL_NAMES:
            continue
        path = (root / model["artifacts"][0]["file"]).resolve()
        if not path.is_relative_to(root) or name in paths:
            raise ValueError(f"Invalid extractor resource: {name}")
        paths[name] = str(path)
        models.append(
            {"id": name, "revision": model["revision"], "sha256": sha256(path)}
        )
    if set(paths) != MODEL_NAMES:
        raise ValueError("Install both WakewordTraining extractor models")
    background = read_json(Path(resources) / "background/manifest.json")
    feature_space = {
        "shape": [16, 96],
        "dtype": "float32",
        "recipe": "host-v2",
        "models": sorted(models, key=lambda model: model["id"]),
    }
    return {
        "feature_space": feature_space,
        "extractor_recipe": f"prepared-pcm-v1/{OPENWAKEWORD_REVISION}",
        "background": background,
    }, paths


def describe_extractor(resources):
    return _extractor(resources)[0]


def feature_rows(samples):
    groups = {name: [] for name in PARTS}
    ids = set()
    for sample in sorted(samples, key=lambda item: item["sample_id"]):
        sample_id = sample["sample_id"]
        part = f"{sample['class_label']}_features_{sample['split']}"
        if part not in groups or not re.fullmatch(r"[a-zA-Z0-9_-]+", sample_id):
            raise ValueError(f"Invalid feature sample: {sample_id!r}")
        if sample_id.casefold() in ids:
            raise ValueError(f"Duplicate feature sample: {sample_id}")
        ids.add(sample_id.casefold())
        groups[part].append(
            {
                "index": len(groups[part]),
                "sample_id": sample_id,
                "wav_sha256": sample["processed_sha256"],
            }
        )
    if not all(groups.values()):
        raise ValueError("Prepared features require all four dataset groups")
    return groups


def extract_prepared_features(resources, request, audio):
    from .augmentation import _stream

    extractor, paths = _extractor(resources)
    if extractor != request["extractor"]:
        raise ValueError("Extractor or ACAV profile changed")
    if extractor["feature_space"] != extractor["background"]["feature_space"]:
        raise ValueError("Extractor is incompatible with ACAV")
    work = Path(resources) / "generation/work"
    work.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.TemporaryDirectory(dir=work)
    try:
        folder = Path(temporary.name)
        archive = _extract_archive(folder, request, audio, paths)
        if describe_extractor(resources) != extractor:
            raise ValueError("Extractor resources changed during extraction")
    except Exception:
        temporary.cleanup()
        raise
    return _stream(archive, temporary)


def _extract_archive(folder, request, audio, paths):
    from .augmentation import _receive

    expected = request["rows"]
    names = {row["sample_id"] + ".wav" for rows in expected.values() for row in rows}
    _receive(audio, folder / "input.zip")
    source = extract_archive(
        folder / "input.zip", folder / "input", names | {"manifest.json"}
    )
    manifest = read_json(source / "manifest.json")
    if (
        identity({k: v for k, v in manifest.items() if k != "dataset_id"})
        != request["dataset_id"]
        or manifest["dataset_id"] != request["dataset_id"]
        or feature_rows(manifest["samples"]) != expected
    ):
        raise ValueError("Prepared WAV manifest does not match the feature request")
    files = _compute(source, folder, expected, paths, request["batch_size"])
    write_json(
        folder / REPORT,
        {
            "dataset_id": request["dataset_id"],
            "extractor": request["extractor"],
            "rows": expected,
        },
    )
    return write_archive(folder / "output.zip", {**files, REPORT: folder / REPORT})


def _compute(source, output, groups, paths, batch_size):
    import numpy as np
    from openwakeword.utils import AudioFeatures

    if type(batch_size) is not int or not 1 <= batch_size <= 256:
        raise ValueError("Feature batch size must be between 1 and 256")
    extractor = AudioFeatures(
        device="cpu",
        ncpu=1,
        melspec_model_path=paths["melspectrogram.onnx"],
        embedding_model_path=paths["embedding_model.onnx"],
    )
    files = {}
    for part, rows in groups.items():
        path = output / (part + ".npy")
        mapped = np.lib.format.open_memmap(
            path, mode="w+", dtype=np.float32, shape=(len(rows), 16, 96)
        )
        try:
            for start in range(0, len(rows), batch_size):
                batch = rows[start : start + batch_size]
                wavs = np.stack(
                    [
                        np.frombuffer(_pcm(source, row), dtype="<i2").astype(
                            np.int16, copy=False
                        )
                        for row in batch
                    ]
                )
                vectors = extractor.embed_clips(wavs, batch_size=len(batch), ncpu=1)
                if (
                    vectors.shape != (len(batch), 16, 96)
                    or not np.isfinite(vectors).all()
                ):
                    raise ValueError(f"{part}: expected finite (N,16,96) features")
                mapped[start : start + len(batch)] = vectors
            mapped.flush()
        finally:
            del mapped
        files[path.name] = path
    return files


def _pcm(source, row):
    path = source / (row["sample_id"] + ".wav")
    if sha256(path) != row["wav_sha256"]:
        raise ValueError(f"Prepared WAV hash mismatch: {path.name}")
    with wave.open(str(path), "rb") as wav:
        if (
            wav.getnchannels(),
            wav.getsampwidth(),
            wav.getframerate(),
            wav.getnframes(),
        ) != (1, 2, 16000, 32000):
            raise ValueError(
                f"Expected two seconds of mono PCM16 at 16 kHz: {path.name}"
            )
        pcm = wav.readframes(32000)
    if len(pcm) != 64000:
        raise ValueError(f"Truncated PCM data: {path.name}")
    return pcm
