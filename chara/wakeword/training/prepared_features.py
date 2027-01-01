from pathlib import Path
from uuid import uuid4

from brainbox.deciders import WakewordTraining
from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import (
    extract_archive,
    write_archive,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.prepared_features import (
    REPORT,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import (
    read_json,
    sha256,
    write_json,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.locking import run_lock
from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import (
    FILES,
    PARTS,
    identity,
    npy_header,
    validate_dataset,
)
from chara import Chara, brainbox_pipeline, logger


def prepare_features(cache_dir, source, prepared, request):
    key = identity(request)
    root = cache_dir / key
    with run_lock(root):
        state = root / "attempt.json"
        attempt, cached_archive = _attempt(root, state, request)
        if cached_archive is not None:
            return key, cached_archive
        Chara.start(attempt / "orchestration")
        Chara.call(_extract_and_package)(attempt, source, prepared, request)
        archive = _validate_artifact(attempt, request)
        write_json(state, {"attempt": attempt.name, "complete": True})
        return key, archive


def _attempt(root, state, request):
    if state.exists():
        record = read_json(state)
        attempt = root / record["attempt"]
        if (
            record["complete"]
            or Chara.from_folder(attempt / "orchestration").has_result
        ):
            try:
                archive = _validate_artifact(attempt, request)
            except (OSError, ValueError, KeyError) as error:
                logger.info(f"Recomputing invalid prepared features: {error}")
            else:
                write_json(state, {"attempt": attempt.name, "complete": True})
                return attempt, archive
        else:
            return attempt, None
    attempt = root / uuid4().hex
    attempt.mkdir()
    write_json(attempt / "request.json", request)
    write_json(state, {"attempt": attempt.name, "complete": False})
    return attempt, None


def _extract_and_package(attempt, source, prepared, request):
    archive = Chara.call(_make_input)(source, prepared)
    extracted = Chara.call(_extract)(archive, request)
    return Chara.call(_package)(attempt, extracted, prepared, request)


def _make_input(source, prepared):
    files = {
        f"{s['sample_id']}.wav": source / s["processed_path"]
        for s in prepared["samples"]
    }
    return write_archive(
        Chara.current.folder / "audio.zip",
        {**files, "manifest.json": source / "manifest.json"},
    )


def _extract(archive, request):
    @Chara.phase
    def upload():
        name = f"wakeword-features-{uuid4().hex}.zip"
        Chara.Apis.brainbox_api.cache.upload(name, archive)
        return name

    task = WakewordTraining.new_task().extract_prepared_features(request, audio=upload)
    return receive_file(task)


def receive_file(task):
    result = Chara.call(brainbox_pipeline)([task], result_to_file=True)
    jobs = list(result.read_all())
    if len(jobs) != 1 or jobs[0].error or jobs[0].result is None:
        raise RuntimeError(f"BrainBox file task failed: {jobs}")
    return Path(jobs[0].result)


def _package(attempt, archive, prepared, request):
    folder = extract_archive(
        archive,
        attempt / f"features-{uuid4().hex}",
        {name + ".npy" for name in PARTS} | {REPORT},
    )
    _validate_rows(folder, request)
    parts = {}
    for part in PARTS:
        path = folder / (part + ".npy")
        count = len(request["rows"][part])
        parts[part] = {
            "file": path.name,
            "shape": [count, 16, 96],
            "accepted_original_count": count,
            "sha256": sha256(path),
        }
    manifest = {
        "schema_version": 1,
        "status": "complete",
        "target": request["target"],
        "feature_space": request["extractor"]["feature_space"],
        "preparation": {
            "dataset_id": request["dataset_id"],
            "feature_request_id": identity(request),
            "settings": prepared["settings"],
            "augmentation": prepared["augmentation"],
        },
        "lineage": prepared["samples"],
        "parts": parts,
    }
    manifest["corpus_id"] = identity(manifest)
    write_json(folder / "manifest.json", manifest)
    validate_dataset(folder)
    archive = write_archive(
        attempt / "dataset.zip", {name: folder / name for name in FILES}
    )
    write_json(
        attempt / "artifact.json", {"folder": folder.name, "sha256": sha256(archive)}
    )
    return archive


def _validate_rows(folder, request):
    report = read_json(folder / REPORT)
    if report != {key: request[key] for key in ("dataset_id", "extractor", "rows")}:
        raise ValueError("Feature row mapping or extractor identity mismatch")
    for part in PARTS:
        if npy_header(folder / (part + ".npy")) != [len(request["rows"][part]), 16, 96]:
            raise ValueError(f"{part}: feature rows do not match prepared WAVs")


def _validate_artifact(attempt, request):
    if read_json(attempt / "request.json") != request:
        raise ValueError("Cached feature request mismatch")
    artifact = read_json(attempt / "artifact.json")
    folder = attempt / artifact["folder"]
    _validate_rows(folder, request)
    manifest = validate_dataset(folder)
    if (
        manifest["preparation"]["feature_request_id"] != identity(request)
        or manifest["feature_space"] != request["extractor"]["feature_space"]
        or manifest["target"] != request["target"]
    ):
        raise ValueError("Cached portable feature manifest mismatch")
    archive = attempt / "dataset.zip"
    if sha256(archive) != artifact["sha256"]:
        raise ValueError("Cached dataset ZIP checksum mismatch")
    return archive


def portable_folder(archive):
    return archive.parent / read_json(archive.parent / "artifact.json")["folder"]
