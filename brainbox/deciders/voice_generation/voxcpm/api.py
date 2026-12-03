from foundation_kaia.brainbox_utils import IInstallingSupport
from ....framework import DockerMarshallingApi, EntryPoint, TaskBuilder
from .settings import VoxCPMSettings
from .controller import VoxCPMController
from .app.interface import IVoxCPM


class VoxCPMApi(
    DockerMarshallingApi[VoxCPMSettings, VoxCPMController],
    IVoxCPM,
    IInstallingSupport,
):
    def __init__(self, base_url: str):
        super().__init__(base_url)


class VoxCPMTaskBuilder(
    TaskBuilder,
    IVoxCPM,
    IInstallingSupport,
):
    pass


class VoxCPMEntryPoint(EntryPoint[VoxCPMTaskBuilder]):
    def __init__(self):
        super().__init__()
        self.Api = VoxCPMApi
        self.Settings = VoxCPMSettings
        self.Controller = VoxCPMController


VoxCPM = VoxCPMEntryPoint()
