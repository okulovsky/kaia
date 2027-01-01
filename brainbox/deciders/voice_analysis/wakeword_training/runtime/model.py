"""Classifier from pinned notebook cell 28."""

import torch
from torch import nn


class WakewordModel(nn.Module):
    def __init__(self, layer_dim=128, dropout=0.0):
        super().__init__()
        self.flatten = nn.Flatten()
        self.layer1 = nn.Linear(16 * 96, layer_dim)
        self.layernorm1 = nn.LayerNorm(layer_dim)
        self.relu1 = nn.ReLU()
        self.dropout = nn.Dropout(dropout)
        self.layer2 = nn.Linear(layer_dim, 1)

    def forward(self, x):
        hidden = self.relu1(self.layernorm1(self.layer1(self.flatten(x))))
        return self.layer2(self.dropout(hidden))


class ProbabilityModel(nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, x):
        return torch.sigmoid(self.model(x))
