import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
texts: Any
try:
    from chara.wakeword.generation.local import texts
except ImportError:
    texts = None


class LocalEmbeddingTests(unittest.TestCase):
    def test_windows_safe_memmap_trimming(self):
        from chara.wakeword.generation.local.embedding import trim_mmap

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "features.npy"
            values = np.zeros((4, 16, 96), dtype="float32")
            values[:2] = 1
            np.save(path, values)
            trim_mmap(path)
            self.assertEqual(np.load(path).shape, (2, 16, 96))
            np.save(path, np.zeros((1, 16, 96), dtype="float32"))
            with self.assertRaises(ValueError):
                trim_mmap(path)


@unittest.skipIf(texts is None, "requires host processing dependencies")
class LocalTextTests(unittest.TestCase):
    def test_checkpoint_tokenizer_namespace_is_compatible(self):
        import io

        try:
            from dp.preprocessing.text import SequenceTokenizer
        except ImportError:
            self.skipTest("requires the legacy checkpoint installer dependency")

        from chara.wakeword.generation.local.phonemizer import (
            TokenizerUnpickler,
        )

        loader = TokenizerUnpickler(io.BytesIO())
        self.assertIs(
            loader.find_class(
                "deep_phonemizer.preprocessing.text", "SequenceTokenizer"
            ),
            SequenceTokenizer,
        )

    def test_threshold_and_manual_homophone_priority(self):
        try:
            from phonemenal import fallback
        except ImportError:
            self.skipTest("requires decider phonemenal dependency")

        phones = {
            "ray": [["R", "EY1"]],
            "rey": [["R", "EY1"]],
            "gray": [["G", "R", "EY1"]],
            "grey": [["G", "R", "EY1"]],
        }
        with (
            patch(
                "phonemenal.core.get_dict",
                return_value={"gray": [], "ray": [], "far": []},
            ),
            patch(
                "phonemenal.core.get_phonemes",
                side_effect=lambda word: phones.get(word, []),
            ),
            patch(
                "phonemenal.homophones.find_similar",
                return_value=[
                    {"word": "ray", "score": 1.0},
                    {"word": "gray", "score": 0.6},
                ],
            ),
            patch.object(
                fallback,
                "similarity",
                side_effect=lambda _, b: (
                    0.6 if b == fallback.phonetic_key("gray") else 0.59
                ),
            ),
        ):
            self.assertEqual(
                texts.negative_candidates(
                    ["ayanami rey"], ["ayanami grey", "ayanami ray"]
                ),
                ["ayanami grey", "gray gray", "gray ray"],
            )
            self.assertEqual(texts.negative_candidates(["kaia"]), ["gray"])


if __name__ == "__main__":
    unittest.main()
