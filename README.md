# InboxPilot

**Author and system architect:** Zulqarnain Hyder (Shan Ali)

InboxPilot is a self-hosted Gmail-to-WhatsApp assistant for secure inbox triage,
designed and implemented by Zulqarnain Hyder (Shan Ali).
It fetches unread Gmail messages, stores their full text in SQLite or PostgreSQL,
classifies them into ten practical categories, and sends owner-only WhatsApp
notifications. Reply drafting is human-in-the-loop: a draft is shown first and
cannot be sent until the owner explicitly approves it. `DRY_RUN=true` is the
safe default.

## Architecture

```mermaid
flowchart LR
    Gmail --> Poll["/cron/poll"]
    Poll --> Classifier["Safety filter + categorizer"]
    Classifier --> DB[(SQLite/PostgreSQL)]
    DB --> Bot["WhatsApp conversation router"]
    Bot --> WhatsApp["Meta WhatsApp Cloud API"]
    Bot --> Gmail
```

## Features

- Gmail history polling with fallback, classification, archive decisions, and idempotency.
- Owner-only signed WhatsApp webhook with paginated menus and 24-hour outbox handling.
- Redacted, prompt-injection-resistant reply drafts with hash, recipient, and thread locks.
- Dry-run approvals, pause kill switch, send caps, secret scanning, and local simulators.
- Ten-category triage: Urgent & Priority, Work & Projects, Interviews & Careers,
  Clients & Support, Finance & Billing, Security & Alerts, DevOps & Server Alerts,
  Education & Internships, Newsletters & Updates, and General & Personal.
- Full plain-text Gmail extraction with cleaned HTML fallback and a structured
  Email Explainer for View actions.
- Meta-safe interactive payload sanitization with plain-text fallback delivery.
- Email lifecycle tracking keeps viewed and draft emails active until approval,
  archival, sending, or deletion.

## Security design

Webhook signatures use HMAC-SHA256 and owner normalization is checked before processing. Sensitive
emails are handled deterministically and never sent to Gemini. Email text is
delimited and redacted before prompts. Draft approval re-fetches the Gmail message,
checks its original recipient and thread, hashes the exact draft, and respects
no-reply, mailing-list, auto-submitted, pause, and dry-run safeguards. OAuth refresh
tokens are encrypted at rest with Fernet; credentials and environment files are ignored.
Prompt-injection defenses treat email content as untrusted data and keep it outside
the system instructions. Reply approval re-fetches the original Gmail thread,
validates the recipient, checks the draft hash, enforces send limits, and honors
dry-run mode.

## Limitations and future work

This project currently targets one owner and WhatsApp; Telegram is not implemented.
Gmail and Gemini access still require operator-managed OAuth/API credentials, and
the UI is intentionally minimal. Future work includes richer audit events, a
Telegram adapter, deployment templates, and broader provider-level integration tests.

## Windows development setup

The project expects Python 3.12 or newer, PowerShell, and the checked-in dependency pins.

1. Copy `.env.example` to `.env` and fill in each value. Do not commit `.env`.
2. Install dependencies into the existing virtual environment:

   ```powershell
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Run the test suite:

   ```powershell
   .venv\Scripts\python.exe -m pytest
   ```

4. Start the development server:

   ```powershell
   .venv\Scripts\python.exe -m uvicorn app.main:app --reload
   ```

5. Check `http://127.0.0.1:8000/health`.

For reviewer setup, use `WHATSAPP_MODE=simulate`, `DRY_RUN=true`, and safe local
dummy values first. Configure Gmail, Gemini, Meta WhatsApp, PostgreSQL, and
Render only when the local tests and simulated approval flow pass.

Configuration is loaded through Pydantic Settings. The application does not print or log secret values. `GEMINI_MODEL` remains configurable through the environment and is never hardcoded.

## WhatsApp Cloud API

In the Meta developer dashboard, copy the temporary or permanent access token to
`WHATSAPP_TOKEN`, the phone number ID to `WHATSAPP_PHONE_NUMBER_ID`, the app secret to
`WHATSAPP_APP_SECRET`, and choose a private webhook verify token for
`WHATSAPP_VERIFY_TOKEN`. Set `OWNER_WHATSAPP_NUMBER` in international format.
`WHATSAPP_API_VERSION` is `v27.0` (the current Graph API version documented by Meta);
`WHATSAPP_MODE=simulate` is safe for local development and `live` sends through Meta.
Set `WHATSAPP_TEMPLATE_NAME` and `WHATSAPP_TEMPLATE_LANG` to an approved template and
its language code.

After deployment, in Meta App Dashboard → WhatsApp → Configuration, set the callback
URL to `https://your-host.example/webhook/whatsapp` and enter the same value as
`WHATSAPP_VERIFY_TOKEN`. Subscribe the webhook to messages, then use the dashboard
verification button. Do not put tokens or credentials in source control.

To exercise the local signed webhook without contacting Meta:

