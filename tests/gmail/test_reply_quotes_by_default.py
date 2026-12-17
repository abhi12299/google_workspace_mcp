"""A reply quotes the message it answers unless the caller opts out, so the
recipient keeps the thread in one message. This fork turns quote_original on
by default; Outlook readers in particular lose the earlier thread without it."""

import base64

import pytest

from core.utils import UserInputError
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


def _service_with_thread(html="<p>Original html</p>", text="Original plain text"):
    service = _mock_gmail_service()
    service.users().messages().send().execute.return_value = {"id": "sent"}
    service.users().drafts().create().execute.return_value = {"id": "draft"}
    service.users().threads().get().execute.return_value = {
        "messages": [
            _thread_message(
                "<msg1@example.com>",
                from_value="Alice Example <alice@example.com>",
                text=text,
                html=html,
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
    assert "gmail_quote" in html_part
    assert "<p>Original html</p>" in html_part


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


OUTLOOK_HTML = (
    "<html><head><style>p{color:red;font-size:30px}</style></head>"
    '<body lang="EN-US"><p>Outlook body</p>'
    '<img src="cid:image001.png@01DA0000" width="40"></body></html>'
)


@pytest.mark.asyncio
@TOOLS
@PATHS
async def test_quote_keeps_only_the_originals_body_without_inline_images(
    tool, read, attachments
):
    """Outlook sends a whole HTML document. Its <head> styles would restyle the
    reply, and its cid: images have no part in the reply, so they would show
    broken; only the body content is quoted."""
    service = _service_with_thread(html=OUTLOOK_HTML, text="Outlook body")

    await _reply(tool, service, attachments=attachments)

    html_part = _html(read(service))
    assert "<p>Outlook body</p>" in html_part
    assert "<style" not in html_part
    assert "<head" not in html_part
    assert "cid:" not in html_part


@pytest.mark.asyncio
@TOOLS
async def test_quote_of_an_image_only_html_original_falls_back_to_its_text(tool, read):
    service = _service_with_thread(
        html='<html><body><img src="cid:sig.png"></body></html>',
        text="Text of the original",
    )

    await _reply(tool, service)

    html_part = _html(read(service))
    assert "Text of the original" in html_part
    assert "cid:" not in html_part


# Leaving quote_original out is not the same as passing false: an explicit
# false is a request the call must honour or refuse.


@pytest.mark.asyncio
async def test_sending_a_draft_by_id_refuses_an_explicit_quote_choice():
    service = _mock_gmail_service()

    with pytest.raises(UserInputError, match="quote_original"):
        await _unwrap(send_gmail_message)(
            service=service,
            user_google_email="user@example.com",
            draft_id="r-1",
            quote_original=False,
        )
    service.users.return_value.drafts.return_value.send.assert_not_called()


@pytest.mark.asyncio
async def test_dropping_the_quote_on_update_needs_a_body():
    service = _mock_gmail_service()

    with pytest.raises(UserInputError, match="quote_original"):
        await _unwrap(draft_gmail_message)(
            service=service,
            user_google_email="user@example.com",
            action="update",
            draft_id="r-1",
            cc="x@example.com",
            quote_original=False,
            include_signature=False,
        )
    service.users.return_value.drafts.return_value.update.assert_not_called()
