"""HF credentials reach the worker without appearing in its Docker command or unrelated requests."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from brainbox.deciders.voice_analysis.wakeword_training.controller import WakewordTrainingController
from brainbox.deciders.voice_analysis.wakeword_training.runtime.hf_auth import download_headers


class HuggingFaceAuthTests(unittest.TestCase):
    def test_container_inherits_token_by_name_and_keeps_cache_in_resources(self):
        configuration = WakewordTrainingController.get_service_run_configuration(None, 20000, None)
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {"HF_TOKEN": "test-only-secret"}),
            patch("brainbox.framework.controllers.docker_controller.run_configuration.GpuRegistry.are_present", return_value=False),
        ):
            context = SimpleNamespace(resource_folder=lambda: Path(folder), machine=SimpleNamespace(user_id=1000, group_id=1000))
            command = configuration.generate_command("worker", "wakeword_training", context)
        self.assertIn("HF_TOKEN", command)
        self.assertEqual(command[command.index("HF_TOKEN") - 1], "--env")
        self.assertNotIn("test-only-secret", " ".join(command))
        self.assertIn("HF_HOME=/resources/huggingface", command)

    def test_public_downloads_remain_available_without_token(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(download_headers("https://huggingface.co/datasets/example"), {})
            configuration = WakewordTrainingController.get_service_run_configuration(None, 20000, None)
            self.assertEqual(configuration.custom_flags, ("--env", "HF_TOKEN"))

    def test_direct_hf_download_uses_token(self):
        with patch.dict(os.environ, {"HF_TOKEN": "test-only-secret"}):
            self.assertEqual(download_headers("https://huggingface.co/datasets/example"), {"Authorization": "Bearer test-only-secret"})

    def test_token_is_not_sent_to_other_hosts_or_plain_http(self):
        with patch.dict(os.environ, {"HF_TOKEN": "test-only-secret"}):
            for url in ("https://os.unil.cloud.switch.ch/fma/fma_small.zip", "https://huggingface.co.example.org/file", "http://huggingface.co/file"):
                self.assertEqual(download_headers(url), {})


if __name__ == "__main__":
    unittest.main()
