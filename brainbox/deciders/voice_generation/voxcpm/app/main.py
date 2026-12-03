from foundation_kaia.brainbox_utils import run_brainbox_app, InstallingSupport, UniqueModelStorage
from model import VoxCPMInstaller
from service import VoxCPMService, TORCH_THREAD, release_memory


if __name__ == '__main__':
    installer = VoxCPMInstaller()
    # The storage loads an installed model right away, on the torch thread like every generation (see service.py)
    storage = TORCH_THREAD.submit(UniqueModelStorage, installer).result()
    release_memory()  # voxcpm builds the model in float32 and then converts it to bfloat16
    service = VoxCPMService(storage)
    run_brainbox_app([
        service,
        InstallingSupport(installer),
    ])
