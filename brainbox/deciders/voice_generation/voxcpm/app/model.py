import os
from pathlib import Path
from foundation_kaia.brainbox_utils import Installer

MODEL_ID = 'openbmb/VoxCPM2'
MODEL_REVISION = '7936080b41163874f38610f46f438e2c0757f9fd'


class VoxCPMInstaller(Installer[str]):
    @property
    def model_folder(self) -> Path:
        return self.resources_folder / 'models' / 'VoxCPM2'

    def _execute_installation(self):
        from huggingface_hub import snapshot_download
        snapshot_download(MODEL_ID, revision=MODEL_REVISION, local_dir=str(self.model_folder))

    def _execute_unique_model_loading(self):
        if not (self.model_folder / 'config.json').is_file():
            raise ValueError(f"VoxCPM2 is not installed in {self.model_folder}, run the installation first")
        import torch
        from voxcpm import VoxCPM
        cuda = torch.cuda.is_available()
        # torch.compile (optimize) is used only on a GPU and only when VoxCPMSettings.optimize sets VOXCPM_OPTIMIZE=1
        optimize = cuda and os.environ.get('VOXCPM_OPTIMIZE') == '1'
        return VoxCPM.from_pretrained(
            str(self.model_folder),
            load_denoiser=False,
            optimize=optimize,
            device='cuda' if cuda else 'cpu',
        )
