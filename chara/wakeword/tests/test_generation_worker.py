"""Test the generation service boundary without loading its ML dependencies."""

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from brainbox.deciders.voice_analysis.wakeword_training.runtime.archives import write_archive
from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.worker import GenerationWorker
from brainbox.deciders.voice_analysis.wakeword_training.runtime.manifests import PARTS
from chara.wakeword.settings import GenerationSettings


class GenerationWorkerTests(unittest.TestCase):
    def test_normalization_returns_16khz_mono_and_keeps_bad_audio_in_review(self):
        import wave
        from chara.wakeword.generation.legacy_remote import normalize

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            good = root / "good.wav"
            bad = root / "bad.wav"
            with wave.open(str(good), "wb") as stream:
                stream.setnchannels(2)
                stream.setsampwidth(2)
                stream.setframerate(8000)
                stream.writeframes(b"\x00" * 8000 * 2 * 2)
            bad.write_bytes(b"invalid-audio")
            archive = write_archive(root / "audio.zip", {"good.wav": good, "bad.wav": bad})
            worker = GenerationWorker(root / "resources")
            response = root / "normalized.zip"
            response.write_bytes(b"".join(worker.normalize(
                [{"sample_id": "good"}, {"sample_id": "bad"}], archive,
            )))
            cases = [SimpleNamespace(
                sample_id=name, crop_audio=path, normalized_audio=None,
                error=None, error_stage=None, reason_code=None,
            ) for name, path in (("good", good), ("bad", bad))]
            output = root / "client"
            output.mkdir()
            with patch("chara.wakeword.generation.legacy_remote._exchange", return_value=response):
                normalize(cases, output)
            with wave.open(str(cases[0].normalized_audio), "rb") as stream:
                self.assertEqual(stream.getframerate(), 16000)
                self.assertEqual(stream.getnchannels(), 1)
                self.assertEqual(stream.getnframes(), 16000)
            self.assertEqual(cases[1].error_stage, "normalize")
            self.assertEqual(cases[1].reason_code, "invalid_audio")
            self.assertIsNone(cases[1].normalized_audio)
            self.assertEqual(list((worker.root / "work").iterdir()), [])

    def test_prepared_resources_are_verified_and_reused_without_downloading(self):
        from brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.resources import default_specs

        with tempfile.TemporaryDirectory() as temporary:
            worker = GenerationWorker(temporary)
            worker.root.mkdir()
            (worker.root / "manifest.json").write_text("{}", encoding="utf-8")
            (worker.root / "requested.json").write_text(json.dumps(default_specs()), encoding="utf-8")
            with (
                patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.dependencies.issues", return_value=[]),
                patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.resources.ResourceInstaller.load", return_value={}) as load,
                patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.resources.ResourceInstaller.prepare") as prepare,
            ):
                worker.resources(GenerationSettings().build("model", ["computer"]).canonical(), prepare=True)
            load.assert_called_once_with(default_specs())
            prepare.assert_not_called()

    def test_features_stream_cleans_temporary_audio_and_checks_complete_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = GenerationSettings(
                positive_train=1, positive_test=1, negative_train=1, negative_test=1,
            ).build("model", ["computer"])
            samples = []
            audio = {}
            for index, group in enumerate(settings.counts):
                label, split = group.rsplit("_", 1)
                name = str(index) + ".wav"
                audio[name] = root / name
                audio[name].write_bytes(b"test-audio")
                samples.append({"sample_id": str(index), "class_label": label, "split": split, "file": name})
            archive = write_archive(root / "audio.zip", audio)
            worker = GenerationWorker(root / "resources")

            def compute(source, output, manifest, parameters, paths):
                self.assertEqual(len(list(source.glob("*.wav"))), 4)
                self.assertEqual(manifest["samples"], samples)
                output.mkdir()
                files = {}
                for name in PARTS:
                    path = output / (name + ".npy")
                    path.write_bytes(b"test-features")
                    files[path.name] = path
                return files

            with (
                patch.object(worker, "_settings_and_resources", return_value=(settings, {})),
                patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.resources.ResourceInstaller.paths", return_value={}),
                patch("brainbox.deciders.voice_analysis.wakeword_training.runtime.generation.features.compute", side_effect=compute),
            ):
                result = b"".join(worker.features(settings.canonical(), {}, samples, archive))
            with zipfile.ZipFile(io.BytesIO(result)) as received:
                self.assertEqual(set(received.namelist()), {name + ".npy" for name in PARTS})
            self.assertEqual(list((worker.root / "work").iterdir()), [])

    def test_resource_identity_change_is_rejected_before_computing(self):
        settings = GenerationSettings().build("model", ["computer"])
        worker = GenerationWorker("unused")
        with patch.object(worker, "resources", return_value={"generation_source_id": "new"}):
            with self.assertRaisesRegex(ValueError, "resources changed"):
                worker._settings_and_resources(settings.canonical(), {"generation_source_id": "old"})


if __name__ == "__main__":
    unittest.main()
