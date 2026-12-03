from typing import Iterable
from pathlib import Path
from foundation_kaia.brainbox_utils import Installer
from ....framework import (
    File, RunConfiguration, SelfTestCase, BrainboxImageBuilder, IImageBuilder, DockerMarshallingController,
)
from ...common import VOICEOVER_TEXT
from .settings import VoxCPMSettings
from .app.model import VoxCPMInstaller


class VoxCPMController(DockerMarshallingController[VoxCPMSettings]):
    def get_image_builder(self) -> IImageBuilder | None:
        return BrainboxImageBuilder(
            Path(__file__).parent,
            '3.11.11',
            apt_install=('ffmpeg',),
            dependencies=(
                BrainboxImageBuilder.PytorchDependencies('2.9.1', 'cu128', True),
                BrainboxImageBuilder.RequirementsLockTxt(),
                BrainboxImageBuilder.KaiaFoundationDependencies(),
            ),
            keep_dockerfile=True,
        )

    def get_installer(self) -> Installer | None:
        return VoxCPMInstaller(self.resource_folder())

    def get_service_run_configuration(self, port: int, parameter: str | None) -> RunConfiguration:
        if parameter is not None:
            raise ValueError(f"`parameter` must be None for {self.get_name()}")
        return RunConfiguration(
            publish_ports={port: 8080},
            set_env_variables={'VOXCPM_OPTIMIZE': '1'} if self.settings.optimize else None,
        )

    def get_notebook_configuration(self) -> RunConfiguration | None:
        return self.get_service_run_configuration(0, None).as_notebook_service()

    def get_default_settings(self):
        return VoxCPMSettings()

    def get_loading_time_in_seconds(self) -> int:
        return 300

    def create_api(self, base_url: str):
        from .api import VoxCPMApi
        return VoxCPMApi(base_url)

    def self_test_cases(self) -> Iterable[SelfTestCase]:
        from .api import VoxCPM
        yield SelfTestCase(
            VoxCPM.new_task().voiceover_with_description(
                VOICEOVER_TEXT,
                'A middle-aged man with an ordinary, calm voice.',
                seed=1,
            ),
            title='Voice from an English description',
            file_type=SelfTestCase.FileType.Sound,
        )
        yield SelfTestCase(
            VoxCPM.new_task().voiceover_with_description(
                'Mach bitte das Licht in der Küche an.',
                'Eine junge Frau mit einer klaren, gewöhnlichen Stimme spricht ruhig.',
                seed=2,
            ),
            title='German text with a German description',
            file_type=SelfTestCase.FileType.Sound,
        )
        yield SelfTestCase(
            VoxCPM.new_task().voiceover_with_description('Включи, пожалуйста, свет на кухне.', seed=3),
            title='No description: the model picks the voice',
            file_type=SelfTestCase.FileType.Sound,
        )
        reference = File.read(Path(__file__).parent / 'reference.wav')
        yield SelfTestCase(VoxCPM.new_task().train('test_speaker', reference), None)
        yield SelfTestCase(
            VoxCPM.new_task().voiceover(VOICEOVER_TEXT, 'test_speaker', 'slightly faster, cheerful tone', seed=4),
            title='Registered speaker with a style',
            file_type=SelfTestCase.FileType.Sound,
        )
        transcript = 'One little spark, and before you know it, the whole world is burning.'
        yield SelfTestCase(VoxCPM.new_task().train('test_speaker_text', reference, transcript), None)
        yield SelfTestCase(
            VoxCPM.new_task().voiceover(VOICEOVER_TEXT, 'test_speaker_text', seed=5),
            title='Registered speaker with the transcript of the reference: the closest voice',
            file_type=SelfTestCase.FileType.Sound,
        )
