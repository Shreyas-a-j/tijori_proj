"""Offline tests for the AgentMail adapter using an isolated fake SDK."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from agentmail import (
    MessageReceivedEvent,
    SendMessageResponse,
    Subscribe,
    Subscribed,
)
from agentmail.core.unchecked_base_model import construct_type
from agentmail.inboxes import CreateInboxRequest, Inbox

import tijori_lite.agentmail_adapter as agentmail_adapter
from tijori_lite.agentmail_adapter import (
    DEFAULT_CLIENT_ID,
    AgentMailAdapter,
    AgentMailConfigError,
    ApprovalRequiredError,
    UntrustedEventError,
    build_agentmail_adapter,
)


def make_received_event(
    *,
    event_id: str,
    inbox_id: str,
    from_: str,
    message_id: str = "msg-1",
    thread_id: str = "thread-1",
    text: str = "Sender text",
    subject: str = "Subject",
    event_type: str = "message.received",
) -> MessageReceivedEvent:
    now = datetime.now(timezone.utc)
    event = construct_type(
        type_=MessageReceivedEvent,
        object_={
            "type": "event",
            "event_type": event_type,
            "event_id": event_id,
            "message": {
                "inbox_id": inbox_id,
                "thread_id": thread_id,
                "message_id": message_id,
                "labels": [],
                "timestamp": now,
                "from": from_,
                "to": [inbox_id],
                "subject": subject,
                "text": text,
                "extracted_text": text,
                "size": len(text),
                "updated_at": now,
                "created_at": now,
            },
            "thread": {
                "inbox_id": inbox_id,
                "thread_id": thread_id,
                "labels": [],
                "timestamp": now,
                "senders": [from_],
                "recipients": [inbox_id],
                "last_message_id": message_id,
                "message_count": 1,
                "size": len(text),
                "updated_at": now,
                "created_at": now,
            },
        },
    )
    assert isinstance(event, MessageReceivedEvent)
    return event

class FakeMessages:
    def __init__(self) -> None:
        self.sends: list[dict[str, object]] = []
        self.replies: list[dict[str, object]] = []
        self.reply_threads: dict[str, str] = {}

    def send(
        self,
        inbox_id: str,
        *,
        to: object,
        subject: str,
        text: str,
    ) -> SendMessageResponse:
        self.sends.append(
            {"inbox_id": inbox_id, "to": to, "subject": subject, "text": text}
        )
        return SendMessageResponse.model_construct(
            message_id=f"sent-{len(self.sends)}",
            thread_id=f"thread-sent-{len(self.sends)}",
        )

    def reply(
        self,
        inbox_id: str,
        message_id: str,
        *,
        text: str,
    ) -> SendMessageResponse:
        self.replies.append(
            {"inbox_id": inbox_id, "message_id": message_id, "text": text}
        )
        thread_id = self.reply_threads.get(message_id, f"thread-reply-{len(self.replies)}")
        return SendMessageResponse.model_construct(
            message_id=f"reply-{len(self.replies)}",
            thread_id=thread_id,
        )


class FakeInboxes:
    def __init__(self, inbox_id: str) -> None:
        self.inbox_id = inbox_id
        self.create_requests: list[CreateInboxRequest | None] = []
        self.messages = FakeMessages()

    def create(self, *, request: CreateInboxRequest | None = None) -> Inbox:
        self.create_requests.append(request)
        return Inbox.model_construct(
            pod_id="pod-1",
            inbox_id=self.inbox_id,
            email=self.inbox_id,
        )


class FakeSocket:
    def __init__(self, events: list[object]) -> None:
        self.events = events
        self.subscriptions: list[Subscribe] = []

    def send_subscribe(self, message: Subscribe) -> None:
        self.subscriptions.append(message)

    def __iter__(self) -> Iterator[object]:
        return iter(self.events)


class FakeWebsockets:
    def __init__(self, events: list[object] | None = None) -> None:
        self.events = list(events or [])
        self.socket: FakeSocket | None = None
        self.connect_calls = 0

    @contextmanager
    def connect(self) -> Iterator[FakeSocket]:
        self.connect_calls += 1
        self.socket = FakeSocket(self.events)
        yield self.socket


class FakeAgentMail:
    def __init__(
        self,
        *,
        inbox_id: str = "inbox@agentmail.to",
        events: list[object] | None = None,
    ) -> None:
        self.inboxes = FakeInboxes(inbox_id)
        self.websockets = FakeWebsockets(events)


def test_ensure_inbox_creates_once_and_reuses_id() -> None:
    fake = FakeAgentMail(inbox_id="inbox@agentmail.to")
    adapter = AgentMailAdapter(fake)

    first = adapter.ensure_inbox()
    second = adapter.ensure_inbox()

    assert first == second == "inbox@agentmail.to"
    assert len(fake.inboxes.create_requests) == 1
    request = fake.inboxes.create_requests[0]
    assert isinstance(request, CreateInboxRequest)
    assert request.client_id == DEFAULT_CLIENT_ID
    assert fake.inboxes.messages.sends == []
    assert fake.inboxes.messages.replies == []


def test_approved_send_and_reply_route_with_thread_ids() -> None:
    fake = FakeAgentMail(inbox_id="inbox@agentmail.to")
    fake.inboxes.messages.reply_threads["msg-in-1"] = "thread-in-1"
    adapter = AgentMailAdapter(fake)

    sent = adapter.send_message(
        to="customer@example.com",
        subject="Hello",
        text="Body",
        approved=True,
    )
    assert sent.thread_id == "thread-sent-1"
    assert fake.inboxes.messages.sends == [
        {
            "inbox_id": "inbox@agentmail.to",
            "to": "customer@example.com",
            "subject": "Hello",
            "text": "Body",
        }
    ]

    event = make_received_event(
        event_id="evt-1",
        inbox_id="inbox@agentmail.to",
        from_="customer@example.com",
        message_id="msg-in-1",
        thread_id="thread-in-1",
    )
    pending = adapter.process_inbound_event(event)
    assert pending is not None
    assert pending.thread_id == "thread-in-1"

    replied = adapter.reply_to_pending(
        pending,
        text="Approved reply",
        approved=True,
    )
    assert replied.thread_id == "thread-in-1"
    assert fake.inboxes.messages.replies == [
        {
            "inbox_id": "inbox@agentmail.to",
            "message_id": "msg-in-1",
            "text": "Approved reply",
        }
    ]


def test_duplicate_inbound_event_produces_one_pending_reply() -> None:
    fake = FakeAgentMail(inbox_id="inbox@agentmail.to")
    adapter = AgentMailAdapter(fake)
    adapter.ensure_inbox()
    event = make_received_event(
        event_id="evt-dup",
        inbox_id="inbox@agentmail.to",
        from_="customer@example.com",
    )

    first = adapter.process_inbound_event(event)
    second = adapter.process_inbound_event(event)

    assert first is not None
    assert second is None
    assert len(adapter.pending_replies) == 1
    assert fake.inboxes.messages.sends == []
    assert fake.inboxes.messages.replies == []


def test_wrong_inbox_and_self_mail_produce_no_pending_reply() -> None:
    fake = FakeAgentMail(inbox_id="inbox@agentmail.to")
    adapter = AgentMailAdapter(fake)
    adapter.ensure_inbox()

    wrong_inbox = make_received_event(
        event_id="evt-wrong-inbox",
        inbox_id="other@agentmail.to",
        from_="customer@example.com",
    )
    self_mail = make_received_event(
        event_id="evt-self",
        inbox_id="inbox@agentmail.to",
        from_="Inbox <inbox@agentmail.to>",
    )

    assert adapter.process_inbound_event(wrong_inbox) is None
    assert adapter.process_inbound_event(self_mail) is None
    assert adapter.pending_replies == ()
    assert fake.inboxes.messages.sends == []
    assert fake.inboxes.messages.replies == []


def test_untrusted_events_rejected_before_content_is_read() -> None:
    fake = FakeAgentMail(inbox_id="inbox@agentmail.to")
    adapter = AgentMailAdapter(fake)
    adapter.ensure_inbox()

    class TrapEvent:
        @property
        def message(self) -> object:
            raise AssertionError("message content was read before trust check")

    with pytest.raises(UntrustedEventError):
        adapter.process_inbound_event(TrapEvent())

    spam_event = make_received_event(
        event_id="evt-spam",
        inbox_id="inbox@agentmail.to",
        from_="customer@example.com",
        event_type="message.received.spam",
    )
    with pytest.raises(UntrustedEventError):
        adapter.process_inbound_event(spam_event)

    assert adapter.pending_replies == ()
    assert fake.inboxes.messages.sends == []
    assert fake.inboxes.messages.replies == []


def test_lack_of_approval_produces_zero_sends() -> None:
    fake = FakeAgentMail(inbox_id="inbox@agentmail.to")
    adapter = AgentMailAdapter(fake)
    adapter.ensure_inbox()

    with pytest.raises(ApprovalRequiredError):
        adapter.send_message(
            to="customer@example.com",
            subject="Hello",
            text="Body",
        )
    with pytest.raises(ApprovalRequiredError):
        adapter.reply_to_message("msg-in-1", text="Reply")

    assert fake.inboxes.messages.sends == []
    assert fake.inboxes.messages.replies == []


def test_websocket_subscription_filters_and_never_auto_replies() -> None:
    inbox_id = "inbox@agentmail.to"
    accepted = make_received_event(
        event_id="evt-1",
        inbox_id=inbox_id,
        from_="customer@example.com",
        message_id="msg-1",
        thread_id="thread-1",
    )
    events: list[object] = [
        Subscribed(
            type="subscribed",
            inbox_ids=[inbox_id],
            event_types=["message.received"],
        ),
        {"type": "event", "event_type": "message.received", "message": {}},
        accepted,
        make_received_event(
            event_id="evt-1",
            inbox_id=inbox_id,
            from_="customer@example.com",
        ),
        make_received_event(
            event_id="evt-other-inbox",
            inbox_id="other@agentmail.to",
            from_="customer@example.com",
        ),
        make_received_event(
            event_id="evt-self",
            inbox_id=inbox_id,
            from_=inbox_id,
        ),
    ]
    fake = FakeAgentMail(inbox_id=inbox_id, events=events)
    adapter = AgentMailAdapter(fake)

    pending = list(adapter.listen_for_inbound())

    assert [item.event_id for item in pending] == ["evt-1"]
    assert [item.event_id for item in adapter.pending_replies] == ["evt-1"]
    assert fake.websockets.connect_calls == 1
    assert fake.websockets.socket is not None
    subscriptions = fake.websockets.socket.subscriptions
    assert len(subscriptions) == 1
    assert isinstance(subscriptions[0], Subscribe)
    assert subscriptions[0].inbox_ids == [inbox_id]
    assert subscriptions[0].event_types == ["message.received"]
    assert fake.inboxes.messages.sends == []
    assert fake.inboxes.messages.replies == []


def test_live_factory_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTMAIL_API_KEY", raising=False)

    with pytest.raises(AgentMailConfigError):
        build_agentmail_adapter()


def test_live_factory_builds_client_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    created: dict[str, str] = {}

    class CaptureClient:
        def __init__(self, *, api_key: str) -> None:
            created["api_key"] = api_key

    monkeypatch.setattr(agentmail_adapter, "AgentMail", CaptureClient)
    monkeypatch.setenv("AGENTMAIL_API_KEY", "synthetic-test-key")

    adapter = build_agentmail_adapter(inbox_id="inbox@agentmail.to")

    assert isinstance(adapter, AgentMailAdapter)
    assert created["api_key"] == "synthetic-test-key"
    assert adapter.inbox_id == "inbox@agentmail.to"
