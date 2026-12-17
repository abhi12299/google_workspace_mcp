"""A reply names the message it answers in plain In-Reply-To and References
headers, so Gmail files it in the thread under that message.

Outlook message IDs run past 78 characters. Gmail cannot match an ID that is
written as an RFC 2047 encoded word (``=?utf-8?q?...?=``), so the reply shows
as a new mail.
"""

import base64

import pytest

from gmail.gmail_tools import draft_gmail_message, send_gmail_message
from tests.gmail.test_draft_gmail_message import (
    _mock_gmail_service,
    _thread_message,
    _unwrap,
)

OUTLOOK_ID = (
    "<DM6PR17MB21692B3417BEE1419EBD5F19A65E2@DM6PR17MB2169.namprd17.prod.outlook.com>"
)
EARLIER_ID = "<CAOutlookEarlier0001@mail.gmail.com>"
ATTACHMENT = {
    "content": base64.b64encode(b"%PDF-1.7 agreement").decode(),
    "filename": "agreement.pdf",
    "mime_type": "application/pdf",
}


def _service_with_outlook_thread():
    service = _mock_gmail_service()
    service.users().messages().send().execute.return_value = {"id": "sent"}
    service.users().drafts().create().execute.return_value = {"id": "draft"}
    service.users().threads().get().execute.return_value = {
        "messages": [
            _thread_message(
                OUTLOOK_ID,
                from_value="Jane Outlook <jane@example.com>",
                in_reply_to=EARLIER_ID,
                references=EARLIER_ID,
                text="Original plain text",
                html="<p>Original html</p>",
            )
        ]
    }
    return service


def _raw_sent(service):
    kwargs = service.users.return_value.messages.return_value.send.call_args.kwargs
    return kwargs["body"]["raw"]


def _raw_drafted(service):
    kwargs = service.users.return_value.drafts.return_value.create.call_args.kwargs
    return kwargs["body"]["message"]["raw"]


def _header_block(raw_b64: str) -> str:
    raw = base64.urlsafe_b64decode(raw_b64).decode("ascii")
    return raw.split("\r\n\r\n", 1)[0]


def _raw_header(block: str, name: str) -> str:
    """Return one header's value as written, folded lines joined."""
    lines = block.split("\r\n")
    for index, line in enumerate(lines):
        if line.lower().startswith(name.lower() + ":"):
            value = [line[len(name) + 1 :]]
            for more in lines[index + 1 :]:
                if more[:1] not in (" ", "\t"):
                    break
                value.append(more)
            return " ".join(part.strip() for part in value if part.strip())
    raise AssertionError(f"{name} header missing from:\n{block}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool, read", [(send_gmail_message, _raw_sent), (draft_gmail_message, _raw_drafted)]
)
# A reply with attachments is built by a different path than one without.
@pytest.mark.parametrize(
    "attachments", [None, [ATTACHMENT]], ids=["no-attachment", "attachment"]
)
async def test_reply_to_long_outlook_id_keeps_plain_threading_headers(
    tool, read, attachments
):
    service = _service_with_outlook_thread()

    await _unwrap(tool)(
        service=service,
        user_google_email="user@example.com",
        to="jane@example.com",
        subject="Re: Customers API Migration",
        body="Thanks for the update.",
        thread_id="thread123",
        include_signature=False,
        attachments=attachments,
    )

    block = _header_block(read(service))
    assert "=?utf-8?" not in block.lower()
    assert _raw_header(block, "In-Reply-To") == OUTLOOK_ID
    assert _raw_header(block, "References") == f"{EARLIER_ID} {OUTLOOK_ID}"


@pytest.mark.asyncio
async def test_attachment_reply_keeps_every_other_line_within_smtp_limits():
    """Only the threading headers get the long-line exemption: bodies, the
    attachment's base64 and encoded words in other headers keep SMTP's 78."""
    service = _service_with_outlook_thread()
    long_attachment = {
        "content": base64.b64encode(bytes(range(256)) * 8).decode(),
        "filename": "agreement.pdf",
        "mime_type": "application/pdf",
    }

    await _unwrap(draft_gmail_message)(
        service=service,
        user_google_email="user@example.com",
        to="jane@example.com",
        subject="Re: Résumé of the Customers API Migration " * 3,
        body="Héllo, thanks for the update. " * 40,
        thread_id="thread123",
        include_signature=False,
        attachments=[long_attachment],
    )

    raw = base64.urlsafe_b64decode(_raw_drafted(service)).decode("ascii")
    block, _ = raw.split("\r\n\r\n", 1)
    threading_lines = {
        line for line in block.split("\r\n") if OUTLOOK_ID in line or EARLIER_ID in line
    }
    long_lines = [
        line
        for line in raw.split("\r\n")
        if len(line) > 78 and line not in threading_lines
    ]
    assert long_lines == []


@pytest.mark.asyncio
@pytest.mark.parametrize("id_length", [986, 997])
async def test_a_very_long_message_id_still_fits_rfc_5322_lines(id_length):
    """RFC 5322 caps a line at 998 characters; an ID that fits one goes on a
    continuation line of its own rather than overrunning the header line."""
    long_id = "<" + "a" * (id_length - len("<@example.com>")) + "@example.com>"
    assert len(long_id) == id_length
    service = _service_with_outlook_thread()

    await _unwrap(draft_gmail_message)(
        service=service,
        user_google_email="user@example.com",
        to="jane@example.com",
        subject="Re: Customers API Migration",
        body="Thanks.",
        thread_id="thread123",
        in_reply_to=long_id,
        references=long_id,
        include_signature=False,
        attachments=[ATTACHMENT],
    )

    raw = base64.urlsafe_b64decode(_raw_drafted(service)).decode("ascii")
    block = raw.split("\r\n\r\n", 1)[0]
    assert max(len(line) for line in raw.split("\r\n")) <= 998
    assert _raw_header(block, "In-Reply-To") == long_id
    assert _raw_header(block, "References") == long_id
