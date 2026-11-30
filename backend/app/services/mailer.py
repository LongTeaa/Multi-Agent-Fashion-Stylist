"""Outgoing email behind one small interface.

``console`` writes messages to the log for local development (it includes the
links, so production refuses it), ``fake`` keeps them in memory for tests and
``smtp`` delivers them through any SMTP provider with the standard library.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from typing import Protocol

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str


class Mailer(Protocol):
    def send(self, message: OutgoingEmail) -> None: ...


class ConsoleMailer:
    def send(self, message: OutgoingEmail) -> None:
        logger.warning("Development email to %s: %s\n%s", message.to, message.subject, message.text)


class FakeMailer:
    def __init__(self) -> None:
        self.outbox: list[OutgoingEmail] = []

    def send(self, message: OutgoingEmail) -> None:
        self.outbox.append(message)


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def send(self, message: OutgoingEmail) -> None:
        settings = self._settings
        sender_name, sender_address = parseaddr(settings.email_from)
        envelope = EmailMessage()
        envelope["From"] = formataddr((sender_name, sender_address))
        envelope["To"] = message.to
        envelope["Subject"] = message.subject
        envelope["Message-ID"] = make_msgid(domain=sender_address.partition("@")[2] or None)
        envelope.set_content(message.text)
        envelope.add_alternative(message.html, subtype="html")

        host = settings.smtp_host or ""
        context = ssl.create_default_context()
        if settings.smtp_ssl:
            client: smtplib.SMTP = smtplib.SMTP_SSL(
                host, settings.smtp_port, timeout=settings.smtp_timeout_seconds, context=context
            )
        else:
            client = smtplib.SMTP(host, settings.smtp_port, timeout=settings.smtp_timeout_seconds)
        with client:
            if settings.smtp_starttls and not settings.smtp_ssl:
                client.starttls(context=context)
            if settings.smtp_username:
                password = settings.smtp_password.get_secret_value() if settings.smtp_password else ""
                client.login(settings.smtp_username, password)
            client.send_message(envelope)
        # The recipient's address is personal data; the log keeps only the outcome.
        logger.info("Email sent: %s", message.subject)


def build_mailer(settings: Settings) -> Mailer:
    if settings.email_backend == "smtp":
        return SmtpMailer(settings)
    if settings.email_backend == "fake":
        return FakeMailer()
    return ConsoleMailer()
