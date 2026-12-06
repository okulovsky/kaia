from dataclasses import dataclass


@dataclass
class VoxCPMSettings:
    # torch.compile on a GPU: faster generation after a longer start
    optimize: bool = False
