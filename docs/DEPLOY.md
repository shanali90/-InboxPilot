# Render + Neon deployment

This deployment is self-hosted. You own the Google, Gemini, Meta, database, and
hosting accounts and are responsible for every key, token, cost, and message.

## Neon

1. Open your managed PostgreSQL provider and create a project.
2. Click **Connect**, choose the database and role, and copy the pooled
   connection string.
3. Keep `sslmode=require&channel_binding=require` in the URL and store it as
   hosting provider's `DATABASE_URL`. The app normalizes PostgreSQL URLs for
   the configured driver.

## Render

1. Push this private repository to GitHub.
2. In your hosting provider, create a web service, connect the private repository, and
   use the included `render.yaml` (or enter its build/start commands manually).
3. Render's current Python documentation supports Python 3.14; this file pins
   `3.14.8`, the current default. Set the listed environment variables in
   Render's Environment page; names are also listed in `render.yaml`.
4. Set `GMAIL_CREDENTIALS_JSON` to the raw Google OAuth client JSON as a secret.
   Do not commit it. Set `DRY_RUN=true` and `ALLOW_REAL_SEND=false` initially.
5. Deploy and confirm the public `/health` endpoint returns `{"status":"ok"}`.

## Gmail token

Locally, run Gmail login with your own OAuth client and encrypted local token,
then point `DATABASE_URL` at Neon and run:

```powershell
.venv\Scripts\python.exe scripts\push_token_to_db.py
```

The script prints only success or failure. The server then loads the encrypted
refresh token from Neon; the local encrypted file is only a local-development
fallback.

## External cron

Create a cron-job.org job:

1. URL: `https://YOUR-RENDER-HOST/cron/poll`
2. Method: `POST`
3. Schedule: every 2 minutes
4. Header: `X-Cron-Secret: YOUR_CRON_SECRET`

Use `/cron/ping` with the same header for a protected keep-alive check.

## WhatsApp

In Meta's WhatsApp configuration, set the callback URL to
`https://YOUR-RENDER-HOST/webhook/whatsapp`, enter the same
`WHATSAPP_VERIFY_TOKEN`, and subscribe to the `messages` field. Replace test
credentials with a permanent System User token before going live.

## Final checklist and rollback

- [ ] Neon URL set and schema startup succeeds.
- [ ] `GMAIL_CREDENTIALS_JSON` is a valid OAuth client JSON secret.
- [ ] Encrypted Gmail token was pushed to Neon.
- [ ] WhatsApp callback verification and messages subscription succeeded.
- [ ] Cron secret header is configured and `/cron/poll` is protected.
- [ ] `DRY_RUN=true` was tested end to end.
- [ ] Only after review: set `ALLOW_REAL_SEND=true` and `DRY_RUN=false`.

To pause immediately, send `pause` to the owner bot and set `DRY_RUN=true` in
Render. To roll back, redeploy the previous commit, revoke the affected tokens,
and rotate the cron, WhatsApp, Gemini, Fernet, and database secrets as needed.
