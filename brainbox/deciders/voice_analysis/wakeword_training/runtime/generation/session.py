"""Server-owned generation workflow. Plans carry metadata and cache references only."""

import re
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from foundation_kaia.marshalling import FileLikeHandler

from ..archives import BUDGET, write_archive
from ..io import read_json, sha256, write_json
from ..locking import run_lock
from ..manifests import FILES, PARTS, identity, npy_header, validate_dataset
from .settings import GROUPS, GenerationSettings
from .voices import VoiceDescriptionGenerator


class GenerationSession:
    def __init__(self, worker):
        self.worker = worker
        self.models = worker.root.parent / "models"

    def folder(self, model_name):
        if not isinstance(model_name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", model_name):
            raise ValueError("unsafe model name")
        return self.models / model_name / "generation"

    def begin(self, parameters, voice_models):
        settings = GenerationSettings(**parameters).validate()
        folder = self.folder(settings.name)
        resources = self.worker.resources(parameters)
        resources["voice_models"] = voice_models
        request = {"parameters": settings.canonical(), "resources": resources}
        request["generation_id"] = identity(request)
        with run_lock(folder):
            path = folder / "request.json"
            if not path.exists() and any(item.name != ".wakeword.lock" for item in folder.iterdir()):
                raise ValueError("server generation folder has data without its request metadata")
            if path.exists() and read_json(path) != request:
                raise ValueError("generation settings or resources changed; use a new MODEL_NAME")
            write_json(path, request)
            if not (folder / "state.json").exists():
                write_json(folder / "state.json", {
                    "attempts": dict.fromkeys(GROUPS, 0),
                    "accepted": {group: [] for group in GROUPS}, "pending": None,
                })
        return {"model_name": settings.name, "generation_id": request["generation_id"]}

    def _request(self, model_name, generation_id):
        folder = self.folder(model_name)
        request = read_json(folder / "request.json")
        expected_id = identity({key: request[key] for key in ("parameters", "resources")})
        if request["generation_id"] != generation_id or generation_id != expected_id:
            raise ValueError("generation identity mismatch")
        return folder, request

    @staticmethod
    def _task_id(generation_id, name):
        return str(uuid5(NAMESPACE_URL, generation_id + "/" + name))

    def step(self, model_name, generation_id, completed=None):
        folder, request = self._request(model_name, generation_id)
        with run_lock(folder):
            if (folder / "reference.json").exists():
                return {"status": "complete", "reference": self.reference(model_name)}
            state = read_json(folder / "state.json")
            pending = state["pending"]
            if pending:
                if completed is None:
                    return pending
                jobs = {item["id"]: item for item in completed}
                if set(jobs) != {job["id"] for job in pending["jobs"]} or not all(j["finished"] for j in jobs.values()):
                    raise ValueError("incomplete generation job results")
                if pending["phase"] == "features":
                    state["pending"] = None
                    state["feature_attempt"] = state.get("feature_attempt", 0) + 1
                    write_json(folder / "state.json", state)
                    raise RuntimeError("feature generation failed; fix the error and resume: " + str(next(iter(jobs.values()))["error"]))
                retry_samples, retry_jobs = [], []
                fatal = next((item["error"] for item in jobs.values() if item["error"] and any(
                    token in item["error"].lower() for token in ("out of memory", "not installed", "no such file", "unsupported language")
                )), None)
                for sample in pending["samples"]:
                    record_path = folder / "records" / (sample["sample_id"] + ".json")
                    recognition_job = jobs.get(sample["task_ids"]["recognition"])
                    voice_job = jobs.get(sample["task_ids"]["voiceover"])
                    accepted_record = record_path.exists() and read_json(record_path)["accepted"]
                    if (sample["class_label"] == "positive" and recognition_job and recognition_job["error"]
                            and not (voice_job and voice_job["error"]) and sample.get("recognition_attempt", 0) < 2
                            and not accepted_record and not fatal):
                        sample = dict(sample, task_ids=dict(sample["task_ids"]))
                        sample["recognition_attempt"] = sample.get("recognition_attempt", 0) + 1
                        suffix = sample["sample_id"] + "/retry/" + str(sample["recognition_attempt"])
                        sample["task_ids"]["recognition"] = self._task_id(generation_id, suffix + "/recognition")
                        sample["task_ids"]["process"] = self._task_id(generation_id, suffix + "/process")
                        if record_path.exists():
                            write_json(folder / "recognition_errors" / (suffix.replace("/", "_") + ".json"), read_json(record_path))
                            record_path.unlink()
                        write_json(folder / "requests" / (sample["sample_id"] + ".json"), sample)
                        retry_jobs.extend([
                            {"id": sample["task_ids"]["recognition"], "decider": "Vosk", "method": "transcribe_to_array",
                             "arguments": {"file": None, "model": "en"}, "dependencies": {"file": sample["task_ids"]["voiceover"]}},
                            {"id": sample["task_ids"]["process"], "decider": "WakewordTraining", "method": "generation_sample",
                             "arguments": {"model_name": model_name, "generation_id": generation_id, "sample": sample, "audio": None, "recognition": None},
                             "dependencies": {"audio": sample["task_ids"]["voiceover"], "recognition": sample["task_ids"]["recognition"]}},
                        ])
                        retry_samples.append(sample)
                        continue
                    if record_path.exists():
                        record = read_json(record_path)
                    else:
                        errors = [j["error"] for j in jobs.values() if j["error"] and j["id"] in sample["task_ids"].values()]
                        if not errors:
                            raise RuntimeError("sample task finished without a server record")
                        record = dict(sample, accepted=False, error="; ".join(errors), reason_code="worker_failed")
                        write_json(record_path, record)
                    if record["accepted"]:
                        path = folder / record["file"]
                        if not path.is_file() or sha256(path) != record["sha256"]:
                            raise ValueError("accepted server recording is missing or damaged")
                        state["accepted"][sample["group"]].append(sample["sample_id"])
                state["pending"] = None
                if fatal:
                    write_json(folder / "state.json", state)
                    raise RuntimeError("generation worker failure; fix the resource and resume: " + fatal)
                if retry_samples:
                    state["pending"] = {"status": "running", "phase": pending["phase"], "samples": retry_samples, "jobs": retry_jobs}
                    write_json(folder / "state.json", state)
                    return state["pending"]
            settings = GenerationSettings(**request["parameters"]).validate()
            group = next((g for g in GROUPS if len(state["accepted"][g]) < settings.counts[g]), None)
            if group is None:
                job = {
                    "id": self._task_id(generation_id, "features/" + str(state.get("feature_attempt", 0))),
                    "decider": "WakewordTraining", "method": "finish_generation",
                    "arguments": {"model_name": model_name, "generation_id": generation_id},
                }
                pending = {"status": "running", "phase": "features", "jobs": [job]}
            else:
                pending = self._plan_samples(folder, request, state, settings, group)
            state["pending"] = pending
            write_json(folder / "state.json", state)
            return pending

    def _plan_samples(self, folder, request, state, settings, group):
        start = state["attempts"][group]
        count = min(settings.batch_size, settings.counts[group] - len(state["accepted"][group]), 3 * settings.counts[group] - start)
        if count <= 0:
            raise RuntimeError(f"{group}: generation attempt budget exhausted; rejected records remain on the server")
        positive = group.startswith("positive")
        texts = settings.target_variants
        if not positive:
            path = folder / (group + "-texts.json")
            if not path.exists():
                write_json(path, self.worker.negative_texts(request["parameters"], request["resources"], settings.counts[group]))
            texts = read_json(path)
            if not texts:
                raise ValueError("negative text generator produced no usable phrases")
        jobs, samples = [], []
        generation_id = request["generation_id"]
        offset = sum(3 * settings.counts[g] for g in GROUPS[:GROUPS.index(group)])
        for index in range(start, start + count):
            seed = settings.seed + offset + index
            sample_id = identity({"generation_id": generation_id, "group": group, "index": index})[:32]
            task_ids = {stage: self._task_id(generation_id, sample_id + "/" + stage) for stage in ("voiceover", "recognition", "process")}
            sample = {
                "sample_id": sample_id, "lineage_id": sample_id, "group": group,
                "class_label": group.rsplit("_", 1)[0], "split": group.rsplit("_", 1)[1],
                "seed": seed, "text": texts[seed % len(texts)] if positive else texts[index % len(texts)],
                "voice_description": VoiceDescriptionGenerator().describe(seed), "task_ids": task_ids,
            }
            write_json(folder / "requests" / (sample_id + ".json"), sample)
            jobs.append({
                "id": task_ids["voiceover"], "decider": "ParlerTts", "method": "voiceover_with_description",
                "arguments": {"text": settings.prefix + sample["text"] + settings.suffix if positive else sample["text"],
                              "description": sample["voice_description"], "model": "mini-v1", "seed": seed},
            })
            dependencies = {"audio": task_ids["voiceover"]}
            if positive:
                jobs.append({"id": task_ids["recognition"], "decider": "Vosk", "method": "transcribe_to_array",
                             "arguments": {"file": None, "model": "en"}, "dependencies": {"file": task_ids["voiceover"]}})
                dependencies["recognition"] = task_ids["recognition"]
            jobs.append({"id": task_ids["process"], "decider": "WakewordTraining", "method": "generation_sample",
                         "arguments": {"model_name": settings.name, "generation_id": generation_id,
                                       "sample": sample, "audio": None, "recognition": None}, "dependencies": dependencies})
            samples.append(sample)
        state["attempts"][group] += count
        return {"status": "running", "phase": group, "samples": samples, "jobs": jobs}

    def sample(self, model_name, generation_id, sample, audio, recognition=None):
        import soundfile as sf
        from .normalization import normalize
        from .verification import verify

        folder, request = self._request(model_name, generation_id)
        sample_id = sample.get("sample_id", "")
        if not re.fullmatch(r"[0-9a-f]{32}", sample_id):
            raise ValueError("unsafe sample id")
        if read_json(folder / "requests" / (sample_id + ".json")) != sample:
            raise ValueError("sample request mismatch")
        record_path = folder / "records" / (sample_id + ".json")
        if record_path.exists():
            return {"sample_id": sample_id, "accepted": read_json(record_path)["accepted"]}
        settings = GenerationSettings(**request["parameters"]).validate()
        source = folder / "source" / (sample_id + ".wav")
        source.parent.mkdir(exist_ok=True)
        record = dict(sample, accepted=False)
        try:
            size = 0
            with source.open("wb") as output:
                for chunk in FileLikeHandler.to_bytes_iterable(audio):
                    size += len(chunk)
                    if size > BUDGET:
                        raise ValueError("sample audio exceeds upload budget")
                    output.write(chunk)
            cropped = source
            if sample["class_label"] == "positive":
                cropped = folder / "crops" / source.name
                cropped.parent.mkdir(exist_ok=True)
                with sf.SoundFile(source) as stream:
                    crop = verify(sample["text"], recognition, len(stream) / stream.samplerate,
                                  settings.prefix, settings.suffix, settings.min_vosk_confidence, settings.target_variants)
                    stream.seek(round(crop.start * stream.samplerate))
                    data = stream.read(round((crop.end - crop.start) * stream.samplerate))
                    if not len(data):
                        raise ValueError("empty crop")
                    sf.write(cropped, data, stream.samplerate, subtype="PCM_16")
            relative = f"audio/{sample['class_label']}/{sample['split']}/{sample_id}.wav"
            destination = folder / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            normalize(cropped, destination)
            record.update(accepted=True, file=relative, sha256=sha256(destination), size=destination.stat().st_size)
        except (ValueError, RuntimeError, OSError) as error:
            record.update(error=str(error), reason_code=getattr(error, "reason", "invalid_audio"))
        write_json(record_path, record)
        return {"sample_id": sample_id, "accepted": record["accepted"]}

    def finish(self, model_name, generation_id):
        from .features import compute
        from .resources import ResourceInstaller

        folder, request = self._request(model_name, generation_id)
        with run_lock(folder):
            if (folder / "reference.json").exists():
                return self.reference(model_name)
            settings, resources = self.worker._settings_and_resources(request["parameters"], request["resources"])
            state = read_json(folder / "state.json")
            if any(len(state["accepted"][g]) != settings.counts[g] for g in GROUPS):
                raise ValueError("cannot finish an incomplete dataset")
            records = [read_json(folder / "records" / (sample_id + ".json")) for g in GROUPS for sample_id in state["accepted"][g]]
            for record in records:
                if not record["accepted"] or sha256(folder / record["file"]) != record["sha256"]:
                    raise ValueError("server recording integrity mismatch")
            samples = [{k: record[k] for k in ("sample_id", "lineage_id", "class_label", "split", "file")} for record in records]
            dataset = folder / "dataset"
            compute(folder, dataset, {"samples": samples}, settings.canonical(), ResourceInstaller(self.worker.root).paths(resources))
            manifest = self._manifest(settings, resources, records, dataset)
            write_json(dataset / "manifest.json", manifest)
            validate_dataset(dataset)
            recordings = {"schema_version": 1, "model_name": model_name, "generation_id": generation_id,
                          "corpus_id": manifest["corpus_id"], "target_variants": settings.target_variants,
                          "samples": [{k: r[k] for k in ("sample_id", "lineage_id", "class_label", "split", "text", "file", "sha256", "size")} for r in records]}
            write_json(folder / "recordings-manifest.json", recordings)
            files = {r["file"]: folder / r["file"] for r in records}
            files["recordings-manifest.json"] = folder / "recordings-manifest.json"
            archive = write_archive(folder / "recordings.zip", files)
            reference = {"schema_version": 1, "model_name": model_name, "generation_id": generation_id,
                         "corpus_id": manifest["corpus_id"], "target_variants": settings.target_variants,
                         "counts": settings.counts, "archive_sha256": sha256(archive), "archive_size": archive.stat().st_size,
                         "recordings_manifest_sha256": sha256(folder / "recordings-manifest.json")}
            write_json(folder / "reference.json", reference)
            return reference

    @staticmethod
    def _manifest(settings, resources, records, dataset):
        manifest = {
            "schema_version": 1, "status": "complete", "target": {"name": settings.name, "variants": settings.target_variants},
            "preparation": {k: v for k, v in settings.canonical().items() if k not in ("resource_folder", "resource_specs")},
            "feature_space": {"shape": [16, 96], "dtype": "float32", "recipe": "host-v2", "models": [
                {k: r[k] for k in ("id", "revision", "sha256")} for r in resources["resources"] if r["kind"] == "model"
            ]},
            "lineage": [{k: r[k] for k in ("sample_id", "lineage_id", "class_label", "split")} for r in records], "parts": {},
        }
        for part in PARTS:
            path = dataset / (part + ".npy")
            group = part.replace("_features", "")
            manifest["parts"][part] = {"file": path.name, "sha256": sha256(path), "shape": npy_header(path),
                                       "accepted_original_count": settings.counts[group]}
        manifest["corpus_id"] = identity(manifest)
        return manifest

    def reference(self, model_name):
        path = self.folder(model_name) / "reference.json"
        if not path.is_file():
            raise FileNotFoundError(f"No completed server dataset for {model_name}; run generation first")
        return read_json(path)

    def resolve(self, reference):
        if self.reference(reference["model_name"]) != reference:
            raise ValueError("server generation reference mismatch")
        folder, _ = self._request(reference["model_name"], reference["generation_id"])
        manifest = validate_dataset(folder / "dataset")
        if manifest["corpus_id"] != reference["corpus_id"]:
            raise ValueError("server dataset identity mismatch")
        return folder / "dataset"

    def export(self, reference):
        if self.reference(reference["model_name"]) != reference:
            raise ValueError("server generation reference mismatch")
        path = self.folder(reference["model_name"]) / "recordings.zip"
        if sha256(path) != reference["archive_sha256"]:
            raise ValueError("server recordings archive integrity mismatch")
        return path

    def export_dataset(self, reference):
        folder = self.folder(reference["model_name"])
        with run_lock(folder):
            dataset = self.resolve(reference)
            return write_archive(folder / "dataset.zip", {name: dataset / name for name in FILES})
