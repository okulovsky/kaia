"""Host training orchestration must not import local model runtimes."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


class ImportBoundaryTests(unittest.TestCase):
    def test_launchers_support_direct_execution_without_editable_install(self):
        root = Path(__file__).resolve().parents[3]
        code = """
import pathlib, runpy, sys
root = pathlib.Path.cwd().resolve()
sys.meta_path = [finder for finder in sys.meta_path if not getattr(finder, '__module__', '').startswith('__editable__')]
for filename in ('run_generation.py', 'run_training.py'):
    sys.path = [path for path in sys.path if path and pathlib.Path(path).resolve() != root]
    runpy.run_path(str(root / 'chara/wakeword' / filename), run_name='launcher_import_check')
    assert str(root) in sys.path
"""
        result = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_new_launchers_do_not_import_generation_or_training_model_libraries(self):
        root = Path(__file__).resolve().parents[3]
        code = """
import importlib.abc, sys
class BlockModels(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'torch', 'torchaudio', 'onnx', 'onnxruntime', 'openwakeword', 'dp', 'speechbrain', 'datasets', 'audiomentations', 'torch_audiomentations', 'pronouncing', 'nanowakeword', 'sklearn'}:
            raise RuntimeError('unexpected host ML import: ' + fullname)
sys.meta_path.insert(0, BlockModels())
import chara.wakeword.run_generation
import chara.wakeword.run_training
from chara.wakeword.generation.pipeline import GenerationPipeline
from chara.wakeword.training.client import TrainingPipeline
"""
        result = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_lightweight_contract_imports(self):
        root = Path(__file__).resolve().parents[3]
        code = """
import importlib.abc, sys
class BlockModels(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'torch', 'numpy', 'onnx', 'onnxruntime', 'matplotlib', 'openwakeword'}:
            raise RuntimeError('unexpected host ML import: ' + fullname)
sys.meta_path.insert(0, BlockModels())
sys.path.insert(0, "brainbox/deciders/voice_analysis/wakeword_training")
from runtime.settings import TrainingSettings
from runtime.manifests import validate_dataset
from runtime.archives import extract_archive
from runtime.generation.worker import GenerationWorker
from runtime.generation.session import GenerationSession
assert TrainingSettings().device == 'cpu'
"""
        env = {**os.environ, "PYTHONPATH": str(root)}
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_chara_does_not_load_model_runtimes(self):
        root = Path(__file__).resolve().parents[3]
        code = """
import importlib.abc, sys
class BlockModels(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'torch', 'onnx', 'onnxruntime', 'openwakeword'}:
            raise RuntimeError('unexpected model runtime: ' + fullname)
sys.meta_path.insert(0, BlockModels())
from chara import Chara
"""
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
