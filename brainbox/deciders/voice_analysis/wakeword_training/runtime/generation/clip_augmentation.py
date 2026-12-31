"""Kaia's augmentation recipe, adapted from openWakeWord's augment_clips."""

# Original recipe copyright 2022 David Scripka, licensed under Apache-2.0.
# https://www.apache.org/licenses/LICENSE-2.0
import random


MIN_BACKGROUND_SNR_DB = 0
MAX_BACKGROUND_SNR_DB = 15


def augment_clips(clip_paths, total_length, batch_size, background_clip_paths, RIR_paths):
    import audiomentations
    import numpy as np
    import torch
    import torch_audiomentations
    import torchaudio
    from openwakeword.data import create_fixed_size_clip
    from speechbrain.processing.signal_processing import reverberate

    sample_rate = 16000
    per_clip = audiomentations.Compose([
        audiomentations.SevenBandParametricEQ(min_gain_db=-6, max_gain_db=6, p=0.25),
        audiomentations.TanhDistortion(min_distortion=0.0001, max_distortion=0.10, p=0.25),
    ])
    transforms = [
        torch_audiomentations.PitchShift(
            min_transpose_semitones=-3, max_transpose_semitones=3, p=0.25,
            sample_rate=sample_rate, mode="per_batch",
        ),
        torch_audiomentations.BandStopFilter(p=0.25, mode="per_batch"),
        torch_audiomentations.AddColoredNoise(
            min_snr_in_db=10, max_snr_in_db=30, min_f_decay=-1, max_f_decay=2,
            p=0.25, mode="per_batch",
        ),
    ]
    if background_clip_paths:
        transforms.append(torch_audiomentations.AddBackgroundNoise(
            background_paths=background_clip_paths,
            min_snr_in_db=MIN_BACKGROUND_SNR_DB,
            max_snr_in_db=MAX_BACKGROUND_SNR_DB,
            p=0.75, mode="per_batch",
        ))
    transforms.append(torch_audiomentations.Gain(max_gain_in_db=0, p=1.0))
    per_batch = torch_audiomentations.Compose(transforms)
    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")

    for start in range(0, len(clip_paths), batch_size):
        clips = []
        for path in clip_paths[start : start + batch_size]:
            waveform, rate = torchaudio.load(path)
            if rate != sample_rate:
                raise ValueError(f"Expected a {sample_rate} Hz clip: {path}")
            clip = create_fixed_size_clip(waveform[0, :total_length], total_length, sample_rate)
            clips.append(torch.from_numpy(per_clip(samples=clip, sample_rate=sample_rate)))
        batch = torch.vstack(clips).unsqueeze(1).to(device)
        batch = per_batch(samples=batch, sample_rate=sample_rate).squeeze(1).cpu()
        if np.random.random() <= 0.5 and RIR_paths:
            impulse, _ = torchaudio.load(random.choice(RIR_paths))
            batch = reverberate(batch, impulse, rescale_amp="avg")
        yield (batch.numpy() * 32767).astype(np.int16)
