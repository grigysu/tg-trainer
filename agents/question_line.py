"""The line for questions about notes.

The model server answers a few requests at a time. More questions wait here in the order in
which they came, so nobody has to try again later.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

MOST_PER_PERSON = 3  # waiting questions, so that one person cannot fill the line


@dataclass(eq=False)
class Ticket:
    chat_id: int
    turn: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    note: object = None  # the Telegram message that shows the place in the line


class QuestionLine:
    def __init__(self, places: int):
        self.places = self.free = places  # questions answered at the same time
        self.waiting: list[Ticket] = []

    def join(self, chat_id: int) -> Ticket | None:
        """None when this person already has enough questions in the line."""
        if sum(t.chat_id == chat_id for t in self.waiting) >= MOST_PER_PERSON:
            return None
        ticket = Ticket(chat_id)
        if self.free:
            self.free -= 1
            ticket.turn.set_result(None)
        else:
            self.waiting.append(ticket)
        return ticket

    def place(self, ticket: Ticket) -> int:
        """1 for the next one, 0 when it is this question's turn."""
        return self.waiting.index(ticket) + 1 if ticket in self.waiting else 0

    def done(self) -> None:
        """One question is answered; the next one starts."""
        if self.waiting:
            self.waiting.pop(0).turn.set_result(None)
        else:
            self.free += 1

    @property
    def is_busy(self) -> bool:
        return self.free < self.places
