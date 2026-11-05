# InboxPilot

InboxPilot is a Python backend for an email assistant that manages Gmail and communicates through WhatsApp. Phase 1 provides validated configuration, SQLAlchemy persistence models, and a health check.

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
`resume`, and `rebuild categories`. While paused, only commands are processed.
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
