import tempfile
import unittest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from unittest.mock import patch

from training_fixtures import dataset_fixture

from brainbox.deciders.voice_analysis.wakeword_training.runtime.execution import (
    run_training,
)
from brainbox.deciders.voice_analysis.wakeword_training.runtime.settings import (
    TrainingSettings,
)
from chara.wakeword.generation.io import read_json


def native_runtime_available():
    from brainbox.deciders.voice_analysis.wakeword_training.runtime.dependencies import PACKAGES

    try:
        return all(
            version(name).split("+")[0] == expected.split("+")[0]
            for name, expected in PACKAGES.items()
        )
    except PackageNotFoundError:
        return False


class PipelineTests(unittest.TestCase):
    @unittest.skipUnless(native_runtime_available(), "Native training requires the WakewordTraining image dependencies")
    def test_real_cpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = dataset_fixture(root / "source")
            with patch(
                "chara.wakeword.generation.legacy.run",
                side_effect=AssertionError("no generation"),
            ):
                result = run_training(data, TrainingSettings(), root / "out")
            self.assertEqual(result.status, "complete", result.error)
            self.assertTrue(result.model.exists())
            self.assertTrue(result.report.exists())
            self.assertGreater(
                read_json(root / "out/state.json")["optimizer_updates"], 0
            )
