from brainbox.deciders import NemotronTraining
from brainbox.utils.compatibility import *


if __name__ == '__main__':
    controller = NemotronTraining.Controller()
    #resolve_dependencies(controller)
    controller.install()
    controller.self_test()
