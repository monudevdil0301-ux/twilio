# BIZORA AI — Voice-first Small Business Assistant (v1.0.0)

BIZORA is a focused hackathon-ready assistant for small-business owners. It combines a simple business dashboard, multilingual chat/voice input, Twilio inbound calling, a three-stage business workflow, and human approval for sensitive actions.

## Included capabilities

- **Business dashboard:** revenue, outstanding invoices, customers, tasks, recent activity, approvals and the latest agent trace.
- **Three-stage workflow:** Business Manager classifies the request; Business Operations runs database-backed operations; Verification Agent checks persisted state and approval gating. Each run is recorded.
- **Business queries:** paid revenue, outstanding invoices and customer list.
- **Low-risk action:** create a task.
- **Approval-gated actions:** create an invoice, mark a demo-ledger invoice paid, and send a payment reminder.
- **Real SMS option:** after owner approval, a configured Twilio SMS integration sends the reminder. Without credentials or a valid destination, BIZORA does not claim the message was sent.
- **Inbound Twilio voice:** language selection and turn-based speech gathering for English, Hindi, Bengali, Tamil, Telugu, Marathi, Gujarati and Punjabi.
- **Dashboard chat:** typed requests and browser speech recognition where supported.
- **Customer records:** list and add customers through the API.
- **Basic deployment options:** local Python run or Docker.

## Run locally (Windows PowerShell)

Requires Python 3.10 or newer.

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`. Health check: `http://127.0.0.1:8000/health`.

## Environment configuration

Edit `.env` as required:

```env
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_PHONE_NUMBER=
BIZORA_ENV=development
BIZORA_PUBLIC_URL=
BIZORA_DASHBOARD_USER=owner
BIZORA_DASHBOARD_PASSWORD=
# BIZORA_DB=./bizora.db
```

- OpenAI is optional. It improves general Q&A and translation. Without it, supported deterministic commands still work; full multilingual translation is not guaranteed.
- To receive calls, configure a Twilio Voice-capable number's incoming webhook as `https://YOUR_PUBLIC_HOST/twilio/voice` with HTTP POST. The app must be reachable through HTTPS (deployed host or secure tunnel).
- For SMS reminders, configure `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and an SMS-capable `TWILIO_PHONE_NUMBER`. Customer numbers should be E.164, such as `+919876543210`.
- For production, set `BIZORA_ENV=production`, a strong unique dashboard password, `BIZORA_PUBLIC_URL` to the exact public HTTPS base URL, and the Twilio auth token. Dashboard and `/api/*` requests use HTTP Basic authentication; Twilio callbacks are signature-validated.
- Keep `.env` private. Never commit credentials or real customer data to a public repository.

## Demo sequence

1. Ask: `What is my revenue?`
2. Ask: `Who has pending payments?`
3. Ask: `Add task: call Meera tomorrow.`
4. Ask: `Create invoice for Meera Patel for 1500.` Approve it in the Approval Centre.
5. Ask: `Mark Meera Patel paid.` Review and approve. This updates only the demo ledger; it does not verify or transfer money.
6. Ask: `Send payment reminder to Meera Patel.` Review and approve. A real SMS is attempted only if Twilio is configured.
7. Show the three-agent trace, approval history and activity feed.

## Tests

```powershell
python -m unittest discover -s tests -v
```

## Docker

```bash
docker build -t bizora-ai .
docker run --env-file .env -p 8000:8000 -v bizora-data:/app/data bizora-ai
```

Set `BIZORA_DB=/app/data/bizora.db` in `.env` when using the provided persistent volume.

## API

- `GET /health`
- `GET /api/overview`
- `POST /api/assistant` — JSON `{ "message": "...", "language": "en" }`
- `GET /api/customers`
- `POST /api/customers` — JSON `{ "name": "...", "phone": "+91...", "email": "..." }`
- `POST /api/tasks` — JSON `{ "title": "...", "due_date": "YYYY-MM-DD" }`
- `POST /api/tasks/{id}/complete`
- `GET /api/approvals`
- `POST /api/approvals/{id}/decide` — JSON `{ "decision": "approve" }` or `{ "decision": "reject" }`
- `GET /api/agents/runs`
- Twilio webhooks: `POST /twilio/voice`, `/twilio/language`, `/twilio/process`

## Important limitations — read before public deployment

- This is a single-workspace hackathon prototype using SQLite and seeded example records. It is not a multi-tenant production SaaS system.
- Production mode adds dashboard/API Basic authentication and Twilio signature verification, but does not replace a full security review, HTTPS reverse-proxy hardening, rate limiting, backup/restore, monitoring, secret management or role-based access control.
- The initial owner approval UI is in the web dashboard. Phone calls can create pending approval requests, but the caller cannot approve them by voice in this build.
- The voice flow uses TwiML speech gathering (turn-based), not full-duplex streaming or ConversationRelay. Twilio speech recognition and text-to-speech quality vary by locale and account configuration.
- Translation for every selected language depends on a configured compatible OpenAI API key/model. Without it, the no-key fallback is limited; the UI language selector alone does not guarantee fluent translation.
- Marking an invoice paid changes only the local demo ledger. It does not connect to a bank, UPI provider or payment gateway.
- Invoice records are simple business ledger entries, not GST-compliant tax invoices or accounting integrations.
- SMS provider acceptance is not proof of delivery or that the recipient read the message. Check the Twilio message status in the provider console.
- The three agents are transparent orchestrated software stages sharing state and tools, not three separately hosted autonomous LLMs.
- Seeded sample customers and invoices are fictional. Replace them before a controlled demonstration with real test data.

## License

MIT. See `LICENSE`.

## Live demo deployment

A Render Blueprint is provided in `render.yaml`. Follow `docs/DEPLOYMENT_CHECKLIST.md` to deploy with a persistent SQLite disk, configure the public HTTPS URL, secure environment variables, and connect Twilio Voice/SMS. The hosting disk may incur charges. Run `python scripts/smoke_test.py https://YOUR_PUBLIC_HOST --user owner --password YOUR_PASSWORD` after deployment. Use `docs/DEMO_SCRIPT.md` as the judging-video run sheet.
