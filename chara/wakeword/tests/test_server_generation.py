"""Workflow tests with real processing and portable audio/feature exports."""

import copy
import io
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from chara import Chara
from chara.wakeword.generation.remote import generate_dataset
from chara.wakeword.settings import GenerationSettings, TrainingSettings
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.session import GenerationSession
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.worker import GenerationWorker
from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import read_json
from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import PARTS, validate_dataset


class FakeServer:
    def __init__(self, session):
        self.session = session
        self.records = {}
        self.blobs = {}
        self.synthesized = 0
        self.downloads = []
        self.reject_first_positive = False
        self.fail_first_recognition = False
        self.recognized = 0
        self.jobs = SimpleNamespace(get_job=self.get_job, base_add=self.add_jobs, get_jobs=self.get_jobs)
        self.cache = SimpleNamespace(upload=Mock(side_effect=AssertionError("host must never upload generation data")), open=self.open)

    def get_job(self, job_id):
        if job_id not in self.records:
            raise ValueError("Can't find a job with id " + job_id)
        return self.records[job_id]

    def get_jobs(self, ids):
        return [self.get_job(job_id) for job_id in ids]

    def add_jobs(self, descriptions):
        for description in descriptions:
            self.records[description.id] = SimpleNamespace(id=description.id, description=description, finished=False, error=None, result=None)
        # Execute the dependency graph as the server would: results remain server-side cache keys.
        while any(not job.finished for job in self.records.values()):
            progressed = False
            for job in list(self.records.values()):
                if job.finished:
                    continue
                description = job.description
                dependencies = description.dependencies or {}
                if not all(self.records[key].finished for key in dependencies.values()):
                    continue
                arguments = copy.deepcopy(description.arguments)
                for name, key in dependencies.items():
                    arguments[name] = self.records[key].result
                try:
                    if description.decider == "ParlerTts":
                        self.synthesized += 1
                        stream = io.BytesIO()
                        with wave.open(stream, "wb") as audio:
                            audio.setnchannels(1)
                            audio.setsampwidth(2)
                            audio.setframerate(16000)
                            audio.writeframes(b"\0" * 32000)
                        self.blobs[job.id] = stream.getvalue()
                        job.result = job.id
                    elif description.decider == "Vosk":
                        self.recognized += 1
                        if self.fail_first_recognition and self.recognized == 1:
                            raise RuntimeError("temporary recognition failure")
                        confidence = 0.1 if self.reject_first_positive and self.recognized == 1 else 0.99
                        job.result = [
                            {"word": "hi", "start": 0.0, "end": 0.2, "conf": 0.99},
                            {"word": "computer", "start": 0.2, "end": 0.7, "conf": confidence},
                            {"word": "go", "start": 0.7, "end": 0.9, "conf": 0.99},
                        ]
                    elif description.method == "generation_sample":
                        arguments["audio"] = self.blobs[arguments["audio"]]
                        job.result = self.session.sample(**arguments)
                    elif description.method == "finish_generation":
                        job.result = self.session.finish(**arguments)
                    else:
                        raise AssertionError(description)
                except Exception as error:
                    job.error = str(error)
                job.finished = True
                progressed = True
            if not progressed:
                raise AssertionError("generation dependency graph deadlocked")

    def execute(self, task):
        job = task.to_job_request().jobs[0]
        arguments = job.arguments
        if job.method == "begin_generation":
            return self.session.begin(**arguments)
        if job.method == "generation_step":
            return self.session.step(**arguments)
        if job.method == "get_generation":
            return self.session.reference(**arguments)
        if job.method == "export_generation":
            key = "finished-recordings"
            self.blobs[key] = self.session.export(**arguments).read_bytes()
            return key
        if job.method == "export_dataset":
            key = "finished-features"
            self.blobs[key] = self.session.export_dataset(**arguments).read_bytes()
            return key
        raise AssertionError(job.method)

    def open(self, name):
        self.downloads.append(name)
        yield self.blobs[name]


class ServerGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.worker = GenerationWorker(self.root / "server")
        self.session = GenerationSession(self.worker)
        self.api = FakeServer(self.session)
        self.enterContext(patch.object(Chara, "Apis", SimpleNamespace(brainbox_api=self.api)))
        self.enterContext(patch("chara.wakeword.generation.resources.read_voice_models", return_value={}))
        self.enterContext(patch.object(self.worker, "resources", return_value={"resources": [], "versions": {}}))
        self.enterContext(patch.object(self.worker, "negative_texts", return_value=["commuter"]))
        self.enterContext(patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.resources.ResourceInstaller.paths", return_value={}))

        def features(source, output, manifest, parameters, paths):
            output.mkdir(exist_ok=True)
            for part in PARTS:
                np.save(output / (part + ".npy"), np.zeros((1, 16, 96), dtype=np.float32))

        self.compute = self.enterContext(patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.features.compute", side_effect=features))
        self.settings = GenerationSettings(positive_train=1, positive_test=1, negative_train=1, negative_test=1).build("model", ["computer"])
        self.output = self.root / "host"

    def test_finished_recordings_and_features_are_downloaded_without_intermediate_audio(self):
        result = generate_dataset(self.settings, self.output)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(self.api.synthesized, 4)
        self.assertEqual(self.api.downloads, ["finished-recordings", "finished-features"])
        self.api.cache.upload.assert_not_called()
        self.assertEqual(len(list((self.output / "audio").rglob("*.wav"))), 4)
        self.assertEqual(len(list((self.output / "portable-dataset").glob("*.npy"))), 4)
        reference = result["reference"]
        dataset = self.session.resolve(reference)
        self.assertEqual(validate_dataset(dataset)["corpus_id"], reference["corpus_id"])
        self.assertEqual(validate_dataset(result["dataset_folder"])["corpus_id"], reference["corpus_id"])
        self.assertTrue(Path(result["dataset_archive_path"]).is_file())
        generate_dataset(self.settings, self.output)
        self.assertEqual(self.api.synthesized, 4)
        self.assertEqual(self.api.downloads, ["finished-recordings", "finished-features"])

    def test_missing_or_corrupt_host_features_are_restored_without_resynthesis(self):
        result = generate_dataset(self.settings, self.output)
        features = Path(result["dataset_folder"]) / "positive_features_train.npy"
        features.write_bytes(b"corrupted")
        self.api.blobs.clear()
        generate_dataset(self.settings, self.output)
        self.assertEqual(self.api.synthesized, 4)
        self.assertEqual(self.api.downloads.count("finished-features"), 2)
        self.assertEqual(validate_dataset(result["dataset_folder"])["corpus_id"], result["reference"]["corpus_id"])

    def test_downloaded_dataset_is_uploaded_to_training_without_server_generation(self):
        from chara.wakeword.training.client import TrainingPipeline
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import extract_archive
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import FILES

        result = generate_dataset(self.settings, self.output)
        settings = TrainingSettings(minimum_positive_train=1, minimum_positive_validation=1).build("another_model")
        expected = {"target_variants": ["computer"], "minimum_positive_counts": {"train": 1, "validation": 1}}
        output = self.root / "training"
        output.mkdir()
        pipeline = TrainingPipeline(result["dataset_folder"], settings, expected, output)
        pipeline._validate_source()
        pipeline._prepare_request()
        pipeline.api = SimpleNamespace(cache=SimpleNamespace(upload=Mock()))
        # A fresh training server has no generation session or generation reference.
        with (
            patch.object(pipeline, "_existing_job", return_value=None),
            patch("chara.wakeword.training.submission.Submission.submit", return_value="job") as submit,
            patch("chara.wakeword.training.submission.Submission.follow", return_value={"training": "complete"}),
        ):
            pipeline._train()
        task = submit.call_args.args[0].to_job_request().jobs[0]
        self.assertEqual(task.method, "train")
        cache_name, archive = pipeline.api.cache.upload.call_args.args
        self.assertEqual(task.arguments["dataset"], cache_name)
        extracted = extract_archive(archive, self.root / "new-server/dataset", FILES)
        self.assertEqual(validate_dataset(extracted, expected)["corpus_id"], result["reference"]["corpus_id"])

    def test_rejected_audio_remains_on_server_and_does_not_enter_export(self):
        self.api.reject_first_positive = True
        generate_dataset(self.settings, self.output)
        self.assertEqual(self.api.synthesized, 5)
        manifest = read_json(self.output / "recordings-manifest.json")
        self.assertEqual(len(manifest["samples"]), 4)
        records = [read_json(path) for path in (self.session.folder("model") / "records").glob("*.json")]
        self.assertEqual(sum(not r["accepted"] for r in records), 1)

    def test_recovery_after_cache_expiry_and_local_file_loss_does_not_resynthesize(self):
        generate_dataset(self.settings, self.output)
        self.api.blobs.clear()
        (self.output / "recordings.zip").unlink()
        next((self.output / "audio").rglob("*.wav")).unlink()
        generate_dataset(self.settings, self.output)
        self.assertEqual(self.api.synthesized, 4)
        self.assertEqual(len(list((self.output / "audio").rglob("*.wav"))), 4)

    def test_recognition_failure_retries_without_synthesizing_again(self):
        self.api.fail_first_recognition = True
        generate_dataset(self.settings, self.output)
        self.assertEqual(self.api.synthesized, 4)
        self.assertEqual(self.api.recognized, 3)
        self.assertEqual(len(list((self.output / "audio").rglob("*.wav"))), 4)

    def test_resume_returns_the_same_task_ids_without_reserving_new_samples(self):
        session = self.session.begin(self.settings.canonical(), {})
        first = self.session.step(**session)
        second = self.session.step(**session)
        self.assertEqual(first, second)

    def test_failed_features_resume_without_repeating_audio_generation(self):
        compute = self.compute.side_effect
        self.compute.side_effect = RuntimeError("test feature failure")
        with self.assertRaisesRegex(RuntimeError, "feature generation failed"):
            generate_dataset(self.settings, self.output)
        self.assertEqual(self.api.synthesized, 4)
        self.compute.side_effect = compute
        generate_dataset(self.settings, self.output)
        self.assertEqual(self.api.synthesized, 4)
        self.assertEqual(len(list((self.output / "audio").rglob("*.wav"))), 4)

    def test_training_a_server_dataset_does_not_upload_features(self):
        from chara.wakeword.training.client import TrainingPipeline

        reference = generate_dataset(self.settings, self.output)["reference"]
        settings = TrainingSettings(minimum_positive_train=1, minimum_positive_validation=1).build("model")
        expected = {"target_variants": ["computer"], "minimum_positive_counts": {"train": 1, "validation": 1}}
        output = self.root / "training"
        output.mkdir()
        pipeline = TrainingPipeline(None, settings, expected, output, remote_dataset=reference)
        pipeline._validate_source()
        pipeline._prepare_request()
        pipeline.api = SimpleNamespace(cache=SimpleNamespace(upload=Mock()))
        with (
            patch.object(pipeline, "_existing_job", return_value=None),
            patch("chara.wakeword.training.submission.Submission.submit", return_value="job") as submit,
            patch("chara.wakeword.training.submission.Submission.follow", return_value={"training": "complete"}),
        ):
            pipeline._train()
        task = submit.call_args.args[0].to_job_request().jobs[0]
        self.assertEqual(task.method, "train_generated")
        self.assertEqual(task.arguments["generation"], reference)
        pipeline.api.cache.upload.assert_not_called()

    def test_workflow_runs_with_real_brainbox_dependencies_and_single_decider_planner(self):
        import shutil
        from brainbox import ISelfManagingDecider
        from brainbox.framework.app.serverless_test import ServerlessTest
        from brainbox.framework.controllers import ControllerRegistry

        session = self.session
        synthesized = []

        class Tts(ISelfManagingDecider):
            def get_name(self):
                return "ParlerTts"

            def voiceover_with_description(self, **arguments):
                synthesized.append(arguments["seed"])
                name = self.current_job_id + ".wav"
                with wave.open(str(self.cache_folder / name), "wb") as audio:
                    audio.setnchannels(1)
                    audio.setsampwidth(2)
                    audio.setframerate(16000)
                    audio.writeframes(b"\0" * 32000)
                return name

        class Recognition(ISelfManagingDecider):
            def get_name(self):
                return "Vosk"

            def transcribe_to_array(self, file, model):
                if not (self.cache_folder / file).is_file():
                    raise AssertionError("synthesized audio did not stay in the server cache")
                return [
                    {"word": "hi", "start": 0.0, "end": 0.2, "conf": 0.99},
                    {"word": "computer", "start": 0.2, "end": 0.7, "conf": 0.99},
                    {"word": "go", "start": 0.7, "end": 0.9, "conf": 0.99},
                ]

        class Processing(ISelfManagingDecider):
            def get_name(self):
                return "WakewordTraining"

            def begin_generation(self, parameters, voice_models):
                return session.begin(parameters, voice_models)

            def generation_step(self, model_name, generation_id, completed=None):
                return session.step(model_name, generation_id, completed)

            def generation_sample(self, model_name, generation_id, sample, audio, recognition=None):
                return session.sample(model_name, generation_id, sample, self.cache_folder / audio, recognition)

            def finish_generation(self, model_name, generation_id):
                return session.finish(model_name, generation_id)

            def export_generation(self, reference):
                name = "completed-recordings.zip"
                shutil.copyfile(session.export(reference), self.cache_folder / name)
                return name

            def export_dataset(self, reference):
                name = "completed-features.zip"
                shutil.copyfile(session.export_dataset(reference), self.cache_folder / name)
                return name

        with ServerlessTest(registry=ControllerRegistry([Tts(), Recognition(), Processing()])) as api:
            with (
                patch.object(Chara, "Apis", SimpleNamespace(brainbox_api=api)),
                patch.object(api.cache, "upload", side_effect=AssertionError("no host uploads")) as upload,
                patch.object(api.cache, "open", wraps=api.cache.open) as download,
            ):
                result = generate_dataset(self.settings, self.output)
            upload.assert_not_called()
            self.assertEqual(download.call_count, 2)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(len(synthesized), 4)


if __name__ == "__main__":
    unittest.main()
