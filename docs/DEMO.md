# Three-minute demo

1. **Health check (20 seconds).** Show `/health` on the local or configured
   service and say: “The service is running, but no secret or message content is exposed.”
2. **Safe incoming email (35 seconds).** Run `scripts/attack_demo.py` and say: “Classification uses bounded, redacted data and email text cannot become an instruction.”
3. **WhatsApp menu (35 seconds).** Run `scripts/simulate_flow.py` and say: “The owner sees opaque, paginated category and email choices.”
4. **Reply approval (45 seconds).** Show the draft, edit it, and approve it in dry-run mode; say: “A draft is hashed, recipient-locked, and never sent automatically.”
5. **Pause and cron protection (30 seconds).** Show pause behavior and the
   configured diagnostics script; say: “The kill switch stops actions and cron
   rejects missing credentials.”
6. **Security controls (15 seconds).** Show the secret scan and say: “Tracked files are checked for common credential patterns before release.”

## If the internet fails

Use a recorded screen demo for the deployed health and cron checks, then run
`scripts/simulate_flow.py` and `scripts/attack_demo.py` locally. Both use fake
services and WhatsApp simulate mode; they do not contact Meta, Gmail, or Gemini.
