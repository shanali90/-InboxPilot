# InboxPilot Internship Submission

**Author: <AUTHOR NAME>**

## Project title

**InboxPilot: Secure Gmail Triage and WhatsApp Productivity Assistant**

This submission package was designed, directed, tested, and deployed by
<AUTHOR NAME>, with AI coding assistants used for implementation help.
Reviewers can run it safely with simulated WhatsApp delivery and dry-run Gmail
approvals before configuring any external credentials.

## Problem statement

Important email is difficult to triage quickly. Users need a system that can
identify urgent messages, separate work from financial and security alerts,
explain message content, and prepare replies without allowing automation to
send an unsafe response autonomously.

## End-to-end architecture and data flow

1. Gmail OAuth provides read access through an encrypted refresh-token workflow.
2. The poll worker fetches new unread messages and full MIME content.
3. A deterministic safety filter handles sensitive finance and security messages.
4. Remaining messages are classified by validated Gemini structured output.
5. Email records, categories, summaries, full bodies, drafts, and idempotency
   markers are stored in SQLite or Neon PostgreSQL.
6. The WhatsApp webhook verifies Meta's HMAC-SHA256 signature and accepts only
   the configured owner.
7. The bot presents category and email menus through WhatsApp interactive lists.
8. A View action produces an Email Explainer; Reply creates a draft.
9. The owner must explicitly approve a draft before Gmail send logic runs.

## Key capabilities implemented

### Ten-category smart triage

The menu provides Urgent & Priority, Work & Projects, Interviews & Careers,
Clients & Support, Finance & Billing, Security & Alerts, DevOps & Server Alerts,
Education & Internships, Newsletters & Updates, and General & Personal.
Interactive lists respect WhatsApp's ten-row limit and show up to ten emails.

### Detailed AI Email Explainer

Gmail MIME parsing prefers full `text/plain` content and converts HTML content
to readable text when plain text is absent. View responses include subject,
sender, category, priority, a multi-sentence summary, and clear action guidance.
Email content is bounded, redacted, and delimited as untrusted input.

### Human-in-the-loop reply drafting

Reply generation uses validated structured output when Gemini is available.
If the provider, model, quota, or key fails, InboxPilot creates a professional
context-aware fallback draft from the stored email. The owner receives
Approve & Send, Edit, and Reject controls. Approval revalidates the original
recipient, thread, draft hash, sensitive-message policy, and daily limit.

### Real-time cron polling

The poll path fetches recent unread messages, persists full bodies, classifies
them, and sends a WhatsApp card with target-bound View, Reply, and Archive
actions. Gmail message IDs and processed-event markers prevent duplicate work.
The owner can also issue `poll` or `sync` from WhatsApp.

## Security and reliability engineering

- Zero-secret repository policy enforced by ignore rules and `secret_scan.py`.
- OAuth refresh tokens encrypted with Fernet at rest.
- HMAC-SHA256 verification for inbound WhatsApp webhooks.
- Owner-number normalization and owner-only message handling.
- Prompt-injection boundary defense for email and draft content.
- Human approval gate before any live Gmail reply.
- `DRY_RUN=true` default, daily send cap, no-reply and mailing-list safeguards.
- Poll failure reason codes, bounded polling, idempotency, and safe diagnostics.
- Logs and status responses exclude token values, message bodies, phone numbers,
  and credential-bearing URLs.
- HTTP responses include defensive security headers, optional CORS is restricted
  to explicitly configured HTTP(S) origins, and signed webhook requests are
  rate limited with bounded message and edit-input sizes.

## Automated test suite and verification summary

The test suite covers configuration and secret handling, Gmail parsing,
categorization, prompt-injection boundaries, database models, WhatsApp
normalization and signatures, interactive routing, fallback replies, polling,
deployment diagnostics, and secret scanning.

Recommended verification commands:

```powershell
.venv\Scripts\python.exe -m pytest -q --basetemp C:\dev\InboxPilot\.pytest-basetemp
.venv\Scripts\python.exe scripts\secret_scan.py
```

The current verification result is **87 passed**. The expected result is a
passing test suite and a `PASS` result from the secret
scanner. Before submission, inspect `git status --short` and confirm no
environment files, credential files, token files, database files, or temporary
test directories are staged.

## Reviewer setup

1. Install Python 3.12 or newer and create `.venv`.
2. Install `requirements.txt`, copy `.env.example` to `.env`, and use only
   local dummy values with `WHATSAPP_MODE=simulate` and `DRY_RUN=true`.
3. Run the test and secret-scan commands above.
4. Run `scripts\simulate_flow.py` to inspect the end-to-end draft approval flow.
5. For a hosted review, follow [END_TO_END_BUILD_GUIDE.md](END_TO_END_BUILD_GUIDE.md)
   and add secrets only through the deployment provider.

## How it was built

<AUTHOR NAME> designed the architecture, directed implementation, tested the
behavior, and deployed the application. AI coding assistants were used for
implementation help, review support, and test iteration; product decisions and
release ownership remain with <AUTHOR NAME>.
