"""Thin service boundary around independent server stages."""

from uuid import uuid4

from foundation_kaia.brainbox_utils import BrainboxReportItem
from foundation_kaia.marshalling import FileLikeHandler

try:
    from . import interface as contract
except ImportError:
    import interface as standalone_contract

    contract = standalone_contract


class WakewordTrainingService(contract.IWakewordTraining):
    def __init__(self, installer):
        self.installer = installer
        try:
            from wakeword_core.server import ServerTraining
        except ImportError:
            from brainbox.deciders.voice_analysis.wakeword_training.runtime.server import (
                ServerTraining,
            )
        self.runtime = ServerTraining(installer.resources_folder)

    def _generation(self):
        try:
            from wakeword_core.generation.worker import GenerationWorker
        except ImportError:
            from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.worker import (
                GenerationWorker,
            )
        return GenerationWorker(self.installer.resources_folder)

    def generation_resources(self, parameters, prepare=False):
        return self._generation().resources(parameters, prepare)

    def _generation_session(self):
        try:
            from wakeword_core.generation.session import GenerationSession
        except ImportError:
            from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.session import (
                GenerationSession,
            )
        return GenerationSession(self._generation())

    def begin_generation(self, parameters, voice_models):
        return self._generation_session().begin(parameters, voice_models)

    def generation_step(self, model_name, generation_id, completed=None):
        return self._generation_session().step(model_name, generation_id, completed)

    def generation_sample(self, model_name, generation_id, sample, audio, recognition=None):
        return self._generation_session().sample(model_name, generation_id, sample, audio, recognition)

    def finish_generation(self, model_name, generation_id):
        return self._generation_session().finish(model_name, generation_id)

    def get_generation(self, model_name):
        return self._generation_session().reference(model_name)

    def export_generation(self, reference):
        return self._generation_session().export(reference)

    def export_dataset(self, reference):
        return self._generation_session().export_dataset(reference)

    def train_generated(self, training_id, parameters, expected_dataset, generation):
        if not self.readiness()["ready"]:
            raise RuntimeError("resource_not_ready: run prepare")
        folder = self._generation_session().resolve(generation)
        yield BrainboxReportItem(progress=0.0)
        if __package__:
            from .training_process import TrainingProcess
        else:
            from training_process import TrainingProcess
        yield from TrainingProcess(self.runtime).run(training_id, parameters, expected_dataset, folder)

    def negative_texts(self, parameters, resources, count):
        return self._generation().negative_texts(parameters, resources, count)

    def negative_candidates(self, target_phrases, custom_negative_phrases=None):
        return self._generation().negative_candidates(target_phrases, custom_negative_phrases)

    def normalize(self, samples, audio):
        return self._generation().normalize(samples, audio)

    def augment(self, parameters, samples, audio):
        return self._generation().augment(parameters, samples, audio)

    def augmentation_resources(self):
        return self._generation().augmentation_resources()

    def feature_extractor(self):
        return self._generation().feature_extractor()

    def extract_prepared_features(self, request, audio):
        return self._generation().extract_prepared_features(request, audio)

    def features(self, parameters, resources, samples, audio):
        return self._generation().features(parameters, resources, samples, audio)

    def readiness(self):
        return self.installer.readiness()

    def describe(self, training_id):
        return self.runtime.describe(training_id)

    def train(self, training_id, parameters, expected_dataset, dataset):
        if not self.readiness()["ready"]:
            raise RuntimeError("resource_not_ready: run prepare")
        folder = self._receive_dataset(training_id, dataset)
        yield BrainboxReportItem(progress=0.0)
        if __package__:
            from .training_process import TrainingProcess
        else:
            from training_process import TrainingProcess
        yield from TrainingProcess(self.runtime).run(
            training_id, parameters, expected_dataset, folder
        )

    def _receive_dataset(self, training_id, dataset):
        try:
            from wakeword_core.archives import BUDGET, extract_archive
            from wakeword_core.manifests import FILES
        except ImportError:
            from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import (
                BUDGET,
                extract_archive,
            )
            from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import (
                FILES,
            )
        root = self.runtime.folder(training_id)
        incoming = root / "incoming" / uuid4().hex
        incoming.mkdir(parents=True)
        path = incoming / "dataset.zip"
        size = 0
        with path.open("xb") as output:
            for chunk in FileLikeHandler.to_bytes_iterable(dataset):
                size += len(chunk)
                if size > BUDGET:
                    raise ValueError("dataset exceeds upload budget")
                output.write(chunk)
        return extract_archive(path, incoming / "dataset", FILES)

    def export(self, result):
        from json import loads

        root = self.runtime.folder(result["training_id"])
        reference = root / "reference.json"
        if not reference.exists() or loads(reference.read_text()) != result:
            raise ValueError("result reference mismatch")
        path = root / "artifacts/result.zip"
        if not path.exists():
            raise ValueError("result_missing")
        return path
