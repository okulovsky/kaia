"""Standard Install prepares both resource groups and reuses verified files."""

import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

from brainbox.deciders.voice_analysis.wakeword_training.app.installer import WakewordTrainingInstaller
from brainbox.deciders.voice_analysis.wakeword_training.controller import WakewordTrainingController
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.resources import ResourceInstaller
from brainbox.deciders.voice_analysis.wakeword_training.runtime.io import sha256
from chara.wakeword.scripts.prepare import prepare_worker


class ResourceInstallationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        source = self.root / "acav.npy"
        np.save(source, np.zeros((100, 16, 96), dtype=np.float32))
        self.spec = {"profile_id": "fixture", "feature_space": {"shape": [16, 96]},
                     "source": source.as_uri(), "revision": "fixture", "sha256": sha256(source)}
        audio = self.root / "source.wav"
        sf.write(audio, np.zeros(3200, dtype=np.float32), 32000)
        self.generation_specs = [
            {"id": kind, "kind": kind, "source": audio.as_uri(), "revision": "fixture", "sha256": sha256(audio)}
            for kind in ("background_wav", "rir_wav")
        ]
        self.installer = WakewordTrainingInstaller(self.root / "resources")
        self.generation = ResourceInstaller(self.installer.resources_folder / "generation")
        self.enterContext(patch.object(self.installer, "_read_spec", return_value=self.spec))
        self.enterContext(patch.object(self.installer, "_generation_resources", return_value=(self.generation, self.generation_specs)))
        self.enterContext(patch("importlib.metadata.version", return_value="fixture"))

        def download(base, spec):
            target = base / "source.npy.partial"
            shutil.copyfile(source, target)
            return target

        self.download = self.enterContext(patch.object(self.installer, "_download_source", side_effect=download))
        self.controller = WakewordTrainingController()
        self.api = SimpleNamespace(install=Mock(side_effect=self.installer.install_service))
        self.controller.run = Mock(return_value="container")
        self.controller.find_api = Mock(return_value=self.api)
        self.controller.stop = Mock()

    def test_post_install_prepares_all_resources_despite_legacy_marker_and_reuses_them(self):
        self.installer.resources_folder.mkdir()
        self.installer.installation_file.touch()
        self.assertFalse(self.installer.readiness()["ready"])
        self.controller.post_install()
        self.assertTrue(self.installer.installation_file.exists())
        readiness = self.installer.readiness()
        self.assertTrue(readiness["ready"])
        self.assertTrue(readiness["generation_ready"])
        self.assertEqual(readiness["profile"]["profile_id"], "fixture")
        self.assertTrue((self.installer.resources_folder / "background/acav_train.npy").is_file())
        self.assertTrue((self.installer.resources_folder / "background/acav_val.npy").is_file())
        paths = self.generation.paths(self.generation.load(self.generation_specs))
        self.assertEqual(len(paths["background_paths"]), 1)
        self.assertEqual(len(paths["rir_paths"]), 1)
        self.controller.stop.assert_called_once_with("container")
        with patch.object(self.generation, "prepare", side_effect=AssertionError("must reuse resources")):
            self.controller.post_install()
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.api.install.call_count, 2)

    def test_failed_install_clears_success_marker_and_stops_container(self):
        self.installer.resources_folder.mkdir()
        self.installer.installation_file.touch()
        with patch.object(self.installer, "_execute_installation", side_effect=RuntimeError("download failed")):
            with self.assertRaisesRegex(RuntimeError, "download failed"):
                self.controller.post_install()
        self.assertFalse(self.installer.installation_file.exists())
        self.controller.stop.assert_called_once_with("container")

    def test_background_alone_is_not_a_ready_installation(self):
        self.installer.install_service()
        (self.generation.root / "manifest.json").unlink()
        with patch.object(self.generation, "prepare", side_effect=AssertionError("readiness must not download")):
            readiness = self.installer.readiness()
        self.assertFalse(readiness["ready"])
        self.assertFalse(readiness["generation_ready"])
        self.assertIn("generation resources", readiness["reason"])

    def test_fma_archive_is_extracted_inside_worker_and_converted(self):
        archive = self.root / "fma.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("fma_small/000/000001.mp3", b"fixture-mp3")
            output.writestr("fma_small/README.txt", "fixture")
        spec = {"id": "fma.zip", "kind": "background", "source": archive.as_uri(), "revision": "fixture", "sha256": sha256(archive)}

        def convert(command, check):
            self.assertEqual(Path(command[command.index("-i") + 1]).read_bytes(), b"fixture-mp3")
            sf.write(command[-1], np.zeros(1600, dtype=np.float32), 16000)

        with patch("subprocess.run", side_effect=convert) as ffmpeg:
            manifest = self.generation._prepare([spec])
        ffmpeg.assert_called_once()
        artifact = self.generation.root / manifest["resources"][0]["artifacts"][0]["file"]
        info = sf.info(artifact)
        self.assertEqual((info.samplerate, info.channels, info.frames), (16000, 1, 1600))

    def test_resource_zip_rejects_escaping_paths_before_extracting(self):
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import extract_resource_archive

        archive = self.root / "unsafe.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("safe.mp3", b"fixture")
            output.writestr("../escaped.mp3", b"fixture")
        destination = self.root / "extracted"
        with self.assertRaisesRegex(ValueError, "unsafe archive member"):
            extract_resource_archive(archive, destination)
        self.assertFalse((self.root / "escaped.mp3").exists())
        self.assertFalse((destination / "safe.mp3").exists())


class ResourcePreparationClientTests(unittest.TestCase):
    def test_missing_resources_invoke_standard_install_even_when_image_exists(self):
        api = SimpleNamespace(controllers=Mock(), execute=Mock())
        api.controllers.status.return_value.controllers = [SimpleNamespace(name="WakewordTraining", installed=True)]
        api.controllers.install.start.return_value = "installation"
        api.controllers.install.follow_report.return_value = []
        with patch("chara.wakeword.scripts.prepare.training_ready", side_effect=[{"ready": False}, {"ready": True}]):
            self.assertTrue(prepare_worker(api)["ready"])
        api.controllers.install.start.assert_called_once_with("WakewordTraining")
        api.controllers.install.join.assert_called_once_with("installation")
        api.execute.assert_not_called()

    def test_ready_resources_do_not_reinstall(self):
        api = Mock()
        with patch("chara.wakeword.scripts.prepare.training_ready", return_value={"ready": True}):
            self.assertTrue(prepare_worker(api)["ready"])
        api.controllers.install.start.assert_not_called()

    def test_generation_only_reads_resources_after_standard_install(self):
        from chara.wakeword.generation.environment import Check, requirements, setup
        from chara.wakeword.settings import GenerationSettings

        api = SimpleNamespace(controllers=Mock(), execute=Mock(), resources=Mock())
        specifications = requirements()
        api.resources.side_effect = lambda name: SimpleNamespace(
            is_file=lambda path: True,
            read=lambda path: json.dumps({specifications[name][0]: specifications[name][1]}),
        )
        settings = GenerationSettings().build("model", ["computer"])
        with (
            patch("chara.wakeword.generation.environment.check", return_value=[Check("all", "ready", "fixture")]),
            patch("chara.wakeword.scripts.prepare.prepare_worker", return_value={"ready": True}) as install,
            patch("chara.wakeword.generation.remote.resources") as read,
        ):
            setup(api, settings)
        install.assert_called_once_with(api)
        read.assert_called_once_with(settings)
        api.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
