# BIZORA live deployment checklist

This repository is deployable, but a real phone demo is not live until the owner completes the external account setup below.

## 1. Deploy the web service

1. Push this project to a GitHub repository you control. Do not commit `.env`, credentials, customer exports, or the local SQLite database.
2. In Render, choose **New + → Blueprint** and select the repository containing `render.yaml`.
3. Review the service and persistent disk settings, then create the service. The blueprint uses a persistent disk for SQLite; the disk may incur hosting charges.
4. Wait for `/health` to report `{"status":"ok", ...}`.
5. In the service environment settings, set `BIZORA_PUBLIC_URL` to the exact HTTPS service origin, with no trailing slash (for example, `https://your-service.onrender.com`).
6. Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_PHONE_NUMBER` using Render's secret environment controls. Set `OPENAI_API_KEY` if you want the optional AI-assisted multilingual fallback.
7. Save changes and redeploy. Store the generated dashboard password securely; do not paste it into source control or a public demo.

## 2. Configure Twilio Voice

1. In the Twilio Console, open the Voice-capable phone number.
2. Under **Voice configuration → A call comes in**, select **Webhook**, method **HTTP POST**.
3. Set the webhook to `https://YOUR_PUBLIC_HOST/twilio/voice`.
4. Save, then call the number from a phone you control.
5. Select a language and test a simple query before trying an action.

## 3. Configure and test SMS

1. Ensure the Twilio number/account supports outbound SMS in the destination country and that the account is permitted to send to the destination.
2. Ensure the test customer's phone is stored in E.164 format, such as `+919876543210`.
3. Ask BIZORA to prepare a payment reminder. Review the approval in the dashboard and approve it explicitly.
4. Confirm the API reports provider acceptance, then inspect the Twilio message record/status. Do not describe provider acceptance as confirmed delivery.

## 4. Security and demo safety

- Keep `BIZORA_ENV=production` and use the generated long dashboard password.
- Keep the Twilio auth token and OpenAI key secret. Rotate any credential that was ever committed or shared.
- Use only fictional/test customer details and a phone number you control for the public demo.
- Never use the demo-ledger “mark paid” action to imply that UPI/bank money was transferred.
- Do not expose the database file or `.env` publicly.
- Basic authentication and webhook signature checks are baseline safeguards, not a complete production security audit.

## 5. Go/no-go checklist

- [ ] Public HTTPS `/health` succeeds.
- [ ] Dashboard prompts for authentication.
- [ ] Dashboard loads after authentication.
- [ ] A real inbound Twilio call reaches the language menu.
- [ ] At least one supported-language question returns the correct seeded answer.
- [ ] An invoice/reminder action creates a pending approval, not an immediate side effect.
- [ ] Rejecting an approval does not execute it.
- [ ] Approving a test SMS results in a Twilio message record.
- [ ] The agent trace and approval history are visible.
- [ ] No secrets, real customer data, or local database are in the public repository.
