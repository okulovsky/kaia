from brainbox.framework import DockerMarshallingApi, EntryPoint, TaskBuilder
from .controller import NemotronTrainingController
from .settings import NemotronTrainingSettings
from .app.interface import NemotronTrainingInterface, NemotronTrainingParameters, NemotronCheckpoint


class NemotronTrainingApi(
    DockerMarshallingApi[NemotronTrainingSettings, NemotronTrainingController],
    NemotronTrainingInterface
):
    def __init__(self, base_url: str):
        super().__init__(base_url)


class NemotronTrainingTaskBuilder(
    TaskBuilder,
    NemotronTrainingInterface
):
    pass


class NemotronTrainingEntryPoint(EntryPoint[NemotronTrainingTaskBuilder]):
    def __init__(self):
        super().__init__()
        self.Api = NemotronTrainingApi
        self.Controller = NemotronTrainingController
        self.Settings = NemotronTrainingSettings
        self.Parameters = NemotronTrainingParameters
        self.Checkpoint = NemotronCheckpoint

NemotronTraining = NemotronTrainingEntryPoint()
