import html
from pathlib import Path

from chara import CaseCollection
from chara.common.tools import Drawer, Wav

from .wake_word_voiceover_case import WakeWordVoiceoverCase


def _player(path: Path | None) -> str:
    if path is None or not Path(path).is_file():
        return ""
    return Wav.one(path).to_html()


def _heard(case: WakeWordVoiceoverCase) -> str:
    return " ".join(r["word"] for r in (case.recognition or []))


def _cell(text) -> str:
    return html.escape(str(text)) if text is not None else ""


def full_report(cases: CaseCollection[WakeWordVoiceoverCase]) -> str:
    """Voice description, text to voiceover, recognition, and 1-2 files (full and extracted)."""
    kept = [c for c in cases.cases if c.cropped_file is not None]
    duration = sum(c.duration for c in kept if c.duration is not None)
    parts = [
        "<title>Wake word generation</title>",
        f"<h1>{len(kept)}/{len(cases.cases)} kept, {duration:.1f}s</h1>",
    ]
    for text in dict.fromkeys(c.wake_word.text for c in cases.cases):
        group = [c for c in cases.cases if c.wake_word.text == text]
        group_kept = [c for c in group if c.cropped_file is not None]
        parts.append(
            f"<h2>{html.escape(text)} &mdash; {len(group_kept)}/{len(group)} kept</h2>"
        )
        parts.append('<table border="1" cellspacing="0" cellpadding="4">')
        parts.append(
            "<tr><th>#<th>Voice<th>Heard<th>Wake word<th>Rendered<th>Extracted<th>Verdict"
        )
        for case in group:
            verdict = (
                f"{case.duration:.2f}s"
                if case.cropped_file is not None
                else _cell(case.error)
            )
            parts.append(
                f"<tr><td>{case.voice_seed}"
                f"<td>{_cell(case.voice_description)}"
                f"<td>{_cell(_heard(case))}"
                f"<td><b>{_cell(case.transcribed_wake_word)}</b>"
                f"<td>{_player(case.generated_file)}"
                f"<td>{_player(case.cropped_file)}"
                f"<td>{verdict}"
            )
        parts.append("</table>")
    return "\n".join(parts)


def short_report(cases: CaseCollection[WakeWordVoiceoverCase]) -> str:
    """The extracted wake words alone, by text to voiceover and then by voice."""
    wavs = Wav.List()
    for case in cases.cases:
        if case.cropped_file is None:
            continue
        wav = Wav.one(case.cropped_file)
        wav.assign_metadata(text=case.wake_word.text, voice=case.voice_description)
        wavs.wavs.append(wav)
    return "\n".join(
        [
            "<title>Wake word samples</title>",
            Drawer(wavs).group("text").group("voice").tiles(5).to_html(),
        ]
    )
