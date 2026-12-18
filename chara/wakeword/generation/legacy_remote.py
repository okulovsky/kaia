"""Only file exchange and BrainBox tasks run in the host's brainbox environment."""

import json
import zipfile
from pathlib import Path
from uuid import uuid4

from brainbox.deciders import WakewordTraining
from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import extract_archive, write_archive
from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import PARTS
from chara import Chara, logger


def resources(settings, prepare=False):
    return Chara.Apis.brainbox_api.execute(
        WakewordTraining.new_task().generation_resources(settings.canonical(), prepare)
    )


def _exchange(archive, folder, create_task):
    api = Chara.Apis.brainbox_api
    upload_name = "wakeword-audio-" + uuid4().hex + ".zip"
    api.cache.upload(upload_name, archive)
    try:
        result = api.execute(create_task(upload_name))
        download = folder / "result.zip"
        with download.open("wb") as output:
            for chunk in api.cache.open(result):
                output.write(chunk)
        return download
    finally:
        try:
            api.cache.delete(upload_name)
        except Exception as error:
            logger.warning(f"Could not remove uploaded generation audio {upload_name}: {error}")


def normalize(cases, folder):
    folder = Path(folder)
    samples = [{"sample_id": case.sample_id} for case in cases]
    if not samples:
        return cases
    archive = write_archive(folder / "audio.zip", {
        case.sample_id + ".wav": case.crop_audio for case in cases
    })
    download = _exchange(archive, folder, lambda audio: WakewordTraining.new_task().normalize(samples, audio))
    with zipfile.ZipFile(download) as received:
        if received.getinfo("normalization.json").file_size > max(1024, len(cases) * 4096):
            raise ValueError("normalization report exceeds budget")
        report = json.loads(received.read("normalization.json"))
    by_id = {item["sample_id"]: item for item in report}
    if len(by_id) != len(report) or set(by_id) != {case.sample_id for case in cases}:
        raise ValueError("incomplete or duplicate normalization results")
    allowed = {"normalization.json"} | {
        sample_id + ".wav" for sample_id, item in by_id.items() if item["error"] is None
    }
    extracted = extract_archive(download, folder / ("normalized-" + uuid4().hex), allowed)
    for case in cases:
        error = by_id[case.sample_id]["error"]
        if error is None:
            case.normalized_audio = extracted / (case.sample_id + ".wav")
        else:
            case.error = error
            case.error_stage = "normalize"
            case.reason_code = "invalid_audio"
    return cases


def features(cases, settings, resources, folder):
    folder = Path(folder)
    samples = [{
        "sample_id": case.sample_id,
        "lineage_id": case.lineage_id,
        "class_label": case.class_label,
        "split": case.split,
        "file": case.sample_id + ".wav",
    } for case in cases]
    archive = write_archive(folder / "audio.zip", {
        item["file"]: case.normalized_audio for item, case in zip(samples, cases)
    })
    download = _exchange(archive, folder, lambda audio: WakewordTraining.new_task().features(
        settings.canonical(), resources, samples, audio,
    ))
    extracted = extract_archive(
        download, folder / ("received-" + uuid4().hex), {name + ".npy" for name in PARTS},
    )
    for name in PARTS:
        (extracted / (name + ".npy")).replace(folder / (name + ".npy"))
    extracted.rmdir()
    return folder
