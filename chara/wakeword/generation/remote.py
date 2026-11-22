"""Drive a server-owned workflow; download completed recordings and portable features."""

import time
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from brainbox.deciders import WakewordTraining
from brainbox.framework.task import JobDescription
from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import BUDGET, extract_archive, safe_name, write_archive
from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import read_json, sha256, write_json
from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import FILES, normalized, validate_dataset
from chara import Chara


def resources(settings, prepare=False):
    return Chara.Apis.brainbox_api.execute(
        WakewordTraining.new_task().generation_resources(settings.canonical(), prepare)
    )


def _jobs(api, descriptions):
    missing = []
    for description in descriptions:
        try:
            api.jobs.get_job(description.id)
        except Exception as error:
            if "Can't find a job with id " + description.id not in str(error):
                raise RuntimeError("cannot establish generation task state") from error
            missing.append(description)
    if missing:
        try:
            api.jobs.base_add(missing)
        except Exception:
            # A lost response is reconciled by the persisted IDs, never by fresh synthesis.
            for description in missing:
                api.jobs.get_job(description.id)
    ids = [description.id for description in descriptions]
    while True:
        jobs = list(api.jobs.get_jobs(ids))
        if len(jobs) != len(ids) or {job.id for job in jobs} != set(ids):
            raise RuntimeError("BrainBox returned incomplete generation task results")
        if all(job.finished for job in jobs):
            return [{"id": job.id, "finished": True, "error": job.error} for job in jobs]
        time.sleep(1)


def run_session(settings):
    from .resources import read_voice_models

    api = Chara.Apis.brainbox_api
    session = api.execute(WakewordTraining.new_task().begin_generation(settings.canonical(), read_voice_models(settings)))
    completed = None
    while True:
        step = api.execute(WakewordTraining.new_task().generation_step(
            settings.name, session["generation_id"], completed,
        ))
        if step["status"] == "complete":
            reference = step["reference"]
            if reference["model_name"] != settings.name or reference["generation_id"] != session["generation_id"]:
                raise ValueError("generation result belongs to another request")
            return reference
        print("Wakeword generation: " + step["phase"], flush=True)
        descriptions = [JobDescription(**job, batch="generation-" + session["generation_id"]) for job in step["jobs"]]
        completed = _jobs(api, descriptions)


def download_recordings(reference, folder):
    folder = Path(folder)
    api = Chara.Apis.brainbox_api
    archive = folder / "recordings.zip"
    if not archive.is_file() or sha256(archive) != reference["archive_sha256"]:
        cache_name = api.execute(WakewordTraining.new_task().export_generation(reference))
        temporary = folder / "recordings.zip.partial"
        size = 0
        with temporary.open("wb") as output:
            for chunk in api.cache.open(cache_name):
                size += len(chunk)
                if size > reference["archive_size"]:
                    raise ValueError("recordings download exceeds declared size")
                output.write(chunk)
        if size != reference["archive_size"] or sha256(temporary) != reference["archive_sha256"]:
            raise ValueError("recordings download integrity mismatch")
        temporary.replace(archive)
    with zipfile.ZipFile(archive) as received:
        if received.getinfo("recordings-manifest.json").file_size > 32 * 1024**2:
            raise ValueError("recordings manifest exceeds budget")
        import hashlib
        import json
        raw = received.read("recordings-manifest.json")
        if hashlib.sha256(raw).hexdigest() != reference["recordings_manifest_sha256"]:
            raise ValueError("recordings manifest integrity mismatch")
        manifest = json.loads(raw)
    if any(manifest[key] != reference[key] for key in ("model_name", "generation_id", "corpus_id", "target_variants")):
        raise ValueError("recordings belong to a different generation")
    samples = manifest["samples"]
    expected = {sample["file"] for sample in samples}
    if len(expected) != len(samples) or not expected or any(not name.startswith("audio/") or not name.endswith(".wav") for name in expected):
        raise ValueError("invalid recording file list")
    for name in expected:
        safe_name(name)
        if not (folder / name).resolve().is_relative_to(folder.resolve()):
            raise ValueError("recording path escapes output directory")
    manifest_path = folder / "recordings-manifest.json"
    complete = manifest_path.is_file() and sha256(manifest_path) == reference["recordings_manifest_sha256"]
    if not complete or not all((folder / sample["file"]).is_file() and sha256(folder / sample["file"]) == sample["sha256"] for sample in samples):
        extracted = extract_archive(archive, folder / ("received-" + uuid4().hex), expected | {"recordings-manifest.json"})
        for sample in samples:
            path = extracted / sample["file"]
            if sha256(path) != sample["sha256"]:
                raise ValueError("downloaded recording integrity mismatch")
        for name in expected | {"recordings-manifest.json"}:
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            (extracted / name).replace(target)
        # Only empty extraction directories remain; do not remove any user files.
        for directory in sorted((p for p in extracted.rglob("*") if p.is_dir()), reverse=True):
            directory.rmdir()
        extracted.rmdir()
    write_json(folder / "server-generation.json", reference)
    return {"status": "complete", "reference": reference, "recordings": str(folder / "audio"), "archive_path": str(archive)}


def _validate_features(folder, reference):
    manifest = validate_dataset(folder)
    if (
        manifest["corpus_id"] != reference["corpus_id"]
        or manifest["target"]["name"] != reference["model_name"]
        or normalized(manifest["target"]["variants"]) != normalized(reference["target_variants"])
    ):
        raise ValueError("features belong to a different generation")
    return manifest


def download_dataset(reference, folder):
    folder = Path(folder)
    destination = folder / "portable-dataset"
    archive = folder / "dataset.zip"
    try:
        _validate_features(destination, reference)
    except (OSError, ValueError, KeyError, TypeError):
        api = Chara.Apis.brainbox_api
        cache_name = api.execute(WakewordTraining.new_task().export_dataset(reference))
        with TemporaryDirectory(prefix="received-features-", dir=folder) as temporary:
            temporary = Path(temporary)
            received = temporary / "dataset.zip"
            size = 0
            with received.open("wb") as output:
                for chunk in api.cache.open(cache_name):
                    size += len(chunk)
                    if size > BUDGET:
                        raise ValueError("feature archive exceeds budget")
                    output.write(chunk)
            extracted = extract_archive(received, temporary / "dataset", FILES)
            _validate_features(extracted, reference)
            destination.mkdir(parents=True, exist_ok=True)
            # Publish the manifest last, after all verified feature files.
            for name in sorted(FILES - {"manifest.json"}) + ["manifest.json"]:
                (extracted / name).replace(destination / name)
            received.replace(archive)
    else:
        # Rebuild a missing/damaged archive from verified local features without a download.
        write_archive(archive, {name: destination / name for name in FILES})
    return {"dataset_folder": str(destination), "dataset_archive_path": str(archive)}


def generate_dataset(settings, output):
    from .run_state import check_settings, run_lock

    output = Path(output).resolve()
    settings.validate()
    with run_lock(output):
        check_settings(output, settings)
        reference = run_session(settings)
        result = download_recordings(reference, output)
        result.update(download_dataset(reference, output))
        return result
