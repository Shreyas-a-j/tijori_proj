"""Small AgentMail adapter for Tijori Lite.

Importing this module has no side effects: it does not read the environment,
create a client, open a WebSocket, create an inbox, or send mail. The live
factory (:func:`build_agentmail_adapter`) is the only place that reads
``AGENTMAIL_API_KEY`` and creates an :class:`AgentMail` client.

Inbound messages are only turned into :class:`PendingReply` records. They are
never answered automatically. Every outbound send or reply needs explicit human
approval (``approved=True``) and the sender's subject/body stay untrusted data.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from agentmail import (
    AgentMail,
    MessageReceivedEvent,
    SendMessageResponse,
    Subscribe,
)
from agentmail.inboxes import CreateInboxRequest, Inbox, InboxId
from agentmail.messages import MessageId
from agentmail.messages.types.addresses import Addresses

DEFAULT_CLIENT_ID = "tijori-lite-mail"


class AgentMailConfigError(RuntimeError):
    """Raised when the live AgentMail factory cannot read its API key."""


class ApprovalRequiredError(RuntimeError):
    """Raised when an outbound message is attempted without approval."""


class UntrustedEventError(ValueError):
    """Raised when an event is not an authenticated SDK message.received event."""


@dataclass(frozen=True)
class PendingReply:
    """One inbound message waiting for human approval.

    ``sender``, ``subject`` and ``body`` come from the sender and are untrusted.
    This record never causes a send by itself.
    """

    event_id: str
    inbox_id: InboxId
    message_id: MessageId
    thread_id: str
    sender: str
    subject: str
    body: str


class _MessagesClient(Protocol):
    def send(
        self, inbox_id: InboxId, *, to: Addresses, subject: str, text: str
    ) -> SendMessageResponse: ...

    def reply(
        self, inbox_id: InboxId, message_id: MessageId, *, text: str
    ) -> SendMessageResponse: ...


class _InboxesClient(Protocol):
    messages: _MessagesClient

    def create(
        self, *, request: CreateInboxRequest | None = None
    ) -> Inbox: ...


class _SocketClient(Protocol):
    def send_subscribe(self, message: Subscribe) -> None: ...

    def __iter__(self) -> Iterator[object]: ...


class _WebsocketsClient(Protocol):
    def connect(self) -> AbstractContextManager[_SocketClient]: ...


class AgentMailClientLike(Protocol):
    """Minimal SDK client surface used by the adapter (real or fake)."""

    inboxes: _InboxesClient
    websockets: _WebsocketsClient


def _normalise_address(value: str) -> str:
    text = value.strip().lower()
    if "<" in text and ">" in text:
        start = text.find("<") + 1
        end = text.find(">", start)
        if end > start:
            text = text[start:end].strip()
    return text


class AgentMailAdapter:
    """Explicit operations over an injected AgentMail client."""

    def __init__(
        self,
        client: AgentMailClientLike,
        *,
        inbox_id: InboxId | None = None,
        client_id: str = DEFAULT_CLIENT_ID,
    ) -> None:
        self._client = client
        self._inbox_id: InboxId | None = inbox_id
        self._inbox_email: str | None = None
        self._client_id = client_id
        self._seen_event_ids: set[str] = set()
        self._pending_replies: list[PendingReply] = []

    @property
    def inbox_id(self) -> InboxId | None:
        return self._inbox_id

    @property
    def pending_replies(self) -> tuple[PendingReply, ...]:
        return tuple(self._pending_replies)

    def ensure_inbox(self) -> InboxId:
        """Create the inbox once, or reuse the ID already known."""
        if self._inbox_id is not None:
            return self._inbox_id
        inbox = self._client.inboxes.create(
            request=CreateInboxRequest(client_id=self._client_id)
        )
        self._inbox_id = inbox.inbox_id
        self._inbox_email = getattr(inbox, "email", None)
        return self._inbox_id

    def _self_addresses(self) -> set[str]:
        addresses: set[str] = set()
        if self._inbox_id:
            addresses.add(_normalise_address(self._inbox_id))
        if self._inbox_email:
            addresses.add(_normalise_address(self._inbox_email))
        return addresses

    def process_inbound_event(self, event: object) -> PendingReply | None:
        """Validate and route one inbound event; never sends anything.

        Untrusted objects are rejected before ``event.message`` is read. Only
        ``message.received`` events for this inbox with a new event ID and a
        sender other than this inbox become a pending reply.
        """
        if not isinstance(event, MessageReceivedEvent):
            raise UntrustedEventError("event did not come from the SDK event type")
        if event.event_type != "message.received":
            raise UntrustedEventError("event type is not message.received")
        event_id = event.event_id
        if not isinstance(event_id, str) or not event_id:
            raise UntrustedEventError("event ID is missing")

        inbox_id = self._inbox_id
        if inbox_id is None:
            return None

        message = event.message
        if message.inbox_id != inbox_id:
            return None

        sender = message.from_ if isinstance(message.from_, str) else ""
        if _normalise_address(sender) in self._self_addresses():
            return None

        if event_id in self._seen_event_ids:
            return None
        self._seen_event_ids.add(event_id)

        subject = message.subject if isinstance(message.subject, str) else ""
        if isinstance(message.extracted_text, str):
            body = message.extracted_text
        elif isinstance(message.text, str):
            body = message.text
        else:
            body = ""
        pending = PendingReply(
            event_id=event_id,
            inbox_id=inbox_id,
            message_id=message.message_id,
            thread_id=message.thread_id,
            sender=sender,
            subject=subject,
            body=body,
        )
        self._pending_replies.append(pending)
        return pending

    def listen_for_inbound(self) -> Iterator[PendingReply]:
        """Yield pending replies from the SDK's authenticated WebSocket.

        The SDK connection sends the API key. The subscription is limited to
        this inbox and to ``message.received``. Events are pushed into the same
        validation path as :meth:`process_inbound_event`; untrusted events are
        rejected without reading their content, and nothing is auto-replied.
        """
        inbox_id = self.ensure_inbox()
        with self._client.websockets.connect() as socket:
            socket.send_subscribe(
                Subscribe(inbox_ids=[inbox_id], event_types=["message.received"])
            )
            for event in socket:
                try:
                    pending = self.process_inbound_event(event)
                except UntrustedEventError:
                    continue
                if pending is not None:
                    yield pending

    def send_message(
        self,
        *,
        to: Addresses,
        subject: str,
        text: str,
        approved: bool = False,
    ) -> SendMessageResponse:
        """Send a new message only after explicit human approval."""
        if approved is not True:
            raise ApprovalRequiredError("human approval is required to send mail")
        inbox_id = self.ensure_inbox()
        return self._client.inboxes.messages.send(
            inbox_id, to=to, subject=subject, text=text
        )

    def reply_to_message(
        self,
        message_id: MessageId,
        *,
        text: str,
        approved: bool = False,
    ) -> SendMessageResponse:
        """Reply in the original thread only after explicit human approval."""
        if approved is not True:
            raise ApprovalRequiredError("human approval is required to reply")
        inbox_id = self.ensure_inbox()
        return self._client.inboxes.messages.reply(
            inbox_id, message_id, text=text
        )

    def reply_to_pending(
        self,
        pending: PendingReply,
        *,
        text: str,
        approved: bool = False,
    ) -> SendMessageResponse:
        """Reply to a pending inbound message after explicit human approval."""
        return self.reply_to_message(pending.message_id, text=text, approved=approved)


def build_agentmail_adapter(
    *,
    inbox_id: InboxId | None = None,
    client_id: str = DEFAULT_CLIENT_ID,
) -> AgentMailAdapter:
    """Live factory: read ``AGENTMAIL_API_KEY`` and create the SDK client."""
    api_key = os.environ.get("AGENTMAIL_API_KEY", "").strip()
    if not api_key:
        raise AgentMailConfigError("AGENTMAIL_API_KEY is required")
    client = AgentMail(api_key=api_key)
    return AgentMailAdapter(client, inbox_id=inbox_id, client_id=client_id)

