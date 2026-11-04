from pathlib import Path

from scripts.preflight import missing_or_empty_variables


def test_checker_detects_missing_variables_in_temporary_environment(
    tmp_path: Path,
) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "GEMINI_API_KEY=key",
                "GEMINI_MODEL=gemini-test",
                "DATABASE_URL=sqlite:///./test.db",
                "OWNER_WHATSAPP_NUMBER=+123456789",
                "WHATSAPP_TOKEN=token",
                "WHATSAPP_PHONE_NUMBER_ID=phone-id",
                "WHATSAPP_VERIFY_TOKEN=verify",
                "WHATSAPP_APP_SECRET=app-secret",
                "CRON_SECRET=cron-secret",
                "GMAIL_CREDENTIALS_PATH=credentials.json",
            ]
        ),
        encoding="utf-8",
    )

    assert "FERNET_KEY" in missing_or_empty_variables(
        env_path, ["GEMINI_MODEL", "FERNET_KEY"]
    )
    assert "GEMINI_MODEL" not in missing_or_empty_variables(
        env_path, ["GEMINI_MODEL", "FERNET_KEY"]
    )
