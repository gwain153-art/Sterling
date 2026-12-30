"""sendspin 9.1.0 with one fault put right, so the soundbar starts in time and stays there.

Its timing check compares the sound reaching the speaker with how far it has read, but it has already read the block it is
about to play. So it always thinks it's one block (2048 samples, 43 ms) ahead, and over the first 25 seconds of every song
it slows down until it's 43 ms late. Measured against the HomePod with a microphone on 30 Dec 2026: 19 ms late after a few
seconds, 45 ms after fifteen. Look at this again before moving to another version of sendspin."""
import sys

from sendspin.audio import AudioPlayer
from sendspin.cli import main

_plan = AudioPlayer._update_correction_schedule


def _plan_from_the_block_playing(self, error_us: int) -> None:
    _plan(self, error_us + round(self._BLOCKSIZE * 1_000_000 / self._format.sample_rate) if self._format else error_us)


AudioPlayer._update_correction_schedule = _plan_from_the_block_playing

if __name__ == "__main__":
    sys.exit(main())
