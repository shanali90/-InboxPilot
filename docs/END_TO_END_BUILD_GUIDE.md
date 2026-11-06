# InboxPilot End-to-End Build Guide

**Author and system architect:** Zulqarnain Hyder (Shan Ali)

This guide describes a complete deployment using placeholders only. Never commit
`.env`, OAuth client files, encrypted token files, database exports, or raw
tokens. Keep `DRY_RUN=true` until the approval workflow has been tested.

## Reviewer quick start

Use the repository's safe simulation before connecting any service:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe scripts\secret_scan.py
.venv\Scripts\python.exe scripts\simulate_flow.py
```

Keep all `.env` values as local secrets. The tracked `.env.example` contains
only empty or non-sensitive placeholders. The full deployment below is optional
and should be performed only after the simulated workflow succeeds.

## Prerequisites and local setup

- Python 3.12 or newer
- Git, PowerShell, and a Google account
- A Meta developer account with WhatsApp Cloud API access
- A Neon PostgreSQL project
- A Render web service and a cron-job.org account

```powershell
git clone <repository-url>
Set-Location <repository-directory>
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Fill `.env` locally, but never commit it. The important placeholders are:

- `GEMINI_API_KEY`, `GEMINI_MODEL`, and optional `GEMINI_FALLBACK_MODELS`
- `DATABASE_URL`
- `OWNER_WHATSAPP_NUMBER`
- `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`,
  `WHATSAPP_APP_SECRET`
- `CRON_SECRET` and `FERNET_KEY`
- `GMAIL_CREDENTIALS_PATH`, `GMAIL_CLIENT_SECRETS_JSON`, or
  `GMAIL_CREDENTIALS_JSON`
- `WHATSAPP_MODE=simulate` and `DRY_RUN=true` for local work

Run the checks:

```powershell
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe scripts\secret_scan.py
.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

## Step 1: Google Cloud and Gmail OAuth

1. Create or select a Google Cloud project.
2. Enable the Gmail API.
3. Configure the OAuth consent screen with the minimum required test user.
4. Create a Desktop OAuth client and download the client JSON to the local
   path represented by `GMAIL_CREDENTIALS_PATH`.
5. Run the existing login helper:

```powershell
.venv\Scripts\python.exe scripts\gmail_login.py
```

6. Store the resulting encrypted refresh token using the repository token
   workflow. Hosted deployments can use `GMAIL_ENCRYPTED_TOKEN` and
   `GMAIL_CLIENT_SECRETS_JSON` rather than local files.
7. Keep OAuth files and token files outside Git. The application encrypts the
   refresh token with `FERNET_KEY`; Render must use the same Fernet key.

## Step 2: Neon PostgreSQL

1. Create a Neon project and database.
2. Copy the pooled PostgreSQL connection string into the local
   `DATABASE_URL` placeholder.
3. Start the application once or run the deployment state check so the schema
   is created.
4. Verify `database_reachable` and `tables_present` through the protected
   diagnostics endpoint. Do not paste the connection string into chat or logs.

## Step 3: Meta WhatsApp Cloud API

1. Create a Meta app and add WhatsApp.
2. Configure a test or permanent System User access token.
3. Set `WHATSAPP_PHONE_NUMBER_ID` to the phone number ID shown by Meta.
4. Set `OWNER_WHATSAPP_NUMBER` in international digits-only format.
5. Create a private `WHATSAPP_VERIFY_TOKEN` and set the same value in Meta's
   webhook verification form.
6. Set `WHATSAPP_APP_SECRET` to the current Meta App Secret.
7. Use `WHATSAPP_MODE=simulate` locally. Use `live` only in the deployed service
   after testing, while keeping `DRY_RUN=true` for Gmail sending.
8. Configure the callback URL as:
   `https://<render-host>/webhook/whatsapp`
9. Subscribe the webhook to the `messages` field and add the owner/test number
   as a recipient in Meta API Setup.

## Step 4: Render deployment

1. Create a Render web service connected to the repository.
2. Use a build command that installs `requirements.txt`.
3. Use:

```text
Start command: uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

4. Add Render environment variables using the placeholders from `.env.example`.
   Set `DATABASE_URL`, `FERNET_KEY`, Gmail configuration, Gemini configuration,
   WhatsApp configuration, `CRON_SECRET`, `WHATSAPP_MODE=live`, and
   `DRY_RUN=true`.
5. Deploy and wait until the service is Live.
6. Run the interactive checker locally:

```powershell
.venv\Scripts\python.exe scripts\check_live.py
.venv\Scripts\python.exe scripts\check_live.py --selftest
```

## Step 5: cron-job.org

Create a scheduled POST request to:

```text
https://<render-host>/cron/poll
```

Add the header:

```text
X-Cron-Secret: <CRON_SECRET_PLACEHOLDER>
```

Use a modest interval such as every five minutes. Do not put the secret in the
URL, query string, repository, or job name.

## Step 6: end-to-end testing and troubleshooting

1. Confirm `/health` returns success.
2. Confirm `/cron/status` shows database, schema, Gmail, WhatsApp, and dry-run
   checks as expected.
3. Send `hi` to the configured WhatsApp number. The bot should send a live
   status greeting followed by the ten-category menu.
4. Run `poll` or `sync` from the owner chat to trigger a manual Gmail sync.
5. Select a populated category, select an email, and use View, Reply, Archive,
   or Back. Reply must show Approve & Send, Edit, and Reject actions.
6. Use `--send-test-webhook` only when a real WhatsApp reply is acceptable.

Common diagnostics:

- `not_owner`: compare normalized international owner digits with Meta's `wa_id`.
- `signature_invalid`: update `WHATSAPP_APP_SECRET` after any Meta app change.
- `reply_failed` with authentication errors: use a valid permanent System User token.
- `reply_failed` with recipient errors: add and verify the owner in Meta API Setup.
- Missing Gmail token: run the local token workflow and set the encrypted value
  in the deployment without printing it.
- Decryption failure: the deployed `FERNET_KEY` must match the key used to encrypt
  the stored token.
- Empty categories: run `poll` or `rebuild categories`, then reopen the menu.
