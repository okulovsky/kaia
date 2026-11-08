import difflib
import json
import re
from dataclasses import replace
from typing import Iterable
from foundation_kaia.brainbox_utils import Installer
from ....framework import (
    File, RunConfiguration, SelfTestCase, BrainboxImageBuilder, IImageBuilder, DockerMarshallingController,
)
from .settings import NemotronSettings, NemotronModels
from pathlib import Path
from .app.model import NemotronInstaller

NEMO_SPEECH_COMMIT = '1a7e945f3e5553bc51995a1a7ec361ccee3c7280'
INSTALL_PREFIX = '/opt/nemo-speech'

BUILD_NEMO_SPEECH = (
    'USER root',
    # The patches are applied in the order of their numbers:
    # 01: the RNNT decoder computes the entropy-based confidence of the tokens, words and utterances, otherwise always 1;
    # 02: the RNNT decoder reranks the tokens with an optional token-level n-gram LM
    'COPY patches/ /tmp/nemo-patches/',
    f'RUN git clone https://github.com/NVIDIA/NeMo-Speech.cpp /tmp/nemo-src && '
    f'cd /tmp/nemo-src && git checkout {NEMO_SPEECH_COMMIT} && '
    f'git apply /tmp/nemo-patches/*.patch && '
    f'git submodule update --init --depth 1 llama.cpp third_party/kenlm && '
    # The native flags detected on arm64 lack fp16, which ggml needs: set the architecture explicitly
    f'ARM_FLAGS=$([ "$(uname -m)" = aarch64 ] && echo "-DGGML_NATIVE=OFF -DGGML_CPU_ARM_ARCH=armv8.2-a+fp16+dotprod" || true) && '
    f'scripts/configure.sh cpu-asr $ARM_FLAGS && '
    f'cmake --build --preset cpu-asr && '
    f'cmake --install build/cpu-asr --prefix {INSTALL_PREFIX} && '
    f'find {INSTALL_PREFIX} -name "*.so*" -exec dirname {{}} \\; | sort -u > /etc/ld.so.conf.d/nemo-speech.conf && '
    f'ldconfig && '
    # lmplz of the KenLM that NeMo-Speech.cpp pins, for build_lm
    f'cmake -S third_party/kenlm -B /tmp/kenlm-build -DCMAKE_BUILD_TYPE=Release && '
    f'cmake --build /tmp/kenlm-build --target lmplz -j$(nproc) && '
    f'cp /tmp/kenlm-build/bin/lmplz /usr/local/bin/ && '
    f'rm -rf /tmp/nemo-src /tmp/nemo-patches /tmp/kenlm-build',
    'USER app',
)

SAMPLES = (
    ('timer_en.wav', 'en-US', 'en', 'set the timer for five minutes'),
    ('timer_de.wav', 'de-DE', 'de', 'stelle den timer auf fünf minuten'),
)

CHUNK_SIZE = 7056


def _normalize(text: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s]', '', text.lower())).strip()


def _assert_text(tc, expected: str, actual: str):
    ratio = difflib.SequenceMatcher(None, expected, _normalize(actual)).ratio()
    tc.assertGreaterEqual(ratio, 0.85, f"expected '{expected}', got '{actual}'")


def _parse_events(content: bytes) -> list[dict]:
    decoder = json.JSONDecoder()
    text = content.decode('utf-8')
    events = []
    pos = 0
    while pos < len(text):
        event, pos = decoder.raw_decode(text, pos)
        events.append(event)
        while pos < len(text) and text[pos].isspace():
            pos += 1
    return events


