"""Session state: a small finite-state machine, one session per chat."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from tools.run_log import RunLog
from tools.slides import Deck, SlideIndex


class State(str, Enum):
    EMPTY = "waiting for slides"
    READY = "slides loaded"
    ASKING = "collecting lesson details"
    RUNNING = "working on the package"
    PREVIEW = "preview waiting for your approval"
    APPROVED = "approved, ready to send"
    SENT = "sent"


# From each state, the states that may follow. Sending is reachable only through APPROVED.
ALLOWED: dict[State, set[State]] = {
    State.EMPTY: {State.READY},
    State.READY: {State.READY, State.ASKING, State.RUNNING, State.PREVIEW},  # back to an earlier preview
    State.ASKING: {State.READY, State.ASKING, State.RUNNING, State.PREVIEW},
    State.RUNNING: {State.READY, State.PREVIEW},
    State.PREVIEW: {State.READY, State.ASKING, State.RUNNING, State.APPROVED},
    State.APPROVED: {State.READY, State.ASKING, State.RUNNING, State.PREVIEW, State.SENT},
    State.SENT: {State.READY, State.ASKING, State.RUNNING, State.PREVIEW},
}


class StateError(Exception):
    pass


LANGUAGES = {"en": "English", "hy": "Armenian", "both": "English and Armenian"}


@dataclass
class LessonRequest:
    minutes: int | None = None
    audience: str | None = None
    language: str | None = None  # a key of LANGUAGES
    email: str | None = None

    def next_question(self) -> str | None:
        """The first missing detail. Email may be skipped, then it is an empty string."""
        for name in ("minutes", "audience", "language", "email"):
            if getattr(self, name) is None:
                return name
        return None


@dataclass
class Package:
    """The finished lesson package. `content` is English; `translated` has the same shape."""

    request: LessonRequest
    deck_name: str
    slide_count: int
    content: dict
    translated: dict | None = None
    revision_notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    timings: list[tuple[str, float]] = field(default_factory=list)

    def versions(self) -> list[tuple[str, dict]]:
        """The (language, content) pairs that the reader asked for."""
        if self.request.language == "en" or self.translated is None:
            return [("en", self.content)]
        if self.request.language == "hy":
            return [("hy", self.translated)]
        return [("en", self.content), ("hy", self.translated)]


@dataclass
class Session:
    chat_id: int
    log: RunLog
    state: State = State.EMPTY
    deck: Deck | None = None
    index: SlideIndex | None = None
    request: LessonRequest = field(default_factory=LessonRequest)
    package: Package | None = None
    waiting_for: str | None = None  # what the next plain text message answers
    version: int = 0  # grows with every preview, so buttons under an old preview stop working

    def move(self, new: State) -> None:
        if new not in ALLOWED[self.state]:
            raise StateError(f"Not possible now: {self.state.value} -> {new.value}")
        self.state = new
