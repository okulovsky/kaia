import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from chara import Chara
from chara.wakeword.dataset_preparation import (
    DatasetPreparationSettings,
    pipeline,
    prepare_wakeword_dataset,
)
from chara.wakeword.dataset_preparation.data import split_samples


def write_wav(path, frames=16000):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(bytes(frames * 2))


def transform(samples, method, parameters=None, batch_size=64):
    folder = Chara.current.folder / method
    for sample in samples:
        write_wav(folder / (sample["sample_id"] + ".wav"), 32000)
    return folder, {"recipe": "fixture", "resources": {}}


class PreparationTests(unittest.TestCase):
    def test_default_input_uses_model_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "wakeword/computer_v1/audio-generation"
            for label in ("positive", "negative"):
                for index in range(4):
                    write_wav(source / label / f"{index}.wav")
            api = Mock()
            api.execute.return_value = {"fixture": True}
            with (
                patch.object(
                    Chara,
                    "Apis",
                    SimpleNamespace(brainbox_api=api, content_folder=root),
                ),
                patch.object(pipeline, "transform", side_effect=transform),
                patch.object(pipeline, "check_readiness", return_value=None),
            ):
                output = prepare_wakeword_dataset(
                    "computer_v1", settings=self.settings()
                )
                self.assertEqual(output, root / "wakeword/computer_v1/prepared-dataset")
                self.assertEqual(len(pipeline.validate_dataset(output)["samples"]), 8)

    def test_worker_returns_wav_archive_with_matching_ids(self):
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import (
            write_archive,
        )
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation import (
            augmentation,
        )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_wav(root / "source.wav", 32000)
            incoming = write_archive(
                root / "input.zip", {"sample.wav": root / "source.wav"}
            )
            samples = [
                {"sample_id": "sample", "class_label": "negative", "split": "test"}
            ]
            with (
                patch.object(
                    augmentation, "describe_resources", return_value={"fixture": 1}
                ),
                patch.object(augmentation.ResourceInstaller, "paths", return_value={}),
                patch.object(
                    augmentation,
                    "_compute",
                    return_value={"sample.wav": root / "source.wav"},
                ),
            ):
                stream = augmentation.augment(
                    root, {"resources": {"fixture": 1}}, samples, incoming
                )
                output = root / "output.zip"
                output.write_bytes(b"".join(stream))
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(
                    set(archive.namelist()), {"sample.wav", "augmentation.json"}
                )

    def settings(self):
        return DatasetPreparationSettings(
            minimum_positive_train=1, minimum_positive_validation=1
        )

    def test_stratification_prioritizes_coverage(self):
        samples = [
            {"sample_id": f"p{i}", "class_label": "positive", "phrase": f"word{i // 2}"}
            for i in range(8)
        ] + [
            {"sample_id": f"n{i}", "class_label": "negative", "phrase": None}
            for i in range(2)
        ]
        result = split_samples(
            {"samples": samples, "positive_phrases": [f"word{i}" for i in range(4)]},
            self.settings(),
        )
        self.assertEqual(sum(s["split"] == "test" for s in result), 5)

    def test_publishes_and_reuses_wav_dataset(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for label in ("positive", "negative"):
                for index in range(4):
                    write_wav(root / "source" / label / f"{index}.wav")
            api = Mock()
            api.execute.return_value = {"fixture": True}
            with (
                patch.object(Chara, "Apis", SimpleNamespace(brainbox_api=api)),
                patch.object(pipeline, "check_readiness", return_value=None),
                patch.object(
                    pipeline, "transform", side_effect=transform
                ) as processing,
            ):
                args = {
                    "model_name": "computer_v1",
                    "source_dir": root / "source",
                    "settings": self.settings(),
                    "run_dir": root / "prepared",
                }
                output = prepare_wakeword_dataset(**args)
                manifest = pipeline.validate_dataset(output)
                self.assertEqual(len(manifest["samples"]), 8)
                self.assertEqual(prepare_wakeword_dataset(**args), output)
                self.assertEqual(processing.call_count, 2)
                write_wav(root / "source/positive/0.wav", 40000)
                with self.assertRaisesRegex(ValueError, "up to 2 seconds"):
                    prepare_wakeword_dataset(**args)
