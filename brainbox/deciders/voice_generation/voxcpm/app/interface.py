from foundation_kaia.marshalling import FileLike, service
from foundation_kaia.brainbox_utils import brainbox_endpoint


@service
class IVoxCPM:
    @brainbox_endpoint
    def train(self, speaker: str, file: FileLike, transcript: str | None = None) -> None:
        """Registers a reference recording (wav) as a speaker for `voiceover`. With the exact transcript of the
        recording, `voiceover` also continues from it, which keeps the voice closest to the reference."""
        ...

    @brainbox_endpoint(content_type='audio/wav')
    def voiceover(
        self,
        text: str,
        speaker: str,
        style: str | None = None,
        cfg_value: float = 2.0,
        inference_timesteps: int = 10,
        max_len: int | None = None,
        seed: int | None = None,
    ) -> FileLike:
        """Synthesizes the text in the voice of a speaker registered with `train`. The style is an optional
        instruction such as 'slightly faster, cheerful tone'; it is not available for speakers with a transcript.
        max_len and seed are as in `voiceover_with_description`."""
        ...

    @brainbox_endpoint(content_type='audio/wav')
    def voiceover_with_description(
        self,
        text: str,
        description: str | None = None,
        cfg_value: float = 2.0,
        inference_timesteps: int = 10,
        max_len: int | None = None,
        seed: int | None = None,
    ) -> FileLike:
        """Synthesizes the text in a voice designed from a natural-language description (gender, age, tone, pace).
        Without a description the model picks a voice itself. Write the description in the language of the text,
        otherwise the speech can take the pronunciation of the description's language.
        max_len limits each attempt, in model steps of 0.16 s. By default it is 2 x (1.5 s + 0.15 s per character
        of the text); voxcpm lowers it to 6 steps per token of the description and the text + 10 when that is smaller,
        and generates again, up to 3 attempts, when the audio reaches 6 steps per token. seed makes the result
        repeatable."""
        ...
