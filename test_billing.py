"""Billing invariants and synthetic Stripe fixtures; these are not live API tests."""
import copy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import billing
import database


class BillingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.environment = patch.dict(os.environ, {
            'DATABASE_URL': '', 'BILLING_MODE': 'sandbox',
            'STRIPE_SECRET_KEY': 'sk_test_fixture_only_12345',
            'STRIPE_WEBHOOK_SECRET': 'whsec_fixture_only_12345',
            'STRIPE_PRICE_CREATOR': 'price_creator', 'STRIPE_PRICE_PRO': 'price_pro',
            'STRIPE_PRICE_AGENCY': 'price_agency', 'PUBLIC_ORIGIN': 'http://127.0.0.1:8000',
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.db = lambda: database.connect(Path(self.directory.name) / 'billing.sqlite')
        database.configure(self.db)
        billing.init(self.db)
        billing.ensure_account(self.db, 'alice')

    def transaction(self, function, *args):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return function(c, *args)

    def snapshot(self):
        account = billing.account(self.db, 'alice')
        return account['balance'], account['reserved'], account['available'], account['used']

    def test_free_initial_grant_is_once(self):
        for _ in range(5):
            billing.ensure_account(self.db, 'alice')
        self.assertEqual(self.snapshot(), (30, 0, 30, 0))
        self.assertEqual(len(billing.account(self.db, 'alice')['ledger']), 1)

    def test_reserve_capture_and_release_are_idempotent(self):
        self.assertTrue(self.transaction(billing.reserve, 'alice', 'job:1', 7))
        self.assertFalse(self.transaction(billing.reserve, 'alice', 'job:1', 7))
        self.assertEqual(self.snapshot(), (30, 7, 23, 0))
        self.assertTrue(self.transaction(billing.capture, 'job:1'))
        self.assertFalse(self.transaction(billing.capture, 'job:1'))
        self.assertFalse(self.transaction(billing.release, 'job:1'))
        self.assertEqual(self.snapshot(), (23, 0, 23, 7))
        self.transaction(billing.reserve, 'alice', 'job:2', 5)
        self.assertTrue(self.transaction(billing.release, 'job:2'))
        self.assertFalse(self.transaction(billing.release, 'job:2'))
        with self.assertRaises(ValueError):
            self.transaction(billing.capture, 'job:2')
        with self.assertRaises(ValueError):
            self.transaction(billing.reserve, 'alice', 'job:2', 5)
        self.assertEqual(self.snapshot(), (23, 0, 23, 7))
        self.transaction(billing.reserve, 'alice', 'job:3', 5)
        self.assertEqual(self.snapshot(), (23, 5, 18, 7))

    def test_concurrent_reservations_never_overspend(self):
        def reserve(index):
            try:
                self.transaction(billing.reserve, 'alice', 'race:' + str(index), 10)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(reserve, range(12)))
        self.assertEqual(sum(results), 3)
        self.assertEqual(self.snapshot(), (30, 30, 0, 0))

    def test_batch_rollback_does_not_hold_partial_credits(self):
        with self.assertRaises(ValueError):
            with self.db() as c:
                c.execute('BEGIN IMMEDIATE')
                billing.reserve(c, 'alice', 'batch:1', 20)
                billing.reserve(c, 'alice', 'batch:2', 20)
        self.assertEqual(self.snapshot(), (30, 0, 30, 0))
        with self.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM credit_reservations').fetchone()[0], 0)

    def test_reservation_reuse_cross_owner_and_cost_rejected(self):
        self.transaction(billing.reserve, 'alice', 'fixed', 5)
        for uid, amount in [('bob', 5), ('alice', 6), ('alice', True), ('alice', -1)]:
            with self.assertRaises(ValueError):
                self.transaction(billing.reserve, uid, 'fixed', amount)

    def test_sandbox_plan_grant_deduplicates_and_expired_quota_falls_back(self):
        first = billing.sandbox_switch(self.db, 'alice', 'pro')
        self.assertEqual(first['balance'], 1230)
        self.assertEqual(first['active_job_limit'], 8)
        billing.sandbox_switch(self.db, 'alice', 'free')
        again = billing.sandbox_switch(self.db, 'alice', 'pro')
        self.assertEqual(again['balance'], 1230)
        with self.db() as c:
            c.execute('UPDATE billing_accounts SET renewal_at=1 WHERE uid=?', ('alice',))
        self.assertEqual(self.transaction(billing.plan_for, 'alice'), 'free')
        expired = billing.account(self.db, 'alice')
        self.assertEqual(expired['balance'], 1230)
        self.assertEqual((expired['plan'], expired['effective_plan'], expired['subscription_plan']), ('free', 'free', 'pro'))
        self.assertEqual((expired['active_job_limit'], expired['effective_active_job_limit']), (2, 2))
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}):
            with self.assertRaises(ValueError):
                billing.sandbox_switch(self.db, 'alice', 'agency')

    def test_mode_change_advertises_the_same_free_quota_as_queue(self):
        billing.sandbox_switch(self.db, 'alice', 'pro')
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}):
            response = billing.account(self.db, 'alice')
            self.assertEqual(self.transaction(billing.plan_for, 'alice'), response['plan'])
            self.assertEqual((response['plan'], response['effective_plan'], response['subscription_plan']), ('free', 'free', 'pro'))
            self.assertEqual((response['active_job_limit'], response['effective_active_job_limit']), (2, 2))
            self.assertEqual(response['subscription_status'], 'sandbox')
            self.assertEqual(response['balance'], 1230)

    def _fixtures(self):
        now = int(time.time())
        price = {'id': 'price_creator', 'livemode': False, 'active': True, 'type': 'recurring',
                 'recurring': {'interval': 'month', 'interval_count': 1, 'usage_type': 'licensed'}}
        sub = {'id': 'sub_one', 'livemode': False, 'customer': 'cus_alice', 'status': 'active',
               'metadata': {'studio_uid': 'alice'},
               'items': {'data': [{'quantity': 1, 'price': price, 'current_period_end': now + 2592000}], 'has_more': False}}
        invoice = {'id': 'in_one', 'livemode': False, 'paid': True, 'status': 'paid',
                   'customer': 'cus_alice', 'parent': {'subscription_details': {'subscription': 'sub_one'}},
                   'currency': 'usd', 'amount_paid': 1900, 'created': now,
                   'billing_reason': 'subscription_cycle',
                   'lines': {'data': [{'quantity': 1, 'pricing': {'price_details': {'price': 'price_creator'}},
                                       'parent': {'subscription_item_details': {'proration': False}},
                                       'period': {'start': now - 10, 'end': now + 2592000}}], 'has_more': False}}
        session = {'id': 'cs_test_one', 'livemode': False, 'mode': 'subscription', 'status': 'complete',
                   'customer': 'cus_alice', 'subscription': 'sub_one', 'client_reference_id': 'alice',
                   'metadata': {'studio_uid': 'alice'}, 'url': 'https://checkout.stripe.com/c/pay/cs_test_one'}
        return price, sub, invoice, session

    def _link(self):
        with self.db() as c:
            c.execute('UPDATE billing_accounts SET customer=? WHERE uid=?', ('cus_alice', 'alice'))
            c.execute('INSERT INTO billing_checkouts VALUES(?,?,?,?,?,?,?,?)',
                      ('alice', 'nonce', 'creator', 'open', 'cs_test_one', 'https://checkout.stripe.com/c/pay/cs_test_one', int(time.time()), int(time.time()) + 3600))

    def _signed(self, kind='invoice.paid', event_id='evt_one', object_id='in_one', created=None, live=False, timestamp=None):
        now = int(time.time())
        event = {'id': event_id, 'livemode': live, 'created': created or now,
                 'type': kind, 'data': {'object': {'id': object_id}}}
        raw = json.dumps(event, separators=(',', ':')).encode()
        stamp = now if timestamp is None else timestamp
        digest = hmac.new(os.environ['STRIPE_WEBHOOK_SECRET'].encode(), str(stamp).encode() + b'.' + raw, hashlib.sha256).hexdigest()
        return raw, 't=' + str(stamp) + ',v1=' + digest

    def _api(self, sub, invoice, session=None):
        def call(method, path, data=None, idempotency=None):
            if path.startswith('/v1/subscriptions/'):
                return copy.deepcopy(sub)
            if path.startswith('/v1/invoices/'):
                return copy.deepcopy(invoice)
            if path.startswith('/v1/checkout/sessions/'):
                return copy.deepcopy(session)
            raise AssertionError('Unexpected API request: ' + path)
        return call

    def test_signed_invoice_duplicate_event_and_invoice_grant_once(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)) as api:
            raw, signature = self._signed()
            result = billing.webhook(self.db, raw, signature)
            self.assertEqual(result['result'], 'credits_granted')
            self.assertTrue(billing.webhook(self.db, raw, signature)['duplicate'])
            self.assertEqual(api.call_count, 2)
            billing.webhook(self.db, *self._signed(event_id='evt_twice'))
            self.assertEqual(self.snapshot(), (330, 0, 330, 0))
            summary = billing.admin_summary(self.db)
            self.assertEqual(summary['test_revenue'][0]['amount_minor_units'], 1900)
            self.assertFalse(summary['test_revenue'][0]['is_real'])
            self.assertIsNone(summary['real_revenue'])

    def test_same_subscription_period_never_grants_twice(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            billing.webhook(self.db, *self._signed())
            invoice['id'] = 'in_second'
            billing.webhook(self.db, *self._signed(event_id='evt_second', object_id='in_second'))
        self.assertEqual(self.snapshot(), (330, 0, 330, 0))

    def test_bad_signature_expiry_live_and_live_key_rejected(self):
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request') as api:
            raw, signature = self._signed()
            attempts = [(raw + b' ', signature), self._signed(timestamp=int(time.time()) - 301), self._signed(live=True)]
            for body, sig in attempts:
                with self.assertRaises(ValueError):
                    billing.webhook(self.db, body, sig)
            self.assertFalse(api.called)
            with patch.dict(os.environ, {'STRIPE_SECRET_KEY': 'sk_live_forbidden_12345'}):
                with self.assertRaises(ValueError):
                    billing.checkout(self.db, 'alice', 'creator')

    def test_invoice_validation_rolls_back_grant_and_event(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        invoice['currency'] = 'not_currency'
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            with self.assertRaises(ValueError):
                billing.webhook(self.db, *self._signed())
        self.assertEqual(self.snapshot(), (30, 0, 30, 0))
        with self.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM billing_events').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM billing_invoices').fetchone()[0], 0)

    def test_customer_or_metadata_tampering_does_not_entitle(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        sub['metadata']['studio_uid'] = 'bob'
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            with self.assertRaises(ValueError):
                billing.webhook(self.db, *self._signed())
        self.assertEqual(self.snapshot(), (30, 0, 30, 0))

    def test_unallowlisted_price_rejected(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        sub['items']['data'][0]['price']['id'] = 'price_attacker'
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            with self.assertRaises(ValueError):
                billing.webhook(self.db, *self._signed())
        self.assertEqual(self.snapshot(), (30, 0, 30, 0))

    def test_cancellation_cannot_be_reversed_by_a_delayed_snapshot(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        now = int(time.time())
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            billing.webhook(self.db, *self._signed(created=now - 10))
            sub['status'] = 'canceled'
            billing.webhook(self.db, *self._signed(kind='customer.subscription.deleted', event_id='evt_cancel', object_id='sub_one', created=now))
            sub['status'] = 'active'
            billing.webhook(self.db, *self._signed(kind='customer.subscription.updated', event_id='evt_old', object_id='sub_one', created=now))
            account = billing.account(self.db, 'alice')
            self.assertEqual(account['plan'], 'free')
            self.assertEqual(account['subscription_status'], 'canceled')
            self.assertEqual(account['balance'], 330)

    def test_checkout_completion_links_subscription_without_granting_credits(self):
        _, sub, invoice, session = self._fixtures()
        self._link()
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice, session)):
            billing.webhook(self.db, *self._signed(kind='checkout.session.completed', object_id='cs_test_one'))
            self.assertEqual(self.snapshot(), (30, 0, 30, 0))
            self.assertEqual(billing.account(self.db, 'alice')['plan'], 'creator')

    def test_newer_subscription_update_does_not_discard_earlier_paid_invoice(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        now = int(time.time())
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            billing.webhook(self.db, *self._signed(kind='customer.subscription.updated', event_id='evt_newer', object_id='sub_one', created=now))
            billing.webhook(self.db, *self._signed(created=now - 10))
            self.assertEqual(self.snapshot(), (330, 0, 330, 0))
            with self.db() as c:
                self.assertEqual(c.execute('SELECT last_event FROM billing_accounts WHERE uid=?', ('alice',)).fetchone()[0], now)

    def test_paid_period_survives_cancellation_and_delayed_active_read(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        now = int(time.time())
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            sub['status'] = 'canceled'
            billing.webhook(self.db, *self._signed(kind='customer.subscription.deleted', event_id='evt_canceled', object_id='sub_one', created=now))
            # Simulate an invoice handler that had fetched an active snapshot
            # before the cancellation request committed its newer state.
            sub['status'] = 'active'
            result = billing.webhook(self.db, *self._signed(created=now - 10))
            self.assertEqual(result['result'], 'credits_granted')
            account = billing.account(self.db, 'alice')
            self.assertEqual((account['plan'], account['subscription_status'], account['balance']), ('free', 'canceled', 330))
            billing.webhook(self.db, *self._signed(event_id='evt_invoiceretry', created=now - 10))
            self.assertEqual(self.snapshot(), (330, 0, 330, 0))

    def test_historical_invoice_grants_without_replacing_new_subscription(self):
        _, old_sub, invoice, _ = self._fixtures()
        self._link()
        now = int(time.time())
        old_sub['metadata'].update(studio_plan='creator', studio_checkout='nonce')
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(old_sub, invoice)):
            billing.webhook(self.db, *self._signed(kind='customer.subscription.updated', event_id='evt_first', object_id='sub_one', created=now - 30))
            old_sub['status'] = 'canceled'
            billing.webhook(self.db, *self._signed(kind='customer.subscription.deleted', event_id='evt_cancel', object_id='sub_one', created=now - 20))
        new_sub = copy.deepcopy(old_sub)
        new_sub.update(id='sub_two', status='active')
        new_sub['metadata'].update(studio_plan='pro', studio_checkout='newnonce')
        new_sub['items']['data'][0]['price']['id'] = 'price_pro'
        with self.db() as c:
            c.execute('UPDATE billing_checkouts SET nonce=?,plan=?,session_id=? WHERE uid=?', ('newnonce', 'pro', 'cs_test_two', 'alice'))
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(new_sub, invoice)):
            billing.webhook(self.db, *self._signed(kind='customer.subscription.updated', event_id='evt_newsub', object_id='sub_two', created=now - 5))
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(old_sub, invoice)):
            billing.webhook(self.db, *self._signed(created=now - 25))
            self.assertEqual(billing.account(self.db, 'alice')['plan'], 'pro')
            self.assertEqual(self.snapshot(), (330, 0, 330, 0))
            with self.db() as c:
                self.assertEqual(c.execute('SELECT subscription FROM billing_accounts WHERE uid=?', ('alice',)).fetchone()[0], 'sub_two')

    def test_first_invoice_after_plan_change_uses_original_checkout_binding(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        sub['metadata'].update(studio_plan='creator', studio_checkout='nonce')
        sub['items']['data'][0]['price']['id'] = 'price_pro'
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            billing.webhook(self.db, *self._signed())
            account = billing.account(self.db, 'alice')
            self.assertEqual(account['plan'], 'pro')
            self.assertEqual(account['balance'], 330)  # Creator invoice, current Pro entitlement.

    def test_out_of_order_paid_renewals_each_grant_once(self):
        _, sub, invoice, _ = self._fixtures()
        self._link()
        earlier = copy.deepcopy(invoice)
        earlier['id'] = 'in_earlier'
        earlier['lines']['data'][0]['period'] = {'start': 1000000, 'end': 3592000}
        now = int(time.time())
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice)):
            billing.webhook(self.db, *self._signed())
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, earlier)):
            billing.webhook(self.db, *self._signed(event_id='evt_earlier', object_id='in_earlier', created=now - 20))
            billing.webhook(self.db, *self._signed(event_id='evt_earlierduplicate', object_id='in_earlier', created=now - 20))
        self.assertEqual(self.snapshot(), (630, 0, 630, 0))

    def test_concurrent_first_schema_initialization(self):
        fresh = lambda: database.connect(Path(self.directory.name) / 'first-start.sqlite')
        with ThreadPoolExecutor(max_workers=6) as workers:
            list(workers.map(lambda _: billing.init(fresh), range(12)))
        billing.ensure_account(fresh, 'first')
        self.assertEqual(billing.account(fresh, 'first')['balance'], 30)

    def test_historical_checkout_does_not_complete_a_new_intent(self):
        _, sub, invoice, session = self._fixtures()
        self._link()
        now = int(time.time())
        sub['metadata'].update(studio_plan='creator', studio_checkout='nonce')
        session['metadata']['studio_checkout'] = 'nonce'
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=self._api(sub, invoice, session)):
            sub['status'] = 'canceled'
            billing.webhook(self.db, *self._signed(kind='customer.subscription.deleted', event_id='evt_cancel', object_id='sub_one', created=now))
            with self.db() as c:
                c.execute("UPDATE billing_checkouts SET nonce=?,plan=?,session_id='',state='creating' WHERE uid=?", ('newnonce', 'pro', 'alice'))
            result = billing.webhook(self.db, *self._signed(kind='checkout.session.completed', event_id='evt_oldcheckout', object_id='cs_test_one', created=now - 10))
            self.assertEqual(result['result'], 'historical_checkout_ignored')
            with self.db() as c:
                self.assertEqual(c.execute('SELECT nonce,plan,session_id,state FROM billing_checkouts WHERE uid=?', ('alice',)).fetchone(), ('newnonce', 'pro', '', 'creating'))
            self.assertEqual(self.snapshot(), (30, 0, 30, 0))

    def test_checkout_uses_server_price_and_reuses_session(self):
        price, _, _, session = self._fixtures()
        calls = []
        def api(method, path, data=None, idempotency=None):
            calls.append((method, path, data, idempotency))
            if path.startswith('/v1/prices/'):
                return price
            if path == '/v1/customers':
                return {'id': 'cus_alice', 'livemode': False, 'metadata': {'studio_uid': 'alice'}}
            if path == '/v1/checkout/sessions':
                return session
            raise AssertionError(path)
        with patch.dict(os.environ, {'BILLING_MODE': 'stripe_test'}), patch.object(billing, '_stripe_request', side_effect=api):
            checkout = billing.checkout(self.db, 'alice', 'creator')
            self.assertFalse(checkout['reused'])
            self.assertTrue(billing.checkout(self.db, 'alice', 'creator')['reused'])
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[-1][2]['line_items[0][price]'], 'price_creator')
            self.assertEqual(calls[-1][2]['customer'], 'cus_alice')
            self.assertTrue(calls[-1][2]['subscription_data[metadata][studio_checkout]'])
            with self.assertRaises(ValueError):
                billing.checkout(self.db, 'alice', 'pro')
        self.assertEqual(self.snapshot(), (30, 0, 30, 0))


if __name__ == '__main__':
    unittest.main()
