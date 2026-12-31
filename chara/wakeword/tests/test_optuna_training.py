import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from optuna.trial import TrialState

from brainbox.deciders.voice_analysis.wakeword_training.runtime.checkpoints import (
    checkpoint_rank,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import read_json, sha256, write_json
from brainbox.deciders.voice_analysis.wakeword_training.runtime.portable_results import (
    package_result, result_names, verify_result,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.settings import TrainingSettings
from brainbox.deciders.voice_analysis.wakeword_training.runtime.state import append_event
from chara.wakeword.training import tuning
from chara.wakeword.training.client import TrainingPipeline
from chara.wakeword.training.results import unpack_result


class OptunaTrainingTests(unittest.TestCase):
    def test_trial_archive_includes_verified_weights(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in result_names("wakeword", optuna_trial=True):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fixture")
            write_json(root / "config.json", TrainingSettings(optuna_trial=True).canonical())
            write_json(root / "state.json", {"run_id": "run", "fingerprint": "fixture"})
            write_json(root / "metrics.json", {
                "model_sha256": sha256(root / "wakeword.onnx"),
                "dataset_snapshot_sha256": sha256(root / "data-snapshot.json"),
            })
            write_json(root / "checkpoint-selection.json", {
                "final_state_sha256": sha256(root / "final-state.pt"),
            })
            reference = package_result(root, "trial", "request")
            output = root / "received"
            output.mkdir()
            unpack_result(root / "result.zip", output, reference, "wakeword")
            self.assertEqual((output / "final-state.pt").read_bytes(), b"fixture")
            (output / "final-state.pt").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                verify_result(output, reference)

    def test_checkpoint_order_and_pruning(self):
        def rank(recall, rate):
            return checkpoint_rank({"recall": recall, "window_fp_per_hour": rate}, 0.5)

        self.assertGreater(rank(0.2, 0.5), rank(1, 0.51))
        self.assertGreater(rank(0.9, 0.4), rank(0.8, 0))
        self.assertGreater(rank(0.7, 0.6), rank(1, 0.7))
        trials = [
            SimpleNamespace(state=TrialState.COMPLETE, user_attrs={"stage2_recall": value})
            for value in (0.6, 0.9, 0.7, 0.8, 0.5, None)
        ]
        self.assertEqual(tuning.pruning_threshold(trials), 0.7)
        trials[0].state = TrialState.PRUNED
        self.assertIsNone(tuning.pruning_threshold(trials))

    def test_resume_and_extend_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            settings = TrainingSettings(optuna_timeout_hours=1e-10)
            pipeline = TrainingPipeline(None, settings, {}, output)
            pipeline.manifest = {"corpus_id": "fixture"}
            calls = []

            def train(folder, params):
                calls.append(params)
                if len(calls) == 1:
                    raise InterruptedError()
                folder.mkdir(parents=True)
                append_event(folder, {
                    "type": "validation", "stage": 2, "recall": 0.7,
                    "window_fp_per_hour": 0.4,
                })
                write_json(folder / "complete.json", {"reference": {"id": folder.name}})
                write_json(folder / "data-snapshot.json", {"resource_manifest_sha256": "fixture"})
                write_json(folder / "config.json", params.canonical())
                write_json(folder / "result-manifest.json", {})
                (folder / "wakeword.onnx").write_bytes(folder.name.encode())

            with (
                patch.object(pipeline, "run_trial", train),
                patch.object(tuning, "verify_result", return_value={"hashes": {"wakeword.onnx": ""}}),
            ):
                with self.assertRaises(InterruptedError):
                    tuning.run_search(pipeline)
                tuning.run_search(pipeline)
                self.assertEqual(calls[0], calls[1])
                tuning.run_search(pipeline)
                self.assertEqual(len(calls), 2)
                pipeline.settings = replace(settings, optuna_timeout_hours=1)
                with patch.object(tuning, "trial_summary", return_value={
                    "recall": 0.9, "window_fp_per_hour": 0.4, "stage2_recall": 0.9,
                    "pruned": True, "elapsed_seconds": 3600,
                }), self.assertLogs(level="WARNING") as warnings:
                    tuning.run_search(pipeline)
                self.assertIn("pruned after stage 2", warnings.output[0])
                self.assertEqual(len(calls), 3)
                self.assertEqual((output / "wakeword.onnx").read_bytes(), b"000001")
                best = read_json(output / "optuna/best-trial.json")
                self.assertEqual(len(best["parameters"]), 15)
                pipeline.settings = replace(settings, seed=43)
                with self.assertRaisesRegex(ValueError, "request changed"):
                    tuning.run_search(pipeline)
