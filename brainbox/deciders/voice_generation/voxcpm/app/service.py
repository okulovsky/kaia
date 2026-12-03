import ctypes
import io
import math
import random
import re
import shutil
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

from interface import IVoxCPM
from foundation_kaia.marshalling import FileLike, FileLikeHandler

SPEAKER_NAME = re.compile(r'[A-Za-z0-9_\-]+')
# All torch work, the model loading included, runs on this one thread: the server runs endpoints on worker threads,
# and on a CPU generation is slower on a thread other than the one that loaded the model.
TORCH_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix='voxcpm-torch')
STEPS_PER_SECOND = 6.25  # VoxCPM2 makes 0.16 s of audio per generation step
try:
    _malloc_trim = ctypes.CDLL('libc.so.6').malloc_trim
except (OSError, AttributeError):  # not glibc
    _malloc_trim = None
    print('VoxCPM: no malloc_trim in this libc, memory freed after a generation stays with the process', flush=True)


def release_memory():
    """Returns to the system the heap that glibc keeps after the temporary tensors of loading and generation are freed.
    Without it, the resident memory of the process grows with each generation on a CPU."""
    if _malloc_trim is not None:
        _malloc_trim(0)


def default_max_len(text: str) -> int:
    """About twice the expected length of the text (1.5 s + 0.15 s per character), in steps of 0.16 s. voxcpm caps
    each attempt at 6 steps per token of the text + 10, a description counting as text, and generates again after
    a run-on, up to 3 attempts: with a long description its cap alone lets a run-on take minutes on a CPU."""
    return math.ceil(2 * (1.5 + 0.15 * len(text)) * STEPS_PER_SECOND)


def instruction(value: str | None) -> str | None:
    """A description or style goes into '(...)' before the text, so its own parentheses would end it early"""
    if value is None:
        return None
    value = re.sub(r'\s+', ' ', value.replace('(', ' ').replace(')', ' ')).strip()
    return re.sub(r'\s+([,.;:!?])', r'\1', value) or None


class VoxCPMService(IVoxCPM):
    def __init__(self, storage, voices_folder: Path = Path('/resources/voices')):
        self.storage = storage
        self.voices_folder = voices_folder

    def _model(self):
        return self.storage.get_model_data(None).model

    def _speaker_folder(self, speaker: str) -> Path:
        if not SPEAKER_NAME.fullmatch(speaker):
            raise ValueError(f"Speaker name may contain only letters, digits, '_' and '-', got {speaker!r}")
        return self.voices_folder / speaker

    def _generate(self, *args, **kwargs) -> bytes:
        return TORCH_THREAD.submit(self._generate_on_torch_thread, *args, **kwargs).result()

    def _generate_on_torch_thread(self, text: str, prefix: str | None, cfg_value: float, inference_timesteps: int,
                                  max_len: int | None, seed: int | None, **reference) -> bytes:
        model = self._model()
        if seed is not None:
            torch.manual_seed(seed % 2 ** 63)
            random.seed(seed)
            np.random.seed(seed % 2 ** 32)
        arguments = dict(
            text=f'({prefix}){text}' if prefix else text,
            cfg_value=cfg_value,
            inference_timesteps=inference_timesteps,
            max_len=max_len if max_len is not None else default_max_len(text),
            **reference,
        )
        try:
            wav = np.clip(np.asarray(model.generate(**arguments), dtype=np.float32), -1.0, 1.0)
        except BaseException as error:
            traceback.clear_frames(error.__traceback__)  # its frames hold the tensors of the failed generation
            raise
        finally:
            release_memory()
        buffer = io.BytesIO()
        sf.write(buffer, wav, model.tts_model.sample_rate, format='WAV', subtype='PCM_16')
        return buffer.getvalue()

    def train(self, speaker: str, file: FileLike, transcript: str | None = None) -> None:
        folder = self._speaker_folder(speaker)
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        FileLikeHandler.write(file, folder / 'reference.wav')
        if transcript is not None and transcript.strip():
            (folder / 'transcript.txt').write_text(transcript.strip(), encoding='utf-8')

    def voiceover_with_description(self, text: str, description: str | None = None, cfg_value: float = 2.0,
                                   inference_timesteps: int = 10, max_len: int | None = None,
                                   seed: int | None = None) -> FileLike:
        return self._generate(text, instruction(description), cfg_value, inference_timesteps, max_len, seed)

    def voiceover(self, text: str, speaker: str, style: str | None = None, cfg_value: float = 2.0,
                  inference_timesteps: int = 10, max_len: int | None = None, seed: int | None = None) -> FileLike:
        folder = self._speaker_folder(speaker)
        reference = folder / 'reference.wav'
        if not reference.is_file():
            raise ValueError(f"Speaker {speaker} was not trained")
        style = instruction(style)
        arguments = dict(reference_wav_path=str(reference))
        transcript = folder / 'transcript.txt'
        if transcript.is_file():
            if style:
                raise ValueError(f"Speaker {speaker} has a transcript, style is only available without one")
            # voxcpm concatenates prompt_text and text without a separator: the space keeps the last word of the
            # transcript and the first word of the text apart
            arguments.update(prompt_wav_path=str(reference), prompt_text=transcript.read_text(encoding='utf-8') + ' ')
        return self._generate(text, style, cfg_value, inference_timesteps, max_len, seed, **arguments)
