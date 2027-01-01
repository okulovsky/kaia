import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from brainbox.deciders.voice_analysis.wakeword_training.runtime import manifests
from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import (
    write_archive,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation import (
    prepared_features as worker,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import (
    sha256,
    write_json,
)
from chara import Chara
from chara.wakeword.settings import TrainingSettings
from chara.wakeword.training import prepared_features as client
from chara.wakeword.training import wav_pipeline


def _prepared(root):
    root.mkdir()
    samples = []
    for index, (label, split) in enumerate(
        (
            ("positive", "train"),
            ("positive", "test"),
            ("negative", "train"),
            ("negative", "test"),
        )
    ):
        name = f"clip{index}"
        path = root / (name + ".wav")
        with wave.open(str(path), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes((index + 1).to_bytes(2, "little") * 32000)
        samples.append(
            {
                "class_label": label,
                "split": split,
                "sample_id": name,
                "lineage_id": name,
                "processed_path": path.name,
                "processed_sha256": sha256(path),
            }
        )
    manifest = {
        "schema_version": 1,
        "sample_rate": 16000,
        "window_samples": 32000,
        "model_name": "computer",
        "positive_phrases": ["computer"],
        "samples": samples,
        "settings": {},
        "augmentation": {},
    }
    manifest["dataset_id"] = manifests.identity(manifest)
    write_json(root / "manifest.json", manifest)
    return manifest


class PreparedTrainingTests(unittest.TestCase):
    def test_training_exports_inside_chara_and_keeps_feature_key_across_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "wav"
            _prepared(source)
            space = {
                "shape": [16, 96],
                "dtype": "float32",
                "recipe": "host-v2",
                "models": [],
            }
            api = Mock()
            api.execute.return_value = {
                "feature_space": space,
                "extractor_recipe": "test",
                "background": {
                    "profile_id": "acav-notebook-v1",
                    "feature_space": space,
                },
            }
            stages = []

            def train(task):
                stages.append(Chara.current.folder.name)
                self.assertEqual(
                    task.to_job_request().jobs[0].arguments["dataset"],
                    root / "fixture.zip",
                )
                return {"reference": True}

            def export(output, reference, model_name):
                stages.append(Chara.current.folder.name)
                self.assertEqual(reference, {"reference": True})

            with (
                patch.object(
                    Chara,
                    "Apis",
                    SimpleNamespace(content_folder=root, brainbox_api=api),
                ),
                patch.object(
                    wav_pipeline,
                    "prepare_features",
                    return_value=("feature-key", root / "fixture.zip"),
                ) as features,
                patch.object(wav_pipeline, "portable_folder", return_value=root),
                patch.object(wav_pipeline, "check_readiness", return_value=None),
                patch.object(
                    wav_pipeline,
                    "validate_dataset",
                    return_value={"corpus_id": "corpus"},
                ),
                patch.object(
                    wav_pipeline, "brainbox_training_pipeline", side_effect=train
                ),
                patch.object(wav_pipeline, "_export", side_effect=export),
                patch.object(
                    wav_pipeline, "_verify_training", side_effect=lambda *args: args[-1]
                ),
            ):
                ids = []
                for rate in (1e-4, 2e-4):
                    ids.append(
                        wav_pipeline.train_wakeword(
                            "computer",
                            ["computer"],
                            source,
                            TrainingSettings(
                                optuna_timeout_hours=0,
                                minimum_positive_train=1,
                                minimum_positive_validation=1,
                                stage_learning_rates=[rate, 1e-5, 1e-6],
                            ),
                        )
                    )
            self.assertEqual(stages, ["000-training", "001-export"] * 2)
            self.assertNotEqual(*ids)
            self.assertEqual(features.call_args_list[0], features.call_args_list[1])

    def test_feature_cache_reuses_valid_output_and_recomputes_damaged_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "wav"
            prepared = _prepared(source)
            request = {
                "dataset_id": prepared["dataset_id"],
                "batch_size": 2,
                "target": {"name": "computer", "variants": ["computer"]},
                "extractor": {"feature_space": {"shape": [16, 96]}},
                "rows": worker.feature_rows(prepared["samples"]),
            }

            def simulated_worker(archive, request):
                folder = Chara.current.folder
                paths = {}
                for part in manifests.PARTS:
                    name = f"{part}.npy"
                    np.save(folder / name, np.ones((1, 16, 96), dtype=np.float32))
                    paths[name] = folder / name
                write_json(
                    folder / worker.REPORT,
                    {key: request[key] for key in ("dataset_id", "extractor", "rows")},
                )
                return write_archive(
                    folder / "returned.zip",
                    {**paths, worker.REPORT: folder / worker.REPORT},
                )

            with patch.object(
                client, "_extract", side_effect=simulated_worker
            ) as extract:
                args = (root / "cache", source, prepared, request)
                key, archive = client.prepare_features(*args)
                self.assertEqual(client.prepare_features(*args), (key, archive))
                archive.write_bytes(b"damaged")
                new_key, new_archive = client.prepare_features(*args)
                self.assertEqual(new_key, key)
                self.assertNotEqual(new_archive, archive)
                self.assertEqual(extract.call_count, 2)

    def test_pcm_loader_and_batch_preserve_sample_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "wav"
            prepared = _prepared(source)
            rows = [
                {"sample_id": item["sample_id"], "wav_sha256": item["processed_sha256"]}
                for item in reversed(prepared["samples"])
            ]
            extractor = Mock()
            extractor.embed_clips.side_effect = lambda wavs, **_: np.broadcast_to(
                wavs[:, :1, None], (len(wavs), 16, 96)
            ).astype(np.float32)
            with patch.dict(
                sys.modules,
                {
                    "openwakeword.utils": SimpleNamespace(
                        AudioFeatures=Mock(return_value=extractor)
                    )
                },
            ):
                paths = {name: name for name in worker.MODEL_NAMES}
                files = worker._compute(source, root, {"part": rows}, paths, 2)
            self.assertEqual(np.load(files["part.npy"])[:, 0, 0].tolist(), [4, 3, 2, 1])

    def test_wrong_variants_fail_before_brainbox(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "wav"
            _prepared(source)
            api = Mock()
            with (
                patch.object(
                    Chara,
                    "Apis",
                    SimpleNamespace(content_folder=root, brainbox_api=api),
                ),
                self.assertRaisesRegex(ValueError, "wake word variants mismatch"),
            ):
                wav_pipeline.train_wakeword(
                    "computer",
                    ["assistant"],
                    source,
                    TrainingSettings(
                        minimum_positive_train=1,
                        minimum_positive_validation=1,
                    ),
                )
            api.execute.assert_not_called()
