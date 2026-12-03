from brainbox.deciders import VoxCPM
from brainbox.utils.compatibility import *

if __name__ == '__main__':
    controller = VoxCPM.Controller()
    #resolve_dependencies(controller, exclude_pytorch=True)

    controller.install()
    controller.self_test()
