"""Sending email. Only sign-in emails so far.

No provider is chosen yet (docs/ROADMAP.md: decide before inviting anyone), so the
default "log" mailer writes the email to the server log, where you can copy the link
or code while developing. A provider plugs in as another Mailer.

Env: DEADWAX_MAIL = log (default)
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger("vinyl.mail")


@dataclass
class Email:
    to: str
    subject: str
    text: str


class Mailer(Protocol):
    def send(self, email: Email) -> None: ...


class LogMailer:
    def send(self, email: Email) -> None:
        log.warning("email to %s — %s\n%s", email.to, email.subject, email.text)


class MemoryMailer:
    """Keeps what was sent (tests)."""

    def __init__(self) -> None:
        self.sent: list[Email] = []

    def send(self, email: Email) -> None:
        self.sent.append(email)


def from_env() -> Mailer:
    kind = os.environ.get("DEADWAX_MAIL", "log")
    if kind == "log":
        return LogMailer()
    raise RuntimeError(f"unknown DEADWAX_MAIL={kind!r} (only 'log' so far)")


def sign_in_email(to: str, link: str, code: str) -> Email:
    return Email(
        to=to,
        subject=f"Your Deadwax sign-in code: {code}",
        text=(
            f"Sign in to Deadwax:\n\n{link}\n\n"
            f"Or type this code in the app: {code}\n\n"
            "The link and code work once, for 15 minutes. If you didn't ask to sign in, "
            "ignore this email."
        ),
    )
