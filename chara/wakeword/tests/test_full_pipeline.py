import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from training_fixtures import dataset_fixture

from brainbox.deciders.voice_analysis.wakeword_training.runtime.settings import (
    TrainingSettings,
)
from chara.wakeword.training.full_pipeline import run_full


class FullTests(unittest.TestCase):
    def test_external_dataset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = dataset_fixture(root / "source")
            with (
                patch(
                    "chara.wakeword.training.full_pipeline.run_training",
                    return_value=SimpleNamespace(status="complete", error=None),
                ),
                patch(
                    "chara.wakeword.generation.legacy.run",
                    side_effect=AssertionError("no generation"),
                ),
            ):
                result = run_full(None, TrainingSettings(), root / "full", dataset=data)
                self.assertEqual(result.status, "complete", result.error)
                self.assertTrue((root / "full/full-run.json").exists())
                self.assertFalse((root / "full/generation").exists())

    def test_public_settings_are_the_two_commented_dataclasses(self):
        from dataclasses import is_dataclass
        from chara.wakeword import GenerationSettings, TrainingSettings

        for settings_type in (GenerationSettings, TrainingSettings):
            self.assertTrue(is_dataclass(settings_type))
            self.assertEqual(settings_type.__module__, "chara.wakeword.settings")
