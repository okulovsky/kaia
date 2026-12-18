import hashlib
import io
import json
import zipfile
from pathlib import Path
from pprint import pprint
from unittest import TestCase
from foundation_kaia.marshalling import TypeTools
from ....framework import (
    BrainboxImageBuilder, IImageBuilder, RunConfiguration,
    DockerMarshallingController, BrainBoxApi, File,
)
from .settings import NemotronTrainingSettings
from .app.interface import NemotronCheckpoint
from ..nemotron.controller import NEMO_SPEECH_COMMIT, SAMPLES, _assert_text

SELF_TEST_TEXTS = {
    'timer_en.wav': 'Set the timer for five minutes.',
    'timer_de.wav': 'Stelle den Timer auf fünf Minuten.',
}


class NemotronTrainingController(DockerMarshallingController[NemotronTrainingSettings]):
    def get_image_builder(self) -> IImageBuilder | None:
        return BrainboxImageBuilder(
            Path(__file__).parent,
            '3.12.11',
            # The converter of NeMo-Speech.cpp, at the commit the Nemotron decider is built from, in its own environment:
            # it pins another transformers and numpy 1
            repository=BrainboxImageBuilder.Repository(
                'https://github.com/NVIDIA/NeMo-Speech.cpp',
                commit=NEMO_SPEECH_COMMIT,
                install=False,
                post_install_commands=(
                    'python3 -m venv /home/app/converter && '
                    '/home/app/converter/bin/pip install --no-cache-dir -r /home/app/repo/requirements.txt',
                ),
            ),
            dependencies=(
                BrainboxImageBuilder.PytorchDependencies('2.9.1', 'cu128', True),
                BrainboxImageBuilder.RequirementsLockTxt(),
                BrainboxImageBuilder.KaiaFoundationDependencies(),
            ),
        )

    def get_service_run_configuration(self, port: int, parameter: str | None) -> RunConfiguration:
        if parameter is not None:
            raise ValueError(f"`parameter` must be None for {self.get_name()}")
        return RunConfiguration(
            publish_ports={port: 8080},
            set_env_variables={'HF_HOME': '/resources/hf_cache'},
        )

    def get_loading_time_in_seconds(self) -> int:
        return 30

    def create_api(self, base_url: str):
        from .api import NemotronTrainingApi
        return NemotronTrainingApi(base_url)

    def custom_self_test(self, api: BrainBoxApi, tc: TestCase):
        from .api import NemotronTraining
        from ..nemotron import Nemotron
        from ..nemotron.app.model import NemotronModelSpec

        TRAINING_ID = 'nemotron_training_self_test'
        MODEL_NAME = 'nemotron-training-self-test'
        samples = Path(__file__).parent.parent / 'nemotron' / 'files'
        locales = {filename: locale for filename, locale, _, _ in SAMPLES}

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as file:
            lines = []
            for filename, text in SELF_TEST_TEXTS.items():
                file.write(samples / filename, f'wavs/{filename}')
                lines.append(json.dumps(dict(audio=f'wavs/{filename}', text=text, language=locales[filename]), ensure_ascii=False))
            file.writestr('train.jsonl', '\n'.join(lines))
            file.writestr('dev.jsonl', '\n'.join(lines))
        buffer.seek(0)

        task = NemotronTraining.new_task().train(
            TRAINING_ID,
            NemotronTraining.Parameters(
                train=['train.jsonl'], dev=['dev.jsonl'],
                steps=2, batch=2, warmup=1, eval_every=1, dev_limit=2, keep_intermediate=True,
            ),
            buffer,
        )
        id = None
        try:
            id = api.add(task)
            log_file = api.join(id)
        except Exception:
            if id is not None:
                pprint(api.jobs.get_job(id).log)
            raise

        checkpoints = None
        for line in api.cache.read_file(log_file).string_content.split('\n'):
            if len(line.strip()) > 0:
                js = json.loads(line)
                if js['result'] is not None:
                    checkpoints = TypeTools.deserialize(js['result'], list[NemotronCheckpoint])
        print(checkpoints)
        tc.assertIsNotNone(checkpoints)
        tc.assertEqual(['step-000001', 'step-000002'], [c.name for c in checkpoints if c.name != 'best'])

        api.execute(NemotronTraining.new_task().export(checkpoints[-1]))
        gguf = self.resource_folder('training', TRAINING_ID, 'export') / f'{checkpoints[-1].name}-1.0.q8_0.gguf'
        tc.assertTrue(gguf.is_file())

        sha = hashlib.sha256()
        with open(gguf, 'rb') as file:
            while chunk := file.read(1 << 24):
                sha.update(chunk)
        filename = f'{MODEL_NAME}.gguf'
        api.resources(Nemotron).upload(f'models/{filename}', gguf)
        spec = NemotronModelSpec(url='', filename=filename, size=gguf.stat().st_size, sha256=sha.hexdigest())
        api.execute(Nemotron.new_task().download_model(MODEL_NAME, spec))
        for filename, locale, _, expected in SAMPLES:
            result = api.execute(Nemotron.new_task().transcribe(File.read(samples / filename), locale, model=MODEL_NAME))
            _assert_text(tc, expected, result['text'])

        api.execute(NemotronTraining.new_task().delete(TRAINING_ID))
