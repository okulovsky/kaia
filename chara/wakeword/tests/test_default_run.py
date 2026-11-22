"""Launchers use Chara paths and upload portable datasets without host ML packages."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from chara import Chara
from chara.wakeword.scripts import wakeword
from chara.wakeword.settings import GenerationSettings, TrainingSettings


class DefaultRunTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.api = Mock()
        self.enterContext(patch.object(Chara, "Apis", SimpleNamespace(
            content_folder=self.root, brainbox_api=self.api,
        )))

    def create_dataset(self, model="test_model", words=None):
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.self_test import create_self_test_dataset
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import read_json, write_json
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import identity

        folder = self.root / "wakeword" / model / "generation/portable-dataset"
        create_self_test_dataset(folder, {"fixture": True})
        manifest = read_json(folder / "manifest.json")
        manifest["target"] = {"name": model, "variants": words or ["hello computer"]}
        manifest["corpus_id"] = identity({k: v for k, v in manifest.items() if k != "corpus_id"})
        write_json(folder / "manifest.json", manifest)
        return folder

    def training_settings(self):
        return TrainingSettings(stage_steps=[1, 1, 1], minimum_positive_train=3, minimum_positive_validation=3)

    def test_generation_uses_model_name_and_chara_paths(self):
        generate = Mock(return_value={"status": "complete"})
        with (
            patch("chara.wakeword.scripts.prepare.prepare_generation", return_value={"ready": True}) as prepare,
            patch("chara.wakeword.scripts.prepare.prepare_training") as train_prepare,
            patch("chara.wakeword.generation.pipeline.generate_dataset", generate),
        ):
            wakeword.generate_wakeword("test_model", ["hello computer"])
        parameters, folder = generate.call_args.args
        self.assertEqual(parameters.name, "test_model")
        self.assertEqual(parameters.target_variants, ["hello computer"])
        self.assertEqual(parameters.processing_backend, "brainbox-v1")
        self.assertEqual(folder, self.root / "wakeword/test_model/generation")
        self.assertIs(prepare.call_args.kwargs["settings"], parameters)
        train_prepare.assert_not_called()

    def test_training_links_by_name_without_generation_settings(self):
        dataset = self.create_dataset()
        train = Mock(return_value=SimpleNamespace(model="test_model.onnx", report="report.html"))
        with (
            patch("chara.wakeword.scripts.prepare.prepare_training", return_value={"ready": True}),
            patch("chara.wakeword.scripts.prepare.prepare_generation") as generate_prepare,
            patch("chara.wakeword.training.client.train_dataset", train),
        ):
            wakeword.train_wakeword("test_model", self.training_settings())
        source, settings, requirements, output = train.call_args.args
        self.assertEqual(source, dataset)
        self.assertNotIn("remote_dataset", train.call_args.kwargs)
        self.assertEqual(settings.model_name, "test_model")
        self.assertEqual(requirements["target_variants"], ["hello computer"])
        self.assertEqual(output, self.root / "wakeword/test_model/training")
        generate_prepare.assert_not_called()
        self.api.execute.assert_not_called()

    def test_different_model_does_not_pick_an_unrelated_dataset(self):
        with patch("chara.wakeword.scripts.prepare.prepare_training") as prepare:
            with self.assertRaises(FileNotFoundError):
                wakeword.train_wakeword("other_model")
        prepare.assert_not_called()
        self.api.wait_for_connection.assert_not_called()

    def test_invalid_name_and_empty_words_do_not_connect(self):
        with self.assertRaisesRegex(ValueError, "MODEL_NAME"):
            wakeword.generate_wakeword("../escape", ["hello"])
        with self.assertRaisesRegex(ValueError, "target_variants"):
            wakeword.generate_wakeword("test_model", [])
        self.api.wait_for_connection.assert_not_called()

    def test_training_accepts_another_models_dataset_without_server_generation(self):
        dataset = self.create_dataset("source_model")
        dataset = dataset.rename(self.root / "imported-features")
        train = Mock(return_value=SimpleNamespace(model="new_model.onnx", report="report.html"))
        with (
            patch("chara.wakeword.scripts.prepare.prepare_training", return_value={"ready": True}),
            patch("chara.wakeword.training.client.train_dataset", train),
        ):
            wakeword.train_wakeword("new_model", self.training_settings(), dataset=dataset)
        self.assertEqual(train.call_args.args[0], dataset)
        self.assertEqual(train.call_args.args[1].model_name, "new_model")
        self.assertEqual(train.call_args.args[3], self.root / "wakeword/new_model/training")
        self.api.execute.assert_not_called()

    def test_corrupt_features_fail_before_connecting(self):
        dataset = self.create_dataset()
        (dataset / "positive_features_train.npy").write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError, "hash/path mismatch"):
            wakeword.train_wakeword("test_model", self.training_settings(), dataset=dataset)
        self.api.wait_for_connection.assert_not_called()

    def test_remote_generation_readiness_skips_host_dependency_checks(self):
        from chara.wakeword.generation.environment import check, ready, requirements

        specifications = requirements()
        names = ["ParlerTts", "Vosk", "WakewordTraining"]
        self.api.controllers.status.return_value.controllers = [
            SimpleNamespace(name=name, installed=True) for name in names
        ]

        def storage(name):
            manifest = {specifications[name][0]: specifications[name][1]} if name in specifications else {}
            return SimpleNamespace(is_file=lambda path: True, read=lambda path: json.dumps(manifest))

        self.api.resources.side_effect = storage
        with patch("chara.wakeword.generation.dependencies.issues", side_effect=AssertionError("no host packages required")) as dependencies:
            self.assertTrue(ready(check(self.api, GenerationSettings().build("model", ["computer"]))))
        dependencies.assert_not_called()


if __name__ == "__main__":
    unittest.main()