```powershell
.venv\Scripts\python.exe scripts\simulate_whatsapp.py hi
```

## How to use the bot

Send `hi` or `menu` to see categories, then choose a category and email. Use
`Reply` to request a draft, `Edit` followed by an instruction to revise it, and
`Approve & Send` to confirm. Other commands include `help`, `stats`, `pause`,
`resume`, `poll`, `sync`, and `rebuild categories`. Natural questions are answered
using active inbox context, and edits persist across webhook requests. While paused,
only commands are processed.
The end-to-end dry-run flow can be exercised with:

```powershell
.venv\Scripts\python.exe scripts\simulate_flow.py
```

## Classification demo

The read-only demo fetches the ten newest messages, redacts prompt input, applies the
deterministic security filter, and classifies the remaining messages with validated Gemini
JSON. `DRY_RUN` is enforced for the demo, so it does not archive, label, or send mail.

```powershell
.venv\Scripts\python.exe scripts\classify_demo.py
```

## Render deployment

When deploying to Render, set the `PYTHON_VERSION` environment variable to match the Python version shown by your local preflight check. This keeps the server build on the same Python version as local development.

For a complete zero-secret setup and deployment walkthrough, see
[docs/END_TO_END_BUILD_GUIDE.md](docs/END_TO_END_BUILD_GUIDE.md). The internship
submission summary is in [docs/INTERNSHIP_SUBMISSION.md](docs/INTERNSHIP_SUBMISSION.md).

## Troubleshooting production

Use the protected status endpoint or the local environment-only check before
debugging a poll:

```powershell
.venv\Scripts\python.exe scripts\check_deployment_state.py
```

For a deployed Render service, use the interactive live check. It asks for the
base URL and secrets without echoing them or accepting them as command-line
arguments:

```powershell
.venv\Scripts\python.exe scripts\check_live.py
```

To send a signed synthetic `hi` webhook and verify the resulting reply
reason codes, add `--send-test-webhook`. This can send a real WhatsApp reply
to the owner’s phone if the deployment is configured correctly:

```powershell
.venv\Scripts\python.exe scripts\check_live.py --send-test-webhook
```

For the protected outbound check, use `--selftest`. It first attempts a
free-form message and falls back to the configured template when the
24-hour window is closed. This can send a real WhatsApp reply:

```powershell
.venv\Scripts\python.exe scripts\check_live.py --selftest
```

The status values are booleans only. `database_reachable` and `tables_present`
cover Neon connectivity and schema. `gmail_credentials_json_present_and_valid`
checks the OAuth client JSON, while `gmail_token_present_in_db` and
`gmail_token_decryptable_with_current_fernet_key` check the encrypted refresh
token. The remaining values confirm WhatsApp mode, dry-run state, owner
configuration, and required WhatsApp secrets are present.

`/cron/poll` reason codes identify the next check: `db_unreachable` means verify
`DATABASE_URL` and Neon availability; `schema_missing` means verify migrations
or table creation; `gmail_credentials_missing` and
`gmail_credentials_invalid` mean check `GMAIL_CREDENTIALS_JSON` or
`GMAIL_CLIENT_SECRETS_JSON`; `gmail_token_missing` and
`gmail_token_decrypt_failed` mean check the database token and `FERNET_KEY`;
`gmail_token_revoked` means repeat Gmail authorization; `gemini_error` means
check the Gemini key, model, quota, or API availability; and `unknown` means
use the returned request ID with the server logs.

WhatsApp logs use `signature_missing` or `signature_invalid` for webhook
authentication, `not_owner` for an owner-number mismatch, `duplicate` for a
replayed event, `unsupported_type` for an unsupported message, `parsed_ok` for
accepted webhook JSON, `reply_sent` for a successful reply, and
`reply_failed` for a Meta send failure. For `reply_failed`, only the HTTP
status and Meta error code are logged; check the WhatsApp token, phone number
ID, template/window rules, and Meta dashboard.
Webhook background failures use `reply_handler_failed`, while `bad_json`,
`status_update_ignored`, and `verify_failed` identify rejected or non-message
payloads. Poll failures also include a safe stage and exception class in the
recent events.

## Initial setup history

1. Verified local prerequisites with `python --version` and `git --version`.
2. Created `.gitignore` first with environment, credential, cache, venv, and log exclusions.
3. Initialized Git and set the default branch to `main`.
4. Created a virtual environment with `python -m venv .venv`.
5. Installed the required packages into `.venv` only and generated pinned dependencies in `requirements.txt`.
6. Created the initial project structure, including:
   - `app/main.py` with a FastAPI app and `/health` endpoint.
   - `tests/test_health.py` with a health endpoint test.
   - `.env.example` with documented variable placeholders.
7. Added Phase 1 settings validation and SQLAlchemy models for emails, categories, drafts, processed events, and application state.
8. Added pytest configuration and tests for settings validation, model creation, and relationships.
