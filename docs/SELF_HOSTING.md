# Self-hosting

InboxPilot is self-hosted. Each operator is responsible for their own API keys,
Google account, Meta/WhatsApp account, data, costs, and compliance.

1. Clone the repository and create a Python 3.12+ virtual environment.
2. Copy `.env.example` to `.env`; fill it with your own Google Cloud project,
   Gemini key, database URL, and WhatsApp Cloud API values. Never commit `.env`.
3. In Google Cloud, enable Gmail API, configure OAuth consent, download your own
   OAuth client file, and set `GMAIL_CREDENTIALS_PATH`.
4. Run the preflight and tests:
   `.venv\Scripts\python.exe scripts\preflight.py` and
   `.venv\Scripts\python.exe -m pytest`.
5. Run Gmail login with your own OAuth client:
   `.venv\Scripts\python.exe scripts\gmail_login.py`.
6. Keep `DRY_RUN=true` while testing. Run `scripts\simulate_flow.py`.
7. Deploy the FastAPI app with your platform's secret manager and set the
   WhatsApp callback URL and verify token in Meta's dashboard.
8. Configure a scheduler to call `/cron/poll` with `X-Cron-Secret`.

Telegram is not part of the current adapter; adding it requires a separate bot
token and transport implementation. Do not reuse someone else's credentials.
