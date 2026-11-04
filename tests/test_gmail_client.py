from app.gmail import GmailClient, ParsedMessage


class FakeModify:
    def __init__(self, calls: list[dict]) -> None:
        self.calls = calls

    def modify(self, **kwargs):
        self.calls.append(kwargs)
        return self

    def send(self, **kwargs):
        self.calls.append(kwargs)
        return self

    def execute(self):
        return {}


class FakeMessages:
    def __init__(self, calls: list[dict]) -> None:
        self.modify_api = FakeModify(calls)

    def modify(self, **kwargs):
        return self.modify_api.modify(**kwargs)

    def send(self, **kwargs):
        return self.modify_api.send(**kwargs)


class FakeUsers:
    def __init__(self, calls: list[dict]) -> None:
        self.messages_api = FakeMessages(calls)

    def messages(self):
        return self.messages_api


def test_dry_run_does_not_modify_or_send() -> None:
    calls: list[dict] = []
    client = GmailClient(FakeUsers(calls), dry_run=True)
    client.archive("message-1")
    client.add_label("message-1", "label-1")
    client.send_threaded_reply(
        ParsedMessage("id", "thread", "sender@example.com", "Subject", "", "", None, None),
        "Reply",
        "sender@example.com",
    )
    assert calls == []
