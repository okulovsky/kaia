from collections.abc import Iterable

from foundation_kaia.brainbox_utils import (
    BrainboxReportItem,
    brainbox_endpoint,
    brainbox_websocket,
)
from foundation_kaia.marshalling import JSON, FileLike, service


@service
class IWakewordTraining:
    @brainbox_endpoint
    def begin_generation(self, parameters: JSON, voice_models: JSON) -> JSON: ...

    @brainbox_endpoint
    def generation_step(self, model_name: str, generation_id: str, completed: JSON = None) -> JSON: ...

    @brainbox_endpoint
    def generation_sample(self, model_name: str, generation_id: str, sample: JSON, audio: FileLike, recognition: JSON = None) -> JSON: ...

    @brainbox_endpoint
    def finish_generation(self, model_name: str, generation_id: str) -> JSON: ...

    @brainbox_endpoint
    def get_generation(self, model_name: str) -> JSON: ...

    @brainbox_endpoint
    def export_generation(self, reference: JSON) -> FileLike: ...

    @brainbox_endpoint
    def export_dataset(self, reference: JSON) -> FileLike: ...

    @brainbox_websocket
    def train_generated(self, training_id: str, parameters: JSON, expected_dataset: JSON, generation: JSON) -> Iterable[BrainboxReportItem[JSON]]: ...

    @brainbox_endpoint
    def generation_resources(self, parameters: JSON, prepare: bool = False) -> JSON: ...

    @brainbox_endpoint
    def negative_texts(self, parameters: JSON, resources: JSON, count: int) -> JSON: ...

    @brainbox_endpoint
    def negative_candidates(
        self, target_phrases: list[str], custom_negative_phrases: list[str] | None = None
    ) -> list[str]: ...

    @brainbox_endpoint
    def normalize(self, samples: JSON, audio: FileLike) -> FileLike: ...

    @brainbox_endpoint
    def augment(self, parameters: JSON, samples: JSON, audio: FileLike) -> FileLike: ...

    @brainbox_endpoint
    def augmentation_resources(self) -> JSON: ...

    @brainbox_endpoint
    def feature_extractor(self) -> JSON: ...

    @brainbox_endpoint
    def extract_prepared_features(self, request: JSON, audio: FileLike) -> FileLike: ...

    @brainbox_endpoint
    def features(self, parameters: JSON, resources: JSON, samples: JSON, audio: FileLike) -> FileLike: ...

    @brainbox_endpoint
    def readiness(self) -> JSON: ...

    @brainbox_endpoint
    def describe(self, training_id: str) -> JSON: ...

    @brainbox_websocket
    def train(  # type: ignore[empty-body]
        self,
        training_id: str,
        parameters: JSON,
        expected_dataset: JSON,
        dataset: FileLike,
    ) -> Iterable[BrainboxReportItem[JSON]]: ...

    @brainbox_endpoint
    def export(self, result: JSON) -> FileLike:  # type: ignore[empty-body]
        ...
