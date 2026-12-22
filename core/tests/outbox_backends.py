"""Mail backends for the outbox tests: one that always fails, and one that refuses only the addresses that contain "bad"."""
from django.core.mail.backends.locmem import EmailBackend as Locmem


class FailingBackend(Locmem):
    """The mail server is down: every send raises, as a refused connection does."""

    def send_messages(self, messages):
        raise ConnectionRefusedError("the mail server refused the connection")


class RefusesBadAddresses(Locmem):
    """Sends everything except mail to an address with "bad" in it, which it refuses the way a mail server refuses an unknown mailbox."""

    def send_messages(self, messages):
        if any("bad" in address for message in messages for address in message.to):
            raise ValueError("550 no such mailbox")
        return super().send_messages(messages)
