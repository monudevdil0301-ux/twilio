import os
import tempfile
import unittest
from pathlib import Path

TEMP = tempfile.TemporaryDirectory()
os.environ['BIZORA_DB'] = str(Path(TEMP.name) / 'test.db')
import sys
# Twilio SDK is an install-time dependency; lightweight test doubles keep unit tests offline.
try:
    import twilio  # noqa: F401
except ImportError:
    import types
    twilio = types.ModuleType('twilio'); twiml = types.ModuleType('twilio.twiml'); voice = types.ModuleType('twilio.twiml.voice_response')
    class _Gather:
        def __init__(self, **kwargs): pass
        def say(self, *args, **kwargs): pass
    class _VoiceResponse:
        def say(self, *args, **kwargs): pass
        def append(self, *args, **kwargs): pass
        def redirect(self, *args, **kwargs): pass
        def __str__(self): return '<Response />'
    voice.Gather = _Gather; voice.VoiceResponse = _VoiceResponse
    sys.modules.update({'twilio':twilio, 'twilio.twiml':twiml, 'twilio.twiml.voice_response':voice})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app.main import app, autonomous_business_run

class BizoraWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_health(self):
        response = self.client.get('/health')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['version'], '1.0.0')

    def test_three_agents_are_recorded(self):
        response = self.client.post('/api/assistant', json={'message':'Who has pending payments?', 'language':'en'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([a['agent'] for a in response.json()['agents']], ['Business Manager','Business Operations','Verification Agent'])
        self.assertIn('Meera Patel', response.json()['answer'])

    def test_sensitive_action_waits_for_approval(self):
        response = self.client.post('/api/assistant', json={'message':'Create invoice for Meera Patel for 1500', 'language':'en'})
        self.assertEqual(response.status_code, 200)
        approval_id = response.json()['action']['id']
        approvals = self.client.get('/api/approvals').json()['approvals']
        approval = next(a for a in approvals if a['id'] == approval_id)
        self.assertEqual(approval['status'], 'pending')
        decided = self.client.post(f'/api/approvals/{approval_id}/decide', json={'decision':'approve'})
        self.assertEqual(decided.status_code, 200)
        repeated = self.client.post(f'/api/approvals/{approval_id}/decide', json={'decision':'approve'})
        self.assertEqual(repeated.status_code, 409)

    def test_reminder_is_not_falsely_sent_without_twilio(self):
        for key in ('TWILIO_ACCOUNT_SID','TWILIO_AUTH_TOKEN','TWILIO_PHONE_NUMBER'):
            os.environ.pop(key, None)
        response = self.client.post('/api/assistant', json={'message':'Send payment reminder to Meera Patel', 'language':'en'})
        approval_id = response.json()['action']['id']
        approved = self.client.post(f'/api/approvals/{approval_id}/decide', json={'decision':'approve'})
        self.assertEqual(approved.status_code, 409)
        self.assertIn('No message was sent', approved.json()['error'])
        approvals = self.client.get('/api/approvals').json()['approvals']
        approval = next(a for a in approvals if a['id'] == approval_id)
        self.assertEqual(approval['status'], 'pending')

    def test_production_dashboard_requires_basic_auth(self):
        os.environ['BIZORA_ENV'] = 'production'
        os.environ['BIZORA_DASHBOARD_USER'] = 'owner'
        os.environ['BIZORA_DASHBOARD_PASSWORD'] = 'strong-test-password'
        try:
            denied = self.client.get('/api/overview')
            self.assertEqual(denied.status_code, 401)
            accepted = self.client.get('/api/overview', auth=('owner', 'strong-test-password'))
            self.assertEqual(accepted.status_code, 200)
        finally:
            for key in ('BIZORA_ENV','BIZORA_DASHBOARD_USER','BIZORA_DASHBOARD_PASSWORD'):
                os.environ.pop(key, None)

    def test_production_twilio_webhook_rejects_unverified_request(self):
        os.environ['BIZORA_ENV'] = 'production'
        os.environ['TWILIO_AUTH_TOKEN'] = 'test-token'
        os.environ['BIZORA_PUBLIC_URL'] = 'https://example.test'
        try:
            response = self.client.post('/twilio/voice')
            self.assertEqual(response.status_code, 403)
        finally:
            for key in ('BIZORA_ENV','TWILIO_AUTH_TOKEN','BIZORA_PUBLIC_URL'):
                os.environ.pop(key, None)


    def test_empty_assistant_request_is_rejected(self):
        response = self.client.post('/api/assistant', json={'message':'   '})
        self.assertEqual(response.status_code, 400)

    def test_long_assistant_request_is_rejected(self):
        response = self.client.post('/api/assistant', json={'message':'x' * 1001})
        self.assertEqual(response.status_code, 413)

    def test_customer_can_be_added_and_listed(self):
        added = self.client.post('/api/customers', json={'name':'Test Customer','phone':'+919999999999','email':'test@example.com'})
        self.assertEqual(added.status_code, 200)
        rows = self.client.get('/api/customers').json()['customers']
        self.assertTrue(any(c['name'] == 'Test Customer' for c in rows))

    def test_invalid_customer_email_is_rejected(self):
        response = self.client.post('/api/customers', json={'name':'Bad Email','email':'not-an-email'})
        self.assertEqual(response.status_code, 400)

    def test_invalid_task_date_is_rejected(self):
        response = self.client.post('/api/tasks', json={'title':'Test task','due_date':'tomorrow'})
        self.assertEqual(response.status_code, 400)

    def test_rejected_approval_cannot_be_reused(self):
        response = self.client.post('/api/assistant', json={'message':'Create invoice for Meera Patel for 1500'})
        approval_id = response.json()['action']['id']
        rejected = self.client.post(f'/api/approvals/{approval_id}/decide', json={'decision':'reject'})
        self.assertEqual(rejected.status_code, 200)
        repeated = self.client.post(f'/api/approvals/{approval_id}/decide', json={'decision':'approve'})
        self.assertEqual(repeated.status_code, 409)

    def test_comma_amount_and_first_name_invoice_matching(self):
        response = self.client.post('/api/assistant', json={'message': 'Create invoice for Meera for ₹1,500', 'language': 'en'})
        self.assertEqual(response.status_code, 200)
        approval_id = response.json()['action']['id']
        approvals = self.client.get('/api/approvals').json()['approvals']
        approval = next(a for a in approvals if a['id'] == approval_id)
        self.assertEqual(approval['payload']['customer_name'], 'Meera Patel')
        self.assertEqual(approval['payload']['amount'], 1500.0)

    def test_integration_status_endpoint_returns_non_secret_booleans(self):
        response = self.client.get('/api/status')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('twilio_sms_ready', data)
        self.assertIn('openai_ready', data)
        self.assertIn('voice_webhook_url', data)

    def test_twilio_language_supports_multilingual_greetings(self):
        res_hi = self.client.post('/twilio/language', data={'Digits': '2', 'CallSid': 'CA123'})
        self.assertEqual(res_hi.status_code, 200)
        self.assertIn('hi-IN', res_hi.text)

if __name__ == '__main__':
    unittest.main()
