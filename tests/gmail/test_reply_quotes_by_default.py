"""A reply quotes the message it answers unless the caller opts out, so the
recipient keeps the thread in one message. This fork turns quote_original on
by default; Outlook readers in particular lose the earlier thread without it."""

import base64

import pytest

from gmail.gmail_tools import draft_gmail_message, send_gmail_message
from tests.gmail.test_draft_gmail_message import (
    _mock_gmail_service,
    _parse_raw_message,
    _thread_message,
    _unwrap,
)

ATTACHMENT = {
    "content": base64.b64encode(b"%PDF-1.7 agreement").decode(),
    "filename": "agreement.pdf",
    "mime_type": "application/pdf",
}


def _service_with_thread():
    service = _mock_gmail_service()
    service.users().messages().send().execute.return_value = {"id": "sent"}
    service.users().drafts().create().execute.return_value = {"id": "draft"}
    service.users().threads().get().execute.return_value = {
        "messages": [
            _thread_message(
                "<msg1@example.com>",
                from_value="Alice Example <alice@example.com>",
                text="Original plain text",
                html="<p>Original html</p>",
            )
        ]
    }
    return service


def _sent(service):
    kwargs = service.users.return_value.messages.return_value.send.call_args.kwargs
    return _parse_raw_message(kwargs["body"]["raw"])


def _drafted(service):
    kwargs = service.users.return_value.drafts.return_value.create.call_args.kwargs
    return _parse_raw_message(kwargs["body"]["message"]["raw"])


async def _reply(tool, service, **kwargs):
    await _unwrap(tool)(
        service=service,
        user_google_email="user@example.com",
        to="alice@example.com",
        subject="Re: Meeting tomorrow",
        body="Thanks for the update.",
        thread_id="thread123",
        include_signature=False,
        **kwargs,
    )


def _html(message):
    return message.get_body(preferencelist=("html",)).get_content()


TOOLS = pytest.mark.parametrize(
    "tool, read", [(send_gmail_message, _sent), (draft_gmail_message, _drafted)]
)
PATHS = pytest.mark.parametrize(
    "attachments", [None, [ATTACHMENT]], ids=["no-attachment", "attachment"]
)


@pytest.mark.asyncio
@TOOLS
@PATHS
async def test_reply_quotes_the_original_by_default(tool, read, attachments):
    service = _service_with_thread()

    await _reply(tool, service, attachments=attachments)

    html_part = _html(read(service))
    assert "Thanks for the update." in html_part
    # The attachment path quotes the text original as ">" lines, the web path
    # quotes its HTML; either way the earlier message is there.
    assert "Original html" in html_part or "&gt; Original plain text" in html_part


@pytest.mark.asyncio
@TOOLS
@PATHS
async def test_reply_without_quote_when_caller_opts_out(tool, read, attachments):
    service = _service_with_thread()

    await _reply(tool, service, attachments=attachments, quote_original=False)

    html_part = _html(read(service))
    assert "Thanks for the update." in html_part
    assert "Original" not in html_part


@pytest.mark.asyncio
async def test_reply_draft_rebuilt_around_a_new_body_keeps_its_quote():
    service = _service_with_thread()
    service.users().drafts().get().execute.return_value = {
        "id": "r-1",
        "message": {
            "id": "m-1",
            "threadId": "thread123",
            "payload": {
                "headers": [
                    {"name": "In-Reply-To", "value": "<msg1@example.com>"},
                    {"name": "References", "value": "<msg1@example.com>"},
                    {"name": "To", "value": "alice@example.com"},
                    {"name": "Subject", "value": "Re: Meeting tomorrow"},
                ]
            },
        },
    }
    service.users().drafts().update().execute.return_value = {
        "id": "r-1",
        "message": {"id": "m-2", "threadId": "thread123"},
    }

    await _unwrap(draft_gmail_message)(
        service=service,
        user_google_email="user@example.com",
        action="update",
        draft_id="r-1",
        body="New wording.",
        include_signature=False,
    )

    kwargs = service.users.return_value.drafts.return_value.update.call_args.kwargs
    html_part = _html(_parse_raw_message(kwargs["body"]["message"]["raw"]))
    assert "New wording." in html_part
    assert "Original html" in html_part