class NemotronController(DockerMarshallingController[NemotronSettings]):
    def get_image_builder(self) -> IImageBuilder | None:
        return BrainboxImageBuilder(
            Path(__file__).parent,
            '3.11.11',
            ('git', 'build-essential', 'ninja-build', 'pkg-config', 'libsentencepiece-dev',
             'libboost-program-options-dev', 'libboost-system-dev', 'libboost-thread-dev', 'libboost-test-dev'),
            allow_arm64=True,
            custom_apt_installation=('RUN pip install --no-cache-dir "cmake>=3.26"',),
            finishing_installation_steps=BUILD_NEMO_SPEECH,
            dependencies=(
                BrainboxImageBuilder.RequirementsLockTxt(),
                BrainboxImageBuilder.KaiaFoundationDependencies()
            )
        )

    def get_service_run_configuration(self, port: int, parameter: str | None) -> RunConfiguration:
        if parameter is not None:
            raise ValueError(f"`parameter` must be None for {self.get_name()}")
        return RunConfiguration(
            publish_ports={port: 8080},
        )

    def get_installer(self) -> Installer | None:
        return NemotronInstaller(self.resource_folder())

    def get_default_settings(self):
        return NemotronSettings()

    def get_loading_time_in_seconds(self) -> int:
        return 30

    def create_api(self, base_url: str):
        from .api import NemotronApi
        return NemotronApi(base_url)

    def self_test_cases(self) -> Iterable[SelfTestCase]:
        from .api import Nemotron
        folder = Path(__file__).parent / 'files'

        for filename, locale, language, expected in SAMPLES:
            data = (folder / filename).read_bytes()
            file = File.read(folder / filename)

            def check_offline(result, api, tc, expected=expected):
                _assert_text(tc, expected, result['text'])
                tc.assertGreater(len(result['words']), 0)
                # With patches/01-rnnt_confidence.patch the confidence is computed instead of being always 1
                tc.assertTrue(0 < result['confidence'] < 1, str(result['confidence']))
                tc.assertTrue(any(w['confidence'] < 0.999 for w in result['words']), str(result['words']))
            yield SelfTestCase(Nemotron.new_task().transcribe(file, locale), check_offline)

            def check_auto(result, api, tc, expected=expected, language=language):
                _assert_text(tc, expected, result['text'])
                if result['languages']:
                    tc.assertTrue(result['language'].lower().startswith(language), str(result))
            yield SelfTestCase(Nemotron.new_task().transcribe(file, 'auto'), check_auto)

            chunks = [data[i:i + CHUNK_SIZE] for i in range(0, len(data), CHUNK_SIZE)]

            def check_stream(result, api, tc, expected=expected):
                events = _parse_events(api.cache.read_file(result).content)
                tc.assertGreater(len(events), 1)
                tc.assertTrue(events[-1]['is_final'])
                tc.assertFalse(any(e['is_final'] for e in events[:-1]))
                _assert_text(tc, expected, events[-1]['text'])
                tc.assertTrue(0 < events[-1]['confidence'] < 1, str(events[-1]))
            yield SelfTestCase(Nemotron.new_task().transcribe_stream(chunks, locale), check_stream)

            def check_languages(result, api, tc, expected=expected, locale=locale):
                events = _parse_events(api.cache.read_file(result).content)
                tc.assertEqual({'auto', 'en-US', 'de-DE'}, {e['stream'] for e in events})
                finals = [e for e in events if e['is_final'] and e['stream'] == locale]
                _assert_text(tc, expected, finals[-1]['text'])
            yield SelfTestCase(Nemotron.new_task().transcribe_stream_languages(chunks, ['auto', 'en-US', 'de-DE']), check_languages)

        # An LM of the sample texts, installed as a model of its own with the GGUF of the default model. Its spec copies
        # the installed one: with another size or sha256 the installer would replace the GGUF they share
        filename, locale, _, expected = SAMPLES[0]
        lm_texts = ['Set the timer for five minutes.', 'Stelle den Timer auf fünf Minuten.']

        def check_lm(result, api, tc):
            arpa = api.cache.read_file(result).content
            tc.assertTrue(arpa.lstrip().startswith(b'\\data\\'), arpa[:100])
            api.resources(Nemotron).upload('models/self-test.arpa', arpa)
            installed = self.get_installer().get_model_spec(NemotronModels.multilingual.value)
            spec = replace(installed, lm_filename='self-test.arpa')
            api.execute(Nemotron.new_task().download_model('self-test-lm', spec))
            result = api.execute(Nemotron.new_task().transcribe(File.read(folder / filename), locale, model='self-test-lm'))
            _assert_text(tc, expected, result['text'])
        yield SelfTestCase(Nemotron.new_task().build_lm(lm_texts, [s[1] for s in SAMPLES]), check_lm)
