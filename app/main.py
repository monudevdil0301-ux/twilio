import os, json, re, sqlite3
from datetime import datetime, date
from pathlib import Path
from contextlib import contextmanager
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Form
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from twilio.twiml.voice_response import VoiceResponse, Gather

load_dotenv()
BASE = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("BIZORA_DB", BASE.parent / "bizora.db"))
app = FastAPI(title="BIZORA AI", version="1.0.0")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

# Production guardrails: HTTP Basic protects the owner dashboard/API; Twilio
# callbacks are authenticated separately with Twilio's request signature.
_LOGIN_FAILURES = {}
@app.middleware("http")
async def security_middleware(request: Request, call_next):
    path = request.url.path
    production = os.getenv("BIZORA_ENV", "development").lower() == "production"

    if production and path.startswith("/twilio/"):
        sid = os.getenv("TWILIO_AUTH_TOKEN")
        public_base = os.getenv("BIZORA_PUBLIC_URL", "").rstrip("/")
        signature = request.headers.get("X-Twilio-Signature", "")
        if not sid or not public_base or not signature:
            return JSONResponse({"error": "Twilio webhook verification is not configured."}, status_code=403)
        try:
            from twilio.request_validator import RequestValidator
            form = await request.form()
            signed_url = public_base + path
            if request.url.query:
                signed_url += "?" + request.url.query
            valid = RequestValidator(sid).validate(signed_url, dict(form), signature)
        except Exception:
            valid = False
        if not valid:
            return JSONResponse({"error": "Invalid Twilio webhook signature."}, status_code=403)

    protected = path == "/" or path.startswith("/api/")
    if production and protected:
        username = os.getenv("BIZORA_DASHBOARD_USER", "")
        password = os.getenv("BIZORA_DASHBOARD_PASSWORD", "")
        auth = request.headers.get("Authorization", "")
        supplied_user = supplied_pass = ""
        if auth.startswith("Basic "):
            try:
                import base64
                decoded = base64.b64decode(auth[6:], validate=True).decode("utf-8")
                supplied_user, supplied_pass = decoded.split(":", 1)
            except Exception:
                pass
        import hmac
        valid = bool(username and password and hmac.compare_digest(supplied_user, username)
                     and hmac.compare_digest(supplied_pass, password))
        if not valid:
            return Response("Authentication required", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="BIZORA Owner Dashboard"'})
    return await call_next(request)

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS customers(
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
          phone TEXT DEFAULT '', email TEXT DEFAULT '', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tasks(
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
          due_date TEXT DEFAULT '', status TEXT DEFAULT 'pending',
          created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS invoices(
          id INTEGER PRIMARY KEY AUTOINCREMENT, customer_name TEXT NOT NULL,
          amount REAL NOT NULL, status TEXT DEFAULT 'unpaid',
          created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS activity(
          id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL,
          kind TEXT DEFAULT 'info', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS approvals(
          id INTEGER PRIMARY KEY AUTOINCREMENT, action_type TEXT NOT NULL,
          payload TEXT NOT NULL, description TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL,
          decided_at TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS agent_runs(
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_request TEXT NOT NULL,
          result TEXT NOT NULL, trace TEXT NOT NULL, created_at TEXT NOT NULL);
        """)
        count = con.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        if count == 0:
            now = datetime.now().isoformat(timespec="minutes")
            con.executemany("INSERT INTO customers(name,phone,email,created_at) VALUES(?,?,?,?)", [
                ("Aarav Sharma", "+91 98765 43210", "aarav@example.com", now),
                ("Meera Patel", "+91 98765 12345", "meera@example.com", now),
                ("Kabir Singh", "+91 98111 22334", "kabir@example.com", now)])
            con.executemany("INSERT INTO invoices(customer_name,amount,status,created_at) VALUES(?,?,?,?)", [
                ("Aarav Sharma", 4500, "paid", now),
                ("Meera Patel", 2800, "unpaid", now),
                ("Kabir Singh", 7200, "unpaid", now)])
            con.executemany("INSERT INTO tasks(title,due_date,status,created_at) VALUES(?,?,?,?)", [
                ("Follow up with Meera about invoice", date.today().isoformat(), "pending", now),
                ("Confirm Kabir's order", date.today().isoformat(), "pending", now)])
            con.execute("INSERT INTO activity(message,kind,created_at) VALUES(?,?,?)",
                        ("BIZORA workspace initialized with sample records.", "success", now))

init_db()

def log(message, kind="info"):
    with db() as con:
        con.execute("INSERT INTO activity(message,kind,created_at) VALUES(?,?,?)",
                    (message, kind, datetime.now().isoformat(timespec="minutes")))

def stats():
    with db() as con:
        revenue = con.execute("SELECT COALESCE(SUM(amount),0) FROM invoices WHERE status='paid'").fetchone()[0]
        outstanding = con.execute("SELECT COALESCE(SUM(amount),0) FROM invoices WHERE status='unpaid'").fetchone()[0]
        customers = con.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        pending = con.execute("SELECT COUNT(*) FROM tasks WHERE status='pending'").fetchone()[0]
        return {"revenue": revenue, "outstanding": outstanding, "customers": customers, "pending_tasks": pending}

def _integration_status():
    public_url = os.getenv("BIZORA_PUBLIC_URL", "").rstrip("/")
    twilio_sid = bool(os.getenv("TWILIO_ACCOUNT_SID"))
    twilio_token = bool(os.getenv("TWILIO_AUTH_TOKEN"))
    twilio_phone = bool(os.getenv("TWILIO_PHONE_NUMBER"))
    return {
        "env": os.getenv("BIZORA_ENV", "development").lower(),
        "public_url": public_url,
        "voice_webhook_url": f"{public_url}/twilio/voice" if public_url else "/twilio/voice",
        "twilio_sms_ready": twilio_sid and twilio_token and twilio_phone,
        "twilio_webhook_security_ready": twilio_token and bool(public_url),
        "openai_ready": bool(os.getenv("OPENAI_API_KEY")),
    }

def _match_customer(text, rows, name_key="name"):
    """Match a customer by full name, or unambiguously by first/last name."""
    low = (text or "").lower()
    exact = next((r for r in rows if r[name_key].lower() in low), None)
    if exact:
        return exact
    matches = []
    for r in rows:
        parts = [p for p in r[name_key].lower().split() if len(p) >= 3]
        if any(re.search(rf"\b{re.escape(p)}\b", low) for p in parts):
            matches.append(r)
    return matches[0] if len(matches) == 1 else None

def business_context():
    with db() as con:
        invoices = [dict(r) for r in con.execute("SELECT * FROM invoices ORDER BY id DESC LIMIT 10")]
        tasks = [dict(r) for r in con.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 10")]
        customers = [dict(r) for r in con.execute("SELECT * FROM customers ORDER BY id DESC LIMIT 10")]
    return {"summary": stats(), "invoices": invoices, "tasks": tasks, "customers": customers}

LANGUAGES = {
    "en": ("English", "en-IN"), "hi": ("हिन्दी", "hi-IN"),
    "bn": ("বাংলা", "bn-IN"), "ta": ("தமிழ்", "ta-IN"),
    "te": ("తెలుగు", "te-IN"), "mr": ("मराठी", "mr-IN"),
    "gu": ("ગુજરાતી", "gu-IN"), "pa": ("ਪੰਜਾਬੀ", "pa-IN"),
    "kn": ("ಕನ್ನಡ", "kn-IN"), "ml": ("മലയാളം", "ml-IN"),
    "ur": ("اردو", "ur-IN"), "es": ("Español", "es-ES"),
    "fr": ("Français", "fr-FR"), "de": ("Deutsch", "de-DE"),
    "pt": ("Português", "pt-BR"), "ar": ("العربية", "ar-SA")
}


def localize(text, language):
    """Translate assistant output when an LLM key is configured; preserve safe factual content."""
    if language == "en" or not text:
        return text
    language_name = LANGUAGES.get(language, LANGUAGES["en"])[0]
    if os.getenv("OPENAI_API_KEY"):
        try:
            from openai import OpenAI
            client = OpenAI()
            result = client.chat.completions.create(
                model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                messages=[
                    {"role": "system", "content": f"Translate the following business assistant response into {language_name}. Keep customer names, dates, IDs and currency amounts unchanged. Return only the translation; do not add facts."},
                    {"role": "user", "content": text}
                ], temperature=0.1
            )
            return result.choices[0].message.content.strip()
        except Exception as e:
            print("Translation error:", repr(e))
    # Useful no-key fallback for Hindi; other languages require the configured language model.
    if language == "hi":
        replacements = [
            ("Your recorded paid revenue is", "आपकी दर्ज की गई प्राप्त आय है"),
            ("Outstanding invoices total", "बकाया इनवॉइस की कुल राशि है"),
            ("Here are the unpaid invoices:", "ये बकाया इनवॉइस हैं:"),
            ("There are no unpaid invoices in your records.", "आपके रिकॉर्ड में कोई बकाया इनवॉइस नहीं है।"),
            ("Done. I added the task:", "हो गया। मैंने यह काम जोड़ दिया है:"),
            ("It is marked pending for today.", "इसे आज के लिए लंबित रखा गया है।"),
            ("I couldn't identify an unpaid invoice and customer name. No records were changed.", "मैं बकाया इनवॉइस और ग्राहक की पहचान नहीं कर पाया। कोई रिकॉर्ड नहीं बदला गया।"),
            ("I didn't catch that. Please say your request again.", "मुझे आपकी बात समझ नहीं आई। कृपया दोबारा बताएं।"),
            ("I couldn't match that request to one unpaid invoice. No records were changed. Please include the customer's full name.", "मैं इस अनुरोध को किसी बकाया इनवॉइस से जोड़ नहीं पाया। कोई रिकॉर्ड नहीं बदला गया। कृपया ग्राहक का पूरा नाम बताएं।"),
            ("I couldn't identify the customer. Please include the customer's full name. No message was sent.", "मैं ग्राहक की पहचान नहीं कर पाया। कृपया ग्राहक का नाम बताएं। कोई संदेश नहीं भेजा गया।"),
            ("I can help with revenue, outstanding invoices, customer lists and task reminders.", "मैं आय, बकाया इनवॉइस, ग्राहक सूची और टास्क रिमाइंडर में मदद कर सकता हूँ।"),
            ("I haven't changed any records for this request.", "मैंने इस अनुरोध के लिए कोई रिकॉर्ड नहीं बदला है।"),
        ]
        for old, new in replacements:
            text = text.replace(old, new)
        return text
    return text + f" (For {language_name} responses, add OPENAI_API_KEY to the .env file.)"


def run_command(text, language="en"):
    """Safe starter command router. It only changes local demo data."""
    language = language if language in LANGUAGES else "en"
    q = (text or "").strip()
    low = q.lower()
    if not q:
        return localize("I didn't catch that. Please say your request again.", language), None

    if any(x in low for x in ["revenue", "sales", "earned", "income", "कमाई", "आय", "बिक्री", "रेवेन्यू"]):
        s = stats()
        return localize((f"Your recorded paid revenue is ₹{s['revenue']:,.0f}. "
                f"Outstanding invoices total ₹{s['outstanding']:,.0f}."), language), None

    if any(x in low for x in ["pending payment", "unpaid", "who hasn't paid", "who has not paid", "बकाया", "किसने भुगतान नहीं", "पेमेंट बाकी"]):
        with db() as con:
            rows = con.execute("SELECT customer_name,amount FROM invoices WHERE status='unpaid'").fetchall()
        if not rows:
            return localize("There are no unpaid invoices in your records.", language), None
        detail = ", ".join(f"{r['customer_name']} owes ₹{r['amount']:,.0f}" for r in rows)
        return localize("Here are the unpaid invoices: " + detail + ".", language), None

    if ("customer" in low or "ग्राहक" in low) and any(x in low for x in ["how many", "total", "count", "list", "कितने", "सूची", "लिस्ट"]):
        with db() as con:
            rows = con.execute("SELECT name,phone FROM customers ORDER BY name").fetchall()
        return localize(f"You have {len(rows)} customers: " + "; ".join(f"{r['name']} ({r['phone'] or 'no phone'})" for r in rows) + ".", language), None

    if any(x in low for x in ["add task", "create task", "remind me", "follow up", "काम जोड़", "टास्क जोड़", "याद दिला"]):
        title = re.sub(r"^(please\s+)?(add|create)\s+(a\s+)?task\s*", "", q, flags=re.I).strip(" .")
        title = re.sub(r"^(कृपया\s*)?(काम जोड़ें|टास्क जोड़ें|काम जोड़|टास्क जोड़)\s*[:：-]?\s*", "", title).strip()
        if not title:
            title = q
        with db() as con:
            cur = con.execute("INSERT INTO tasks(title,due_date,status,created_at) VALUES(?,?,?,?)",
                              (title[:180], date.today().isoformat(), "pending", datetime.now().isoformat(timespec="minutes")))
            task_id = cur.lastrowid
        log(f"Created task: {title[:100]}", "success")
        return localize(f"Done. I added the task: {title}. It is marked pending for today.", language), {"type":"task_created","id":task_id}

    if "mark" in low and ("paid" in low or "payment" in low):
        with db() as con:
            rows = con.execute("SELECT id,customer_name FROM invoices WHERE status='unpaid'").fetchall()
            match = next((r for r in rows if r["customer_name"].lower() in low), None)
            if match:
                con.execute("UPDATE invoices SET status='paid' WHERE id=?", (match["id"],))
                log(f"Marked invoice for {match['customer_name']} as paid.", "success")
                return localize(f"Marked {match['customer_name']}'s invoice as paid in the demo records.", language), {"type":"invoice_updated","id":match["id"]}
        return localize("I couldn't identify an unpaid invoice and customer name. No records were changed.", language), None

    if os.getenv("OPENAI_API_KEY"):
        try:
            from openai import OpenAI
            client = OpenAI()
            context = business_context()
            response = client.chat.completions.create(
                model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                messages=[
                    {"role":"system","content":(
                        f"You are BIZORA, a concise and careful AI assistant for a small business. Reply in {LANGUAGES[language][0]}. "
                        "Use only the supplied business data. Never claim to have sent messages, "
                        "made payments, contacted people, or changed records unless a tool actually did it. "
                        "If an action is unsupported, explain that and offer the next safe step. "
                        "Business data: " + json.dumps(context, default=str)
                    )},
                    {"role":"user","content":q}
                ],
                temperature=0.2
            )
            return response.choices[0].message.content.strip(), None
        except Exception as e:
            print("OpenAI error:", repr(e))
    return localize(("I can help with revenue, outstanding invoices, customer lists and task reminders. "
            "For example, ask 'What is my revenue?' or 'Add task: call Meera tomorrow'. "
            "I haven't changed any records for this request."), language), None


def queue_approval(action_type, payload, description):
    with db() as con:
        cur = con.execute(
            "INSERT INTO approvals(action_type,payload,description,status,created_at) VALUES(?,?,?,'pending',?)",
            (action_type, json.dumps(payload, ensure_ascii=False), description, datetime.now().isoformat(timespec="minutes")))
        approval_id = cur.lastrowid
    log(f"Approval requested: {description}", "warning")
    return approval_id


def manager_agent(request_text, language):
    """Agent 1: classify intent and delegate to a narrow business operation."""
    low = request_text.lower()
    if any(k in low for k in ["revenue", "sales", "earned", "income", "कमाई", "आय", "बिक्री"]):
        return "read_finance"
    if any(k in low for k in ["unpaid", "pending payment", "बकाया", "पेमेंट बाकी", "किसने भुगतान नहीं"]):
        return "read_unpaid"
    if any(k in low for k in ["add task", "create task", "remind me", "follow up", "काम जोड़", "टास्क जोड़", "याद दिला"]):
        return "create_task"
    if "mark" in low and ("paid" in low or "payment" in low or "भुगतान" in low):
        return "mark_paid"
    if any(k in low for k in ["send reminder", "payment reminder", "message customer", "whatsapp", "text customer", "भेजो", "मैसेज", "रिमाइंडर"]):
        return "send_reminder"
    if any(k in low for k in ["create invoice", "make invoice", "invoice for", "बिल बनाओ", "इनवॉइस बनाओ"]):
        return "create_invoice"
    if ("customer" in low or "ग्राहक" in low) and any(x in low for x in ["how many", "total", "count", "list", "कितने", "सूची", "लिस्ट"]):
        return "list_customers"
    return "general"


def operations_agent(intent, request_text, language):
    """Agent 2: execute read-only or low-risk tasks; stage sensitive actions for approval."""
    low = request_text.lower()
    if intent in ("read_finance", "read_unpaid", "list_customers", "general"):
        return run_command(request_text, language)
    if intent == "create_task":
        return run_command(request_text, language)
    if intent == "mark_paid":
        with db() as con:
            unpaid = [dict(r) for r in con.execute("SELECT id,customer_name,amount FROM invoices WHERE status='unpaid'")]
        invoice = _match_customer(request_text, unpaid, name_key="customer_name")
        if not invoice:
            return localize("I couldn't match that request to one unpaid invoice. No records were changed. Please include the customer's full name.", language), None
        approval_id = queue_approval("mark_invoice_paid", invoice, f"Mark {invoice['customer_name']}'s invoice of ₹{invoice['amount']:,.2f} as paid")
        return localize(f"I found {invoice['customer_name']}'s unpaid invoice for ₹{invoice['amount']:,.2f}. It has not been changed. Approve request #{approval_id} to update the demo ledger.", language), {"type":"approval_created","id":approval_id}
    if intent == "send_reminder":
        with db() as con:
            customers = [dict(c) for c in con.execute("SELECT id,name,phone FROM customers")]
        customer = _match_customer(request_text, customers)
        if not customer:
            return localize("I couldn't identify the customer. Please include the customer's full name. No message was sent.", language), None
        message = f"Hello {customer['name']}, this is a friendly reminder about your pending payment. Please contact the business if you have already paid."
        approval_id = queue_approval("customer_reminder", {"customer_id":customer["id"], "customer_name":customer["name"], "phone":customer["phone"], "message":message}, f"Send payment reminder to {customer['name']} ({customer['phone'] or 'no phone on file'})")
        return localize(f"I've prepared a payment reminder for {customer['name']}. It has NOT been sent. Approval #{approval_id} is waiting for your review.", language), {"type":"approval_created","id":approval_id}
    if intent == "create_invoice":
        amount_match = re.search(r"(?:₹|rs\.?\s*)?([0-9][0-9,]*(?:\.[0-9]{1,2})?)", request_text, re.I)
        amount = float(amount_match.group(1).replace(",", "")) if amount_match else None
        with db() as con:
            customers = [dict(c) for c in con.execute("SELECT id,name FROM customers")]
        customer = _match_customer(request_text, customers)
        if not amount or amount <= 0 or not customer:
            return localize("To prepare an invoice, include a known customer's full name and an amount, for example: Create invoice for Meera Patel for ₹1500. No invoice was created.", language), None
        approval_id = queue_approval("create_invoice", {"customer_name":customer["name"], "amount":amount}, f"Create unpaid invoice for {customer['name']} — ₹{amount:,.2f}")
        return localize(f"I prepared an invoice draft for {customer['name']} for ₹{amount:,.2f}. It is not yet in the invoice ledger. Approve request #{approval_id} to create it.", language), {"type":"approval_created","id":approval_id}
    return run_command(request_text, language)


def verification_agent(request_text, result, action, intent):
    """Agent 3: verify the resulting state and enforce truthful action claims."""
    checks = []
    if action and action.get("type") == "approval_created":
        with db() as con:
            row = con.execute("SELECT status FROM approvals WHERE id=?", (action["id"],)).fetchone()
        ok = bool(row and row["status"] == "pending")
        checks.append({"check":"Approval persisted before action", "passed":ok})
    elif intent == "create_task" and action and action.get("type") == "task_created":
        with db() as con:
            row = con.execute("SELECT id FROM tasks WHERE id=?", (action["id"],)).fetchone()
        checks.append({"check":"Task exists in database", "passed":bool(row)})
    else:
        checks.append({"check":"No unsupported external action claimed", "passed":not any(x in result.lower() for x in ["message sent", "payment transferred", "whatsapp sent"])})
    passed = all(c["passed"] for c in checks)
    return checks, passed


def autonomous_business_run(text, language="en"):
    """Three-agent, tool-backed workflow: Manager -> Operations -> Verification."""
    request_text = (text or "").strip()
    intent = manager_agent(request_text, language)
    trace = [{"agent":"Business Manager", "status":"completed", "detail":f"Classified request as {intent} and delegated it to Business Operations."}]
    result, action = operations_agent(intent, request_text, language)
    trace.append({"agent":"Business Operations", "status":"completed" if result else "needs_input", "detail":"Used the database-backed business tools; sensitive writes were staged for owner approval."})
    checks, passed = verification_agent(request_text, result, action, intent)
    trace.append({"agent":"Verification Agent", "status":"passed" if passed else "blocked", "detail":"; ".join(c["check"] + (" ✓" if c["passed"] else " ✗") for c in checks)})
    if not passed:
        result = "I couldn't verify that operation, so I stopped without claiming success. Please review the activity log."
        action = None
    with db() as con:
        con.execute("INSERT INTO agent_runs(user_request,result,trace,created_at) VALUES(?,?,?,?)",
                    (request_text[:500], result[:2000], json.dumps(trace, ensure_ascii=False), datetime.now().isoformat(timespec="minutes")))
    return result, action, trace


@app.get("/", response_class=HTMLResponse)
async def home():
    return (BASE / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/api/overview")
async def overview():
    with db() as con:
        recent = [dict(r) for r in con.execute("SELECT * FROM activity ORDER BY id DESC LIMIT 8")]
        tasks = [dict(r) for r in con.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 8")]
        invoices = [dict(r) for r in con.execute("SELECT * FROM invoices ORDER BY id DESC LIMIT 8")]
        customers = [dict(r) for r in con.execute("SELECT * FROM customers ORDER BY id DESC LIMIT 8")]
        latest_run = con.execute("SELECT * FROM agent_runs ORDER BY id DESC LIMIT 1").fetchone()
    run = dict(latest_run) if latest_run else None
    if run: run["trace"] = json.loads(run["trace"])
    return {"stats":stats(), "activity":recent, "tasks":tasks, "invoices":invoices, "customers":customers, "latest_agent_run":run, "integrations":_integration_status()}

@app.get("/api/status")
async def integration_status():
    return _integration_status()

@app.post("/api/assistant")
async def assistant(request: Request):
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"error":"Request body must be valid JSON."}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"error":"Request body must be a JSON object."}, status_code=400)
    message = str(payload.get("message", "")).strip()
    if not message:
        return JSONResponse({"error":"Please enter a message."}, status_code=400)
    if len(message) > 1000:
        return JSONResponse({"error":"Message is too long. Limit: 1000 characters."}, status_code=413)
    language = payload.get("language", "en")
    answer, action, trace = autonomous_business_run(message, language)
    log("Autonomous workflow handled: " + str(payload.get("message",""))[:120], "info")
    return {"answer":answer, "action":action, "agents":trace}

@app.post("/api/tasks")
async def create_task(request: Request):
    payload = await request.json()
    title = str(payload.get("title","")).strip()
    if not title: return JSONResponse({"error":"Task title is required"}, status_code=400)
    due = str(payload.get("due_date") or date.today().isoformat())
    try:
        date.fromisoformat(due)
    except ValueError:
        return JSONResponse({"error":"due_date must use YYYY-MM-DD format."}, status_code=400)
    with db() as con:
        cur = con.execute("INSERT INTO tasks(title,due_date,status,created_at) VALUES(?,?,?,?)",
                          (title[:180], due, "pending", datetime.now().isoformat(timespec="minutes")))
    log(f"Task created: {title}", "success")
    return {"id":cur.lastrowid, "title":title, "due_date":due, "status":"pending"}

@app.post("/api/tasks/{task_id}/complete")
async def complete_task(task_id: int):
    with db() as con:
        cur = con.execute("UPDATE tasks SET status='completed' WHERE id=?", (task_id,))
        if cur.rowcount == 0: return JSONResponse({"error":"Task not found"}, status_code=404)
    log(f"Task #{task_id} completed.", "success")
    return {"ok":True}


@app.get("/api/customers")
async def list_customers():
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM customers ORDER BY name")]
    return {"customers": rows}

@app.post("/api/customers")
async def add_customer(request: Request):
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"error":"Request body must be valid JSON."}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"error":"Request body must be a JSON object."}, status_code=400)
    name = str(payload.get("name", "")).strip()
    phone = str(payload.get("phone", "")).strip()
    email = str(payload.get("email", "")).strip()
    if not name:
        return JSONResponse({"error":"Customer name is required."}, status_code=400)
    if len(name) > 120 or len(phone) > 30 or len(email) > 160:
        return JSONResponse({"error":"Customer details exceed the allowed length."}, status_code=400)
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return JSONResponse({"error":"Enter a valid email address."}, status_code=400)
    with db() as con:
        cur = con.execute("INSERT INTO customers(name,phone,email,created_at) VALUES(?,?,?,?)",
                          (name, phone, email, datetime.now().isoformat(timespec="minutes")))
        customer_id = cur.lastrowid
    log(f"Customer added: {name}", "success")
    return {"id": customer_id, "name": name, "phone": phone, "email": email}

@app.get("/api/approvals")
async def list_approvals():
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM approvals ORDER BY id DESC LIMIT 30")]
    for row in rows:
        row["payload"] = json.loads(row["payload"])
    return {"approvals":rows}

@app.post("/api/approvals/{approval_id}/decide")
async def decide_approval(approval_id: int, request: Request):
    payload = await request.json()
    decision = payload.get("decision")
    if decision not in ("approve", "reject"):
        return JSONResponse({"error":"decision must be approve or reject"}, status_code=400)
    with db() as con:
        row = con.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
        if not row: return JSONResponse({"error":"Approval not found"}, status_code=404)
        if row["status"] != "pending": return JSONResponse({"error":"This request has already been decided"}, status_code=409)
        data = json.loads(row["payload"])
        if decision == "approve":
            if row["action_type"] == "create_invoice":
                con.execute("INSERT INTO invoices(customer_name,amount,status,created_at) VALUES(?,?,?,?)",
                            (data["customer_name"], data["amount"], "unpaid", datetime.now().isoformat(timespec="minutes")))
                message = f"Approved: invoice for {data['customer_name']} — ₹{data['amount']:,.2f} added as unpaid."
            elif row["action_type"] == "customer_reminder":
                sid, token, from_number = os.getenv("TWILIO_ACCOUNT_SID"), os.getenv("TWILIO_AUTH_TOKEN"), os.getenv("TWILIO_PHONE_NUMBER")
                phone = re.sub(r"\s+", "", str(data.get("phone") or "").strip())
                if not (sid and token and from_number and phone):
                    return JSONResponse({"error":"Reminder is approved but cannot be sent: configure TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER and a customer phone number first. No message was sent."}, status_code=409)
                try:
                    from twilio.rest import Client
                    sent = Client(sid, token).messages.create(body=data["message"], from_=from_number, to=phone)
                    message = f"Reminder sent to {data['customer_name']} via Twilio SMS. Message SID: {sent.sid}. Delivery status: {sent.status}."
                except Exception as exc:
                    return JSONResponse({"error":f"Twilio could not send the reminder. The approval remains pending. Provider error: {str(exc)[:240]}"}, status_code=502)
            elif row["action_type"] == "mark_invoice_paid":
                cur = con.execute("UPDATE invoices SET status='paid' WHERE id=? AND status='unpaid'", (data["id"],))
                if cur.rowcount != 1:
                    return JSONResponse({"error":"Invoice was already changed or could not be verified. No update was made."}, status_code=409)
                message = f"Approved: {data['customer_name']}'s invoice marked as paid in the demo ledger (this does not move money)."
            else:
                return JSONResponse({"error":"Unsupported approval type"}, status_code=400)
            status = "approved"
        else:
            message = f"Rejected: {row['description']}"
            status = "rejected"
        con.execute("UPDATE approvals SET status=?,decided_at=? WHERE id=?",
                    (status, datetime.now().isoformat(timespec="minutes"), approval_id))
    log(message, "success" if decision == "approve" else "warning")
    return {"ok":True,"status":status,"message":message}

@app.get("/api/agents/runs")
async def agent_runs():
    with db() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM agent_runs ORDER BY id DESC LIMIT 12")]
    for row in rows:
        row["trace"] = json.loads(row["trace"])
    return {"runs":rows}

@app.post("/twilio/voice")
async def twilio_voice():
    vr = VoiceResponse()
    vr.say("Welcome to Bizora. For English, press 1. Hindi ke liye 2 dabayein. For Bengali press 3. Tamil press 4. Telugu press 5. Marathi press 6. Gujarati press 7. Punjabi press 8.", language="en-IN")
    gather = Gather(num_digits=1, action="/twilio/language", method="POST", timeout=8)
    vr.append(gather)
    vr.say("No language was selected. Please call again. Goodbye.", language="en-IN")
    return Response(str(vr), media_type="application/xml")

@app.post("/twilio/language")
async def twilio_language(Digits: str = Form(default="1"), CallSid: str = Form(default="")):
    digit_map = {"1":"en", "2":"hi", "3":"bn", "4":"ta", "5":"te", "6":"mr", "7":"gu", "8":"pa"}
    language = digit_map.get(Digits, "en")
    locale = LANGUAGES[language][1]
    with db() as con:
        con.execute("CREATE TABLE IF NOT EXISTS call_sessions(call_sid TEXT PRIMARY KEY, language TEXT NOT NULL)")
        con.execute("INSERT OR REPLACE INTO call_sessions(call_sid,language) VALUES(?,?)", (CallSid, language))
    vr = VoiceResponse()
    gather = Gather(input="speech", action="/twilio/process", method="POST", speech_timeout="auto", language=locale)
    greeting = {
        "en": "Hello, this is Bizora, your business assistant. How can I help you today?",
        "hi": "नमस्ते, मैं बिज़ोरा हूँ, आपका बिज़नेस असिस्टेंट। मैं आपकी क्या मदद कर सकता हूँ?",
        "bn": "নমস্কার, আমি বিজোরা, আপনার বিজনেস অ্যাসিস্ট্যান্ট। আজ আমি কীভাবে সাহায্য করতে পারি?",
        "ta": "வணக்கம், நான் பிசோரா, உங்கள் வணிக உதவியாளர். இன்று நான் எப்படி உதவலாம்?",
        "te": "నమస్కారం, నేను బిజోరా, మీ బిజినెస్ అసిస్టెంట్. ఈరోజు నేను మీకు ఎలా సహాయం చేయగలను?",
        "mr": "नमस्कार, मी बिझोरा, तुमचा बिझनेस असिस्टंट. आज मी तुम्हाला कशी मदत करू शकतो?",
        "gu": "નમસ્તે, હું બિઝોરા છું, તમારો બિઝનેસ આસિસ્ટન્ટ. આજે હું તમને કેવી રીતે મદદ કરી શકું?",
        "pa": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਮੈਂ ਬਿਜ਼ੋਰਾ ਹਾਂ, ਤੁਹਾਡਾ ਬਿਜ਼ਨੈੱਸ ਅਸਿਸਟੈਂਟ। ਅੱਜ ਮੈਂ ਤੁਹਾਡੀ ਕੀ ਮਦਦ ਕਰ ਸਕਦਾ ਹਾਂ?",
    }.get(language, "Hello, this is Bizora. How can I help you today?")
    gather.say(greeting, language=locale)
    vr.append(gather)
    vr.say("I did not hear anything. Goodbye.", language=locale)
    return Response(str(vr), media_type="application/xml")

@app.post("/twilio/process")
async def twilio_process(SpeechResult: str = Form(default=""), CallSid: str = Form(default="")):
    with db() as con:
        con.execute("CREATE TABLE IF NOT EXISTS call_sessions(call_sid TEXT PRIMARY KEY, language TEXT NOT NULL)")
        row = con.execute("SELECT language FROM call_sessions WHERE call_sid=?", (CallSid,)).fetchone()
    language = row["language"] if row else "en"
    if not SpeechResult.strip():
        answer = "I did not catch that. Please try again." if language == "en" else "मुझे आपकी बात समझ नहीं आई। कृपया दोबारा बोलें।"
    else:
        answer, _, trace = autonomous_business_run(SpeechResult, language)
        log(f"Phone call ({language}) request: {SpeechResult[:100]}", "info")
    locale = LANGUAGES.get(language, LANGUAGES["en"])[1]
    vr = VoiceResponse()
    vr.say(answer, language=locale)
    gather = Gather(input="speech", action="/twilio/process", method="POST", speech_timeout="auto", language=locale)
    prompt = "Anything else I can help you with?" if language == "en" else "क्या मैं आपकी और मदद कर सकता हूँ?"
    gather.say(prompt, language=locale)
    vr.append(gather)
    vr.say("Thank you for calling Bizora. Goodbye.", language=locale)
    return Response(str(vr), media_type="application/xml")

@app.get("/health")
async def health():
    return {"status":"ok","app":"BIZORA AI","version":"1.0.0"}
