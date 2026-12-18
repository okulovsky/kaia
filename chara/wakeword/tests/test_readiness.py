import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from chara import Chara
from chara.wakeword.common.readiness import check_readiness


class ReadinessTests(unittest.TestCase):
    def test_missing_image_stops_before_work(self):
        api = Mock()
        api.controllers.status.return_value.controllers = []
        with (
            patch.object(Chara, "Apis", SimpleNamespace(brainbox_api=api)),
            patch("chara.wakeword.common.readiness.logger.info") as log,
            self.assertRaisesRegex(RuntimeError, "prerequisites are missing"),
        ):
            check_readiness("training")
        self.assertIn("MISSING", log.call_args.args[0])
        api.resources.assert_not_called()

    def test_training_checks_generation_and_background_resources(self):
        api = Mock()
        api.controllers.status.return_value.controllers = [
            SimpleNamespace(name="WakewordTraining", installed=True)
        ]
        api.resources.return_value.is_file.side_effect = lambda name: (
            name != "background/manifest.json"
        )
        with (
            patch.object(Chara, "Apis", SimpleNamespace(brainbox_api=api)),
            patch("chara.wakeword.common.readiness.logger.info") as log,
            self.assertRaisesRegex(RuntimeError, "prerequisites are missing"),
        ):
            check_readiness("training")
        self.assertEqual(len(log.call_args_list), 3)
        self.assertIn("MISSING", log.call_args_list[-1].args[0])
