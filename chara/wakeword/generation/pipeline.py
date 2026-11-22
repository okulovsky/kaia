"""Client facade; generation logic and intermediate data live in BrainBox."""

from .remote import generate_dataset, run_session


class GenerationPipeline:
    def __init__(self, settings):
        self.settings = settings

    def __call__(self):
        return run_session(self.settings)


WakewordPipeline = GenerationPipeline
run = generate_dataset
