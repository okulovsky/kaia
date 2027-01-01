import re
import shutil
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from brainbox.deciders import WakewordTraining
from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import (
    identity,
)
from chara import Chara

from ..audio_generation.pipeline import _bind_request
from ..common.readiness import check_readiness
from ..generation.io import read_json, sha256, write_json
from ..generation.run_state import run_lock
from ..settings import DatasetPreparationSettings
from .data import inspect_source, split_samples, validate_processed
from .remote import transform


def prepare_wakeword_dataset(model_name, source_dir=None, settings=None, run_dir=None):
    if not isinstance(model_name, str) or not re.fullmatch(
        r"[a-z][a-z0-9_]*", model_name
    ):
        raise ValueError("model_name must be lowercase snake_case")
    readiness_dir = (
        Path(run_dir).resolve().parent / "preparation-readiness"
        if run_dir is not None
        else Chara.Apis.content_folder
        / "wakeword"
        / model_name
        / "preparation-readiness"
    )
    Chara.start(readiness_dir / uuid4().hex)
    Chara.call(check_readiness, "readiness")("preparation")
    root, request, settings = _prepare_request(
        model_name, source_dir, settings, run_dir
    )

    def run_pipeline():
        source = Chara.call(_save_source)(request["source"])
        samples = Chara.call(split_samples, "split")(source, settings)
        normalized = Chara.call(_normalize, "normalize")(
            samples, settings.processing_batch_size
        )
        processed = Chara.call(_augment, "augment")(normalized, request)
        return Chara.call(_publish, "publish")(root, request, samples, processed)

    with run_lock(root):
        _bind_request(root, request)
        if (root / "manifest.json").exists():
            validate_dataset(root)
        Chara.start(root / "orchestration")
        result = Chara.call(run_pipeline, "_prepare_dataset")()
        validate_dataset(root)
        return result


def _prepare_request(model_name, source_dir, settings, run_dir):
    if not re.fullmatch(r"[a-z][a-z0-9_]*", model_name):
        raise ValueError("model_name must be lowercase snake_case")
    settings = settings or DatasetPreparationSettings()
    settings.validate()
    source_dir = _resolve_source_dir(model_name, source_dir)
    source = inspect_source(source_dir, model_name)
    root = _resolve_output_dir(model_name, source_dir, run_dir)
    split_samples(source, settings)
    request = _build_request(model_name, source, settings)
    return root, request, settings


def _resolve_source_dir(model_name, source_dir):
    if source_dir is None:
        source_dir = (
            Chara.Apis.content_folder / "wakeword" / model_name / "audio-generation"
        )
    source_dir = Path(source_dir)
    if not source_dir.is_dir():
        raise FileNotFoundError(
            f"Recording directory not found: {source_dir}. "
            "Run audio generation or create positive/ and negative/ folders "
            "there and add WAV files."
        )
    return source_dir


def _resolve_output_dir(model_name, source_dir, run_dir):
    root = Path(
        run_dir
        or Chara.Apis.content_folder / "wakeword" / model_name / "prepared-dataset"
    ).resolve()
    if Path(source_dir).resolve() == root:
        raise ValueError("Use a separate output directory")
    return root


def _build_request(model_name, source, settings):
    resources = Chara.Apis.brainbox_api.execute(
        WakewordTraining.new_task().augmentation_resources()
    )
    return {
        "model_name": model_name,
        "source": source,
        "settings": asdict(settings),
        "resources": resources,
    }


def _save_source(source):
    return source


def _normalize(samples, batch_size):
    folder, _ = transform(samples, "normalize", batch_size=batch_size)
    return [
        dict(sample, normalized_path=str(folder / (sample["sample_id"] + ".wav")))
        for sample in samples
    ]


def _augment(samples, request):
    parameters = dict(request["settings"], resources=request["resources"])
    return transform(
        samples,
        "augment",
        parameters,
        batch_size=request["settings"]["processing_batch_size"],
    )


def _publish(root, request, samples, processed):
    folder, report = processed
    records = []
    for sample in samples:
        source = folder / (sample["sample_id"] + ".wav")
        validate_processed(source)
        relative = (
            Path("processed-wav")
            / sample["class_label"]
            / sample["split"]
            / source.name
        )
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        records.append(
            dict(
                sample,
                processed_path=relative.as_posix(),
                processed_sha256=sha256(destination),
            )
        )
    manifest = {
        "schema_version": 1,
        "model_name": request["model_name"],
        "positive_phrases": request["source"]["positive_phrases"],
        "settings": request["settings"],
        "sample_rate": 16000,
        "window_samples": 32000,
        "augmentation": report,
        "samples": records,
    }
    manifest["dataset_id"] = identity(manifest)
    write_json(root / "manifest.json", manifest)
    return root


def validate_dataset(root):
    root = Path(root).resolve()
    manifest = read_json(root / "manifest.json")
    if (
        identity({k: v for k, v in manifest.items() if k != "dataset_id"})
        != manifest["dataset_id"]
    ):
        raise ValueError("Prepared dataset identity mismatch")
    samples = manifest["samples"]
    groups = {(sample["class_label"], sample["split"]) for sample in samples}
    expected = {
        (label, split)
        for label in ("positive", "negative")
        for split in ("train", "test")
    }
    if groups != expected or len({s["sample_id"] for s in samples}) != len(samples):
        raise ValueError("Prepared dataset groups or IDs mismatch")
    for sample in manifest["samples"]:
        path = (root / sample["processed_path"]).resolve()
        if not path.is_relative_to(root) or sha256(path) != sample["processed_sha256"]:
            raise ValueError("Prepared WAV path/hash mismatch")
        validate_processed(path)
    return manifest
