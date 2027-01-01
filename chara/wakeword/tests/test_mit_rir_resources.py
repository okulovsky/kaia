"""Direct MIT ZIP loading, real resampling and cache reuse without Hugging Face."""

import builtins
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.resources import ResourceInstaller, default_specs, digest


class MitRirResourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.archive = self.root / "mit.zip"
        with zipfile.ZipFile(self.archive, "w") as output:
            for name, channels in (("Audio/b.wav", 2), ("Audio/a.wav", 1)):
                stream = io.BytesIO()
                data = np.sin(np.arange(3200) * 0.1) * 0.1
                if channels == 2:
                    data = np.column_stack((data, data * 0.5))
                sf.write(stream, data, 32000, format="WAV", subtype="PCM_24")
                output.writestr(name, stream.getvalue())
            output.writestr("__MACOSX/Audio/._a.wav", b"metadata")
        self.spec = next(spec for spec in default_specs() if spec["kind"] == "mit_rir")
        self.spec.update(source=self.archive.as_uri(), revision="test", sha256=digest(self.archive))
        self.installer = ResourceInstaller(self.root / "resources")
        self.enterContext(patch("importlib.metadata.version", return_value="test"))
        original_import = builtins.__import__

        def import_without_hf(name, *args, **kwargs):
            if name.split(".")[0] in {"datasets", "huggingface_hub"}:
                raise AssertionError("MIT RIR preparation must not import Hugging Face")
            return original_import(name, *args, **kwargs)

        self.enterContext(patch("builtins.__import__", side_effect=import_without_hf))

    def test_default_rir_source_is_the_verified_mit_archive(self):
        spec = next(item for item in default_specs() if item["kind"] == "mit_rir")
        self.assertEqual(spec["source"], "https://mcdermottlab.mit.edu/Reverb/IRMAudio/Audio.zip")
        self.assertEqual(spec["sha256"], "648e988c2b12b1df1d92abe78aff441d7cad65bee23dc91f6026d4506a389b70")

    def test_zip_is_normalized_deterministically_and_reused_without_downloads(self):
        manifest = self.installer._prepare([self.spec])
        resource = manifest["resources"][0]
        self.assertEqual(resource["sha256"], self.spec["sha256"])
        self.assertEqual(resource["checksum_scope"], "download")
        self.assertEqual(len(resource["artifacts"]), 2)
        for artifact in resource["artifacts"]:
            path = self.installer.root / artifact["file"]
            info = sf.info(path)
            self.assertEqual((info.samplerate, info.channels, info.subtype, info.frames), (16000, 1, "PCM_16", 1600))
            self.assertEqual(digest(path), artifact["sha256"])
        first, _ = sf.read(self.installer.root / resource["artifacts"][0]["file"])
        second, _ = sf.read(self.installer.root / resource["artifacts"][1]["file"])
        self.assertGreater(np.linalg.norm(first), np.linalg.norm(second))
        with patch.object(self.installer, "_download", side_effect=AssertionError("prepared RIR must be reused")):
            self.assertEqual(self.installer._prepare([self.spec]), manifest)

    def test_wrong_archive_hash_is_rejected(self):
        self.spec["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            self.installer._prepare([self.spec])

    def test_archive_without_wav_is_rejected(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("README.txt", "no audio")
        self.spec["sha256"] = digest(self.archive)
        with self.assertRaisesRegex(ValueError, "empty resource"):
            self.installer._prepare([self.spec])


if __name__ == "__main__":
    unittest.main()
