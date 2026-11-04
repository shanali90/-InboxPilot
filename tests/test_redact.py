from app.redact import redact_text


def test_redacts_codes_cards_ids_passwords_and_token_links() -> None:
    value = (
        "65731 is your code to confirm this email. OTP: 482901. "
        "Card 4111 1111 1111 1111, customer 12345678901, password=hunter2, "
        "https://example.test/confirm?token=abc123"
    )
    redacted = redact_text(value)
    assert "65731" not in redacted
    assert "482901" not in redacted
    assert "4111 1111 1111 1111" not in redacted
    assert "12345678901" not in redacted
    assert "hunter2" not in redacted
    assert "abc123" not in redacted


def test_redact_handles_empty_and_non_secret_links() -> None:
    assert redact_text("") == ""
    assert redact_text("Read https://example.test/news") == "Read https://example.test/news"

