# SPDX-License-Identifier: GPL-3.0-or-later
"""ReconnectPause in monotonic seconds."""
from dataclasses import dataclass

from ..api import Outcome


@dataclass(frozen=True)
class _Pause:
    outcome: Outcome
    streak: int
    short_end: float
    end: float
    revision: int


class ReconnectPause:
    def __init__(self):
        self._states = {}

    def record(self, peer, now, revision, outcome, jitter=0, hidden=False):
        previous = self._states.pop(peer, None)
        streak = 0
        if outcome == Outcome.FAILED and previous and previous.outcome == Outcome.FAILED:
            streak = min(previous.streak + 1, 5)
        delay = min(10 << streak, 300)
        if outcome == Outcome.IDLE:
            delay = 300 if hidden else 900
        if len(self._states) >= 128:
            expired = (key for key in self._states if not self.blocked(key, now, revision))
            del self._states[next(expired, next(iter(self._states)))]
        self._states[peer] = _Pause(outcome, streak, now + 10 + jitter, now + delay + jitter, revision)
        return delay + jitter

    def blocked(self, peer, now, revision):
        state = self._states.get(peer)
        if state is None:
            return False
        if state.outcome == Outcome.IDLE and revision > state.revision:
            return now < state.short_end
        return now < state.end
