import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from chara import Chara
from chara.wakeword.audio_generation import (
    AudioGenerationSettings,
    generate_audio_dataset,
)
from chara.wakeword.audio_generation import pipeline as generation
from chara.wakeword.audio_generation import wake_word_voiceover_pipeline as audio
from chara.wakeword.audio_generation.phrase_pipeline import PhraseVoiceoverPipeline


def _render(cases):
    for case in cases.successes:
        case.generated_file = Chara.current.folder / f"{case.sample_id}.wav"
        with wave.open(str(case.generated_file), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes(bytes(32000))
    return cases


def _recognize(cases):
    for case in cases.successes:
        case.recognition = [
            {"word": "hi", "start": 0.0, "end": 0.1},
            {"word": case.wake_word.wake_word_text, "start": 0.2, "end": 0.6},
            {"word": "go", "start": 0.7, "end": 0.9},
        ]
    return cases


class AudioGenerationTest(unittest.TestCase):
    def test_batch_size_cannot_be_smaller_than_minimum(self):
        with self.assertRaisesRegex(ValueError, "batch_size must be at least 4"):
            generation._validate_settings(AudioGenerationSettings(batch_size=3), 1, 1)

    def test_batch_is_limited_by_remaining_target_and_retries_rejections(self):
        sizes = []

        def recognize_with_rejections(cases):
            _recognize(cases)
            if not sizes:
                for case in cases.cases[:2]:
                    case.recognition = []
            sizes.append(len(cases.cases))
            return cases

        settings = AudioGenerationSettings(batch_size=100, max_iterations=3)
        with (
            tempfile.TemporaryDirectory() as output,
            patch.object(audio, "voiceover", side_effect=_render),
            patch.object(audio, "recognition", side_effect=recognize_with_rejections),
        ):
            Chara.start(Path(output))
            result = Chara.call(
                PhraseVoiceoverPipeline("computer", "positive", 0, 5, settings)
            )()
        self.assertEqual(sizes, [5, 4])
        self.assertEqual(len(result), 7)

    def test_batch_maximum_and_unique_cases(self):
        settings = AudioGenerationSettings(batch_size=100)
        pipeline = PhraseVoiceoverPipeline("computer", "positive", 0, 120, settings)
        cases = pipeline.create_cases(0, 100)
        self.assertEqual(len(cases.cases), 100)
        self.assertEqual(len({case.sample_id for case in cases.cases}), 100)

    def test_empty_negative_list_stops_before_synthesis(self):
        with (
            tempfile.TemporaryDirectory() as output,
            patch.object(generation, "_find_candidates", return_value=[]),
            patch.object(generation, "check_readiness", return_value=None),
            patch.object(audio, "voiceover") as render,
            patch.object(generation.logger, "info") as log,
            self.assertRaisesRegex(ValueError, "at least one hard negative"),
        ):
            generate_audio_dataset("computer", ["computer"], 1, 1, run_dir=Path(output))
        render.assert_not_called()
        self.assertIn("custom_negative_phrases", log.call_args.args[0])

    def test_publishes_both_classes_and_reuses_completed_run(self):
        settings = AudioGenerationSettings(
            voices_per_batch=1, options_per_voice=1, max_iterations=2
        )
        with (
            tempfile.TemporaryDirectory() as output,
            patch.object(
                generation, "_find_candidates", return_value=["commuter"]
            ) as find,
            patch.object(audio, "voiceover", side_effect=_render) as render,
            patch.object(audio, "recognition", side_effect=_recognize),
            patch.object(generation, "check_readiness", return_value=None),
        ):
            arguments = {
                "model_name": "computer_v1",
                "positive_phrases": ["computer"],
                "positive_count": 1,
                "negative_count": 1,
                "settings": settings,
                "run_dir": Path(output),
            }
            path = generate_audio_dataset(**arguments)
            manifest = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["positive_phrases"], ["computer"])
            self.assertEqual([x["accepted"] for x in manifest["phrase_totals"]], [4, 4])
            self.assertEqual(
                [x["label"] for x in manifest["recordings"]],
                ["positive"] * 4 + ["negative"] * 4,
            )
            self.assertEqual(generate_audio_dataset(**arguments), path)
            self.assertEqual(render.call_count, 2)
            find.assert_called_once()
            with self.assertRaisesRegex(ValueError, "request changed"):
                generate_audio_dataset(**(arguments | {"positive_count": 2}))
