from uuid import uuid4
import shutil

from brainbox.deciders import WakewordTraining
from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import (
    extract_archive,
    write_archive,
)
from chara import Chara, brainbox_pipeline

from ..generation.io import read_json


def transform(samples, method, parameters=None, batch_size=64):
    folder = Chara.current.folder
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    if not samples:
        raise ValueError("samples must not be empty")
    batches = [samples[start:start + batch_size] for start in range(0, len(samples), batch_size)]

    @Chara.phase
    def upload():
        names = []
        for index, batch in enumerate(batches):
            archive = write_archive(folder / f"input-{index:06d}.zip", _input_files(batch))
            name = f"wakeword-{uuid4().hex}.zip"
            Chara.Apis.brainbox_api.cache.upload(name, archive)
            names.append(name)
        return names

    uploaded = Chara.previous.result
    tasks = []
    for index, (batch, name) in enumerate(zip(batches, uploaded)):
        batch_parameters = parameters
        if method == "augment" and parameters is not None:
            batch_parameters = dict(parameters, seed=(parameters["seed"] + index) % 2**32)
        tasks.append(_create_transform_task(batch, method, batch_parameters, name))
    archives = _execute_transform(tasks, method)
    output = folder / f"combined-{uuid4().hex}"
    output.mkdir()
    reports = []
    for batch, archive in zip(batches, archives):
        extracted, report = _extract_transform_result(archive, folder, _input_files(batch), batch, method)
        for sample in batch:
            name = sample["sample_id"] + ".wav"
            shutil.copyfile(extracted / name, output / name)
        reports.append(report)
    return output, _combine_reports(reports, samples, method)


def _input_files(samples):
    return {
        s["sample_id"] + ".wav": s.get("normalized_path", s["source_path"])
        for s in samples
    }


def _create_transform_task(samples, method, parameters, uploaded):
    task = getattr(WakewordTraining.new_task(), method)
    metadata = [
        {k: s[k] for k in ("sample_id", "class_label", "split")} for s in samples
    ]
    if parameters is None:
        return task(samples=metadata, audio=uploaded)
    return task(samples=metadata, audio=uploaded, parameters=parameters)


def _execute_transform(tasks, method):
    result = Chara.call(brainbox_pipeline)(tasks, result_to_file=True)
    items = list(result.read_all())
    if len(items) != len(tasks) or any(item.error is not None for item in items):
        raise RuntimeError(f"{method} failed: {items}")
    return [item.result for item in items]


def _combine_reports(reports, samples, method):
    if method == "normalize":
        return [entry for report in reports for entry in report]
    return {
        "sample_ids": [sample["sample_id"] for sample in samples],
        "resources": reports[0]["resources"],
        "recipe": reports[0]["recipe"],
        "parameters": reports[0]["parameters"],
        "batches": reports,
    }


def _extract_transform_result(archive, folder, files, samples, method):
    report_name = "normalization.json" if method == "normalize" else "augmentation.json"
    extracted = extract_archive(
        archive,
        folder / f"received-{uuid4().hex}",
        {*files, report_name},
    )
    report = read_json(extracted / report_name)
    _validate_transform_report(report, samples, method)
    return extracted, report


def _validate_transform_report(report, samples, method):
    if method == "normalize":
        if len(report) != len(samples) or {r["sample_id"] for r in report} != {
            s["sample_id"] for s in samples
        }:
            raise ValueError("Normalization ID mismatch")
        errors = [r for r in report if r["error"] is not None]
        if errors:
            raise ValueError(f"Normalization failed: {errors}")
    else:
        if report["sample_ids"] != [s["sample_id"] for s in samples]:
            raise ValueError("Augmentation ID/order mismatch")
