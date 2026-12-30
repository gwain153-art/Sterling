"""sendspin 9.1.0 with two faults put right, so the soundbar starts in time and stays there. Both are in its timing check,
which compares the sound reaching the speaker with how far it has read. Look at them again before changing its version.

1. It has already read the block it's about to play, so it always thinks it's one block (2048 samples, 43 ms) ahead, and over
   the first 25 seconds of every song it slows down until it's 43 ms late. Measured against the HomePod with a microphone on
   30 Dec 2026: 19 ms late after a few seconds, 45 ms after fifteen.
2. When it's far out, as after a gap in the music (Spotify stopping for a while), it only marks itself as in time: the sound
   isn't moved, so it stays that far out until the next song is started. Here it moves: it skips what it's behind by, or
   waits for what it's ahead by."""
import sys

from sendspin.audio import AudioPlayer, PlaybackState
from sendspin.cli import main

FAR_OUT_US = 60_000   # further than this it moves in one go; less is made up slowly, too slowly to hear
IN_A_ROW = 3          # and only if it's seen this often, as one reading can fall halfway through a block

_plan = AudioPlayer._update_correction_schedule
_play = AudioPlayer._audio_callback
_clear = AudioPlayer.clear


def _in_time_again(self) -> None:
    self._far_out, self._move_us = 0, 0
    self._insert_every_n_frames = self._drop_every_n_frames = 0
    self._sync_error_filter.reset()
    self._sync_error_filtered_us = 0.0


def _plan_or_move(self, error_us: int) -> None:
    if not self._format:
        return
    error_us += round(self._BLOCKSIZE * 1_000_000 / self._format.sample_rate)
    if getattr(self, "_move_us", 0):
        return   # about to move: what's measured until then is old
    settled = self._now_us() - self._playback_started_loop_time_us >= self._CORRECTION_START_GRACE_US
    self._far_out = getattr(self, "_far_out", 0) + 1 if abs(error_us) > FAR_OUT_US and settled else 0
    if self._far_out >= IN_A_ROW:
        print(f"both-speakers: {error_us / 1000:.0f} ms out, moving", flush=True)
        self._far_out, self._move_us = 0, error_us
    elif not self._far_out:
        _plan(self, error_us)


def _play_after_moving(self, outdata, frames, time, status) -> None:
    move = getattr(self, "_move_us", 0)
    if move and self._format and self._playback_state == PlaybackState.PLAYING and not status:
        n = abs(move) * self._format.sample_rate // 1_000_000
        if move > 0:
            self._skip_input_frames(n)
            _in_time_again(self)
        elif n >= frames:   # a whole block of waiting
            memoryview(outdata).cast("B")[:] = bytes(frames * self._format.frame_size)
            self._update_playback_position_from_dac(time)
            self._move_us += frames * 1_000_000 // self._format.sample_rate
            return
        else:               # the last part of the wait, then the music
            start = n * self._format.frame_size
            out = memoryview(outdata).cast("B")
            out[:start] = bytes(start)
            _in_time_again(self)
            _play(self, out[start:], frames - n, time, status)
            return
    _play(self, outdata, frames, time, status)


def _clear_and_forget(self) -> None:
    self._far_out, self._move_us = 0, 0
    _clear(self)


AudioPlayer._update_correction_schedule = _plan_or_move
AudioPlayer._audio_callback = _play_after_moving
AudioPlayer.clear = _clear_and_forget

if __name__ == "__main__":
    sys.exit(main())
