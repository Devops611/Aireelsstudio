"""Transactional render credits and a deliberately test-only Stripe adapter.

A reservation key names ONE charged attempt. Queue lease recovery reuses it;
manual retry after a release uses a new key. All *_in_transaction / reservation
functions run in the caller's write transaction, so job creation and accounting
commit together. Public HTTP code must never accept credit counts from a client.

Stripe documentation consulted 2026-12-14:
https://docs.stripe.com/webhooks
https://docs.stripe.com/billing/subscriptions/webhooks
https://docs.stripe.com/api/checkout/sessions/create
https://docs.stripe.com/changelog/basil/2025-03-31/deprecate-subscription-current-period-start-and-end
"""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

PLANS = {
    'free': {'name': 'Free', 'credits': 30, 'active_jobs': 2, 'max_active_jobs': 2, 'period': 'one time'},
    'creator': {'name': 'Creator', 'credits': 300, 'active_jobs': 4, 'max_active_jobs': 4, 'period': 'monthly'},
    'pro': {'name': 'Pro', 'credits': 1200, 'active_jobs': 8, 'max_active_jobs': 8, 'period': 'monthly'},
    'agency': {'name': 'Agency', 'credits': 5000, 'active_jobs': 16, 'max_active_jobs': 16, 'period': 'monthly'},
}
STRIPE_API_VERSION = '2025-06-30.basil'
MAX_CREDITS_PER_RESERVATION = 1000


def _now():
    return int(time.time())


def mode():
    value = os.getenv('BILLING_MODE', 'sandbox')
    if value not in ('sandbox', 'stripe_test', 'disabled'):
        raise ValueError('BILLING_MODE must be sandbox, stripe_test, or disabled')
    return value


def _plan(value):
    if value not in PLANS:
        raise ValueError('Unknown subscription plan')
    return value


def _price_map():
    result = {}
    for name in PLANS:
        if name == 'free':
            continue
        price = os.getenv('STRIPE_PRICE_' + name.upper(), '')
        if price:
            if not re.fullmatch(r'price_[A-Za-z0-9]+', price) or price in result:
                raise ValueError('Stripe prices must be distinct valid price IDs')
            result[price] = name
    return result


def catalog():
    configured = _price_map()
    return [dict(id=key, **value, checkout_configured=key in configured.values())
            for key, value in PLANS.items()]


def init(db):
    statements = [
        '''CREATE TABLE IF NOT EXISTS billing_workspaces(
            workspace TEXT PRIMARY KEY, billing_uid TEXT NOT NULL)''',
        'CREATE INDEX IF NOT EXISTS billing_workspace_owner_idx ON billing_workspaces(billing_uid)',
        '''CREATE TABLE IF NOT EXISTS billing_accounts(
            uid TEXT PRIMARY KEY, plan TEXT NOT NULL, balance BIGINT NOT NULL,
            held BIGINT NOT NULL, used BIGINT NOT NULL, created BIGINT NOT NULL,
            subscription_status TEXT NOT NULL, renewal_at BIGINT NOT NULL,
            customer TEXT UNIQUE, subscription TEXT UNIQUE, last_event BIGINT NOT NULL,
            CHECK(balance >= 0), CHECK(held >= 0), CHECK(held <= balance), CHECK(used >= 0))''',
        '''CREATE TABLE IF NOT EXISTS credit_ledger(
            id TEXT PRIMARY KEY, uid TEXT NOT NULL, kind TEXT NOT NULL,
            balance_delta BIGINT NOT NULL, reserved_delta BIGINT NOT NULL,
            reference TEXT NOT NULL, description TEXT NOT NULL, created BIGINT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS credit_reservations(
            id TEXT PRIMARY KEY, uid TEXT NOT NULL, credits BIGINT NOT NULL,
            status TEXT NOT NULL, created BIGINT NOT NULL, updated BIGINT NOT NULL,
            CHECK(credits > 0))''',
        '''CREATE TABLE IF NOT EXISTS billing_events(
            id TEXT PRIMARY KEY, event_type TEXT NOT NULL, created BIGINT NOT NULL,
            processed BIGINT NOT NULL, result TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS billing_invoices(
            id TEXT PRIMARY KEY, uid TEXT NOT NULL, subscription TEXT NOT NULL,
            currency TEXT NOT NULL, amount_paid BIGINT NOT NULL, credits BIGINT NOT NULL,
            created BIGINT NOT NULL, period_start BIGINT NOT NULL, period_end BIGINT NOT NULL,
            CHECK(amount_paid >= 0), CHECK(credits >= 0))''',
        '''CREATE TABLE IF NOT EXISTS billing_subscriptions(
            id TEXT PRIMARY KEY, uid TEXT NOT NULL, customer TEXT NOT NULL,
            checkout_nonce TEXT NOT NULL, created BIGINT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS billing_checkouts(
            uid TEXT PRIMARY KEY, nonce TEXT NOT NULL, plan TEXT NOT NULL,
            state TEXT NOT NULL, session_id TEXT NOT NULL, url TEXT NOT NULL,
            created BIGINT NOT NULL, expires BIGINT NOT NULL)''',
        'CREATE INDEX IF NOT EXISTS credit_ledger_owner ON credit_ledger(uid,created)',
        'CREATE INDEX IF NOT EXISTS credit_reservations_owner ON credit_reservations(uid,status)',
    ]
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        for statement in statements:
            c.execute(statement)


def bind_workspace(c, workspace_id, owner_uid):
    """Bind workspace spending to its owner, in the caller's write transaction.

    A binding never changes. New team workspaces receive no separate starter
    allowance; the owner's existing balance funds every mapped workspace.
    """
    if not all(isinstance(v, str) and re.fullmatch(r'[0-9a-f]{32}', v)
               for v in (workspace_id, owner_uid)):
        raise ValueError('Invalid workspace billing identifiers')
    c.execute('INSERT INTO billing_workspaces(workspace,billing_uid) VALUES(?,?) ON CONFLICT(workspace) DO NOTHING',
              (workspace_id, owner_uid))
    row = c.execute('SELECT billing_uid FROM billing_workspaces WHERE workspace=?', (workspace_id,)).fetchone()
    if not row or row[0] != owner_uid:
        raise ValueError('Workspace billing ownership cannot be changed')
    return owner_uid


def workspace_owner(c, workspace_id):
    """Resolve billing account. Unmapped legacy account IDs remain compatible."""
    row = c.execute('SELECT billing_uid FROM billing_workspaces WHERE workspace=?', (workspace_id,)).fetchone()
    return row[0] if row else workspace_id


def _ledger(c, uid, kind, reference, balance_delta, reserved_delta, description):
    key = kind + ':' + reference
    if c.execute('SELECT 1 FROM credit_ledger WHERE id=?', (key,)).fetchone():
        return False
    c.execute('INSERT INTO credit_ledger VALUES(?,?,?,?,?,?,?,?)',
              (key, uid, kind, balance_delta, reserved_delta, reference, description, _now()))
    return True


def _grant(c, uid, reference, credits, description):
    if not _ledger(c, uid, 'grant', reference, credits, 0, description):
        return False
    if c.execute('UPDATE billing_accounts SET balance=balance+? WHERE uid=?',
                 (credits, uid)).rowcount != 1:
        raise ValueError('Billing account unavailable')
    return True


def ensure_in_transaction(c, uid):
    if not isinstance(uid, str) or not uid or len(uid) > 200:
        raise ValueError('Invalid account ID')
    c.execute('''INSERT INTO billing_accounts VALUES(?,?,?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(uid) DO NOTHING''',
              (uid, 'free', 0, 0, 0, _now(), 'free', 0, None, None, 0))
    _grant(c, uid, 'welcome:' + uid, PLANS['free']['credits'], 'One-time Free starter credits')


def ensure_account(db, uid):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        ensure_in_transaction(c, uid)


def plan_for(c, uid):
    """Effective quota plan, read in the queue's existing write transaction."""
    ensure_in_transaction(c, uid)
    row = c.execute('SELECT plan,subscription_status,renewal_at FROM billing_accounts WHERE uid=?', (uid,)).fetchone()
    plan, status, renewal = row
    effective = ((status == 'sandbox' and mode() == 'sandbox') or
                 (status in ('active', 'trialing', 'past_due') and mode() == 'stripe_test'))
    return plan if effective and renewal > _now() else 'free'


def reserve(c, uid, job_id, credits):
    if isinstance(credits, bool) or not isinstance(credits, int) or not 1 <= credits <= MAX_CREDITS_PER_RESERVATION:
        raise ValueError('Invalid render credit quote')
    if not isinstance(job_id, str) or not 1 <= len(job_id) <= 200:
        raise ValueError('Invalid reservation key')
    ensure_in_transaction(c, uid)
    existing = c.execute('SELECT uid,credits,status FROM credit_reservations WHERE id=?', (job_id,)).fetchone()
    if existing:
        if existing[0] != uid or existing[1] != credits:
            raise ValueError('Reservation does not match this render')
        if existing[2] == 'released':
            raise ValueError('Released reservations cannot be reused; create a new retry attempt')
        return False
    changed = c.execute('''UPDATE billing_accounts SET held=held+?
        WHERE uid=? AND balance-held>=?''', (credits, uid, credits)).rowcount
    if changed != 1:
        raise ValueError('Insufficient credits for this render')
    now = _now()
    c.execute('INSERT INTO credit_reservations VALUES(?,?,?,?,?,?)',
              (job_id, uid, credits, 'reserved', now, now))
    _ledger(c, uid, 'reserve', job_id, 0, credits, 'Credits held for render')
    return True


def capture(c, job_id):
    row = c.execute('SELECT uid,credits,status FROM credit_reservations WHERE id=?', (job_id,)).fetchone()
    if not row:
        raise ValueError('Render reservation is missing')
    uid, credits, status = row
    if status == 'captured':
        return False
    if status != 'reserved':
        raise ValueError('Released render cannot be charged')
    if c.execute('''UPDATE credit_reservations SET status='captured',updated=?
        WHERE id=? AND status='reserved' ''', (_now(), job_id)).rowcount != 1:
        raise ValueError('Reservation state changed')
    if c.execute('''UPDATE billing_accounts SET balance=balance-?,held=held-?,used=used+?
        WHERE uid=? AND balance>=? AND held>=?''', (credits, credits, credits, uid, credits, credits)).rowcount != 1:
        raise ValueError('Credit account invariant failed')
    _ledger(c, uid, 'capture', job_id, -credits, -credits, 'Completed render charged')
    return True


def release(c, job_id):
    row = c.execute('SELECT uid,credits,status FROM credit_reservations WHERE id=?', (job_id,)).fetchone()
    if not row:
        raise ValueError('Render reservation is missing')
    uid, credits, status = row
    if status in ('released', 'captured'):
        return False
    if c.execute('''UPDATE credit_reservations SET status='released',updated=?
        WHERE id=? AND status='reserved' ''', (_now(), job_id)).rowcount != 1:
        raise ValueError('Reservation state changed')
    if c.execute('UPDATE billing_accounts SET held=held-? WHERE uid=? AND held>=?',
                 (credits, uid, credits)).rowcount != 1:
        raise ValueError('Credit account invariant failed')
    _ledger(c, uid, 'release', job_id, 0, -credits, 'Failed or cancelled render hold released')
    return True


def account(db, uid):
    ensure_account(db, uid)
    with db() as c:
        row = c.execute('''SELECT plan,balance,held,used,subscription_status,renewal_at,
            customer,subscription FROM billing_accounts WHERE uid=?''', (uid,)).fetchone()
        ledger = [dict(zip(('id', 'kind', 'balance_delta', 'reserved_delta', 'reference', 'description', 'created'), item))
                  for item in c.execute('''SELECT id,kind,balance_delta,reserved_delta,reference,description,created
                  FROM credit_ledger WHERE uid=? ORDER BY created DESC,id DESC LIMIT 100''', (uid,))]
        invoices = [dict(zip(('id', 'currency', 'amount_paid', 'credits', 'created', 'period_end'), item))
                    for item in c.execute('''SELECT id,currency,amount_paid,credits,created,period_end
                    FROM billing_invoices WHERE uid=? ORDER BY created DESC,id DESC LIMIT 50''', (uid,))]
    configured_plan, balance, held, used, status, renewal, customer, subscription = row
    effective = ((status == 'sandbox' and mode() == 'sandbox') or
                 (status in ('active', 'trialing', 'past_due') and mode() == 'stripe_test'))
    plan = configured_plan if effective and renewal > _now() else 'free'
    return {
        'plan': plan, 'effective_plan': plan, 'subscription_plan': configured_plan,
        'configured_plan': configured_plan, 'balance': balance, 'reserved': held, 'available': balance - held,
        'used': used, 'ledger': ledger, 'mode': mode(), 'subscription_status': status,
        'renewal_at': renewal, 'catalog': catalog(), 'active_job_limit': PLANS[plan]['max_active_jobs'],
        'effective_active_job_limit': PLANS[plan]['max_active_jobs'],
        'checkout_ready': mode() == 'stripe_test' and os.getenv('STRIPE_SECRET_KEY', '').startswith('sk_test_')
                          and bool(os.getenv('STRIPE_WEBHOOK_SECRET')) and bool(_price_map()),
        'portal_ready': mode() == 'stripe_test' and bool(customer), 'invoices': invoices,
        'cost_rule': '1 credit per scene, plus 1 for each 3D scene. Charge on success; failed and cancelled holds are released.',
        'credit_policy': 'Starter credits are granted once. Unspent credits carry over. Sandbox grants are simulation only.',
    }


def sandbox_switch(db, uid, plan):
    if mode() != 'sandbox':
        raise ValueError('Sandbox plan switching is disabled')
    plan = _plan(plan)
    now = dt.datetime.fromtimestamp(_now(), dt.timezone.utc)
    month = now.strftime('%Y-%m')
    year, next_month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    renewal = calendar.timegm((year, next_month, 1, 0, 0, 0))
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        ensure_in_transaction(c, uid)
        if plan != 'free':
            _grant(c, uid, 'sandbox:' + uid + ':' + plan + ':' + month,
                   PLANS[plan]['credits'], 'Sandbox ' + PLANS[plan]['name'] + ' credits for ' + month)
        c.execute('''UPDATE billing_accounts SET plan=?,subscription_status='sandbox',renewal_at=?
            WHERE uid=?''', (plan, renewal if plan != 'free' else 0, uid))
    return account(db, uid)


def _stripe_configuration():
    if mode() != 'stripe_test':
        raise ValueError('Stripe test billing is not enabled')
    key = os.getenv('STRIPE_SECRET_KEY', '')
    if not key.startswith('sk_test_') or len(key) < 16:
        raise ValueError('A Stripe test secret key is required; live keys are not supported')
    return key


def _stripe_request(method, path, data=None, idempotency=None):
    key = _stripe_configuration()
    if not path.startswith('/v1/') or '://' in path:
        raise ValueError('Invalid Stripe API path')
    headers = {'Authorization': 'Bearer ' + key, 'Stripe-Version': STRIPE_API_VERSION}
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    if idempotency:
        headers['Idempotency-Key'] = idempotency
    request = urllib.request.Request('https://api.stripe.com' + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise RuntimeError('Stripe returned an oversized response')
        result = json.loads(raw)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
        # Never send provider details or API credentials to the browser or logs.
        raise RuntimeError('Stripe test service unavailable; retry this operation') from error
    if not isinstance(result, dict):
        raise RuntimeError('Unexpected Stripe response')
    if result.get('livemode') is True:
        raise ValueError('Live Stripe objects are not supported')
    return result


def _object_id(value, prefix):
    value = value.get('id') if isinstance(value, dict) else value
    if not isinstance(value, str) or not re.fullmatch(re.escape(prefix) + r'[A-Za-z0-9]+', value):
        raise ValueError('Invalid Stripe object ID')
    return value


def _test_object(obj, object_id):
    if obj.get('id') != object_id or obj.get('livemode') is not False:
        raise ValueError('Stripe test object verification failed')
    return obj


def _origin():
    value = os.getenv('PUBLIC_ORIGIN', 'http://127.0.0.1:8000').rstrip('/')
    parsed = urllib.parse.urlsplit(value)
    if parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError('PUBLIC_ORIGIN must contain only scheme and host')
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')):
        raise ValueError('Billing requires HTTPS or a local test origin')
    return value


def _verify_price(price, expected_id, require_active=True):
    _test_object(price, expected_id)
    recurring = price.get('recurring') or {}
    if ((require_active and not price.get('active')) or price.get('type') != 'recurring'
            or recurring.get('interval') != 'month' or recurring.get('interval_count') != 1
            or recurring.get('usage_type', 'licensed') != 'licensed'):
        raise ValueError('Each plan requires an active fixed monthly Stripe test price')


def checkout(db, uid, plan):
    _stripe_configuration()
    plan = _plan(plan)
    price_id = next((price for price, name in _price_map().items() if name == plan), None)
    if plan == 'free' or not price_id:
        raise ValueError('This paid plan does not have a configured Stripe test price')
    if not os.getenv('STRIPE_WEBHOOK_SECRET', '').startswith('whsec_'):
        raise ValueError('Configure the Stripe webhook signing secret before Checkout')
    origin = _origin()
    now = _now()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        ensure_in_transaction(c, uid)
        customer, subscription, status = c.execute('''SELECT customer,subscription,subscription_status
            FROM billing_accounts WHERE uid=?''', (uid,)).fetchone()
        if subscription and status not in ('canceled', 'incomplete_expired', 'free'):
            raise ValueError('Manage the existing test subscription in the billing portal')
        old = c.execute('SELECT nonce,plan,state,session_id,url,created,expires FROM billing_checkouts WHERE uid=?', (uid,)).fetchone()
        if old and old[6] > now:
            if old[1] != plan:
                raise ValueError('A Checkout session for another plan is pending; finish it or wait for its expiry')
            if old[2] == 'open' and old[4]:
                return {'url': old[4], 'mode': 'stripe_test', 'reused': True}
            if old[2] == 'completed':
                raise ValueError('Checkout completed; wait for the subscription webhook')
            nonce, expires = old[0], old[6]
        else:
            nonce, expires = uuid.uuid4().hex, now + 3600
            c.execute('DELETE FROM billing_checkouts WHERE uid=?', (uid,))
            c.execute('INSERT INTO billing_checkouts VALUES(?,?,?,?,?,?,?,?)',
                      (uid, nonce, plan, 'creating', '', '', now, expires))
    price = _stripe_request('GET', '/v1/prices/' + price_id)
    _verify_price(price, price_id)
    if not customer:
        created = _stripe_request('POST', '/v1/customers', {'metadata[studio_uid]': uid},
                                  'studio-customer-' + hashlib.sha256(uid.encode()).hexdigest())
        customer = _object_id(created, 'cus_')
        _test_object(created, customer)
        if created.get('metadata', {}).get('studio_uid') != uid:
            raise ValueError('Stripe customer ownership verification failed')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            bound = c.execute('SELECT customer FROM billing_accounts WHERE uid=?', (uid,)).fetchone()[0]
            if bound and bound != customer:
                raise ValueError('Billing customer changed; retry')
            c.execute('UPDATE billing_accounts SET customer=? WHERE uid=?', (customer, uid))
    response = _stripe_request('POST', '/v1/checkout/sessions', {
        'mode': 'subscription', 'customer': customer, 'client_reference_id': uid,
        'line_items[0][price]': price_id, 'line_items[0][quantity]': 1,
        'metadata[studio_uid]': uid, 'metadata[studio_checkout]': nonce,
        'subscription_data[metadata][studio_uid]': uid,
        'subscription_data[metadata][studio_plan]': plan,
        'subscription_data[metadata][studio_checkout]': nonce,
        'success_url': origin + '/billing.html?checkout=returned',
        'cancel_url': origin + '/billing.html?checkout=cancelled', 'expires_at': expires,
    }, 'studio-checkout-' + nonce)
    session_id = _object_id(response, 'cs_test_')
    _test_object(response, session_id)
    url = response.get('url', '')
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'checkout.stripe.com' or parsed.username or parsed.password:
        raise ValueError('Stripe returned an invalid Checkout URL')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute("""UPDATE billing_checkouts SET state='open',session_id=?,url=?
            WHERE uid=? AND nonce=? AND state='creating'""", (session_id, url, uid, nonce)).rowcount != 1:
            current = c.execute('SELECT session_id,state FROM billing_checkouts WHERE uid=?', (uid,)).fetchone()
            if not current or current[0] not in ('', session_id):
                raise ValueError('Checkout state changed; refresh billing')
    return {'url': url, 'mode': 'stripe_test', 'reused': False}


def portal(db, uid):
    _stripe_configuration()
    with db() as c:
        row = c.execute('SELECT customer FROM billing_accounts WHERE uid=?', (uid,)).fetchone()
    if not row or not row[0]:
        raise ValueError('No Stripe test customer is linked to this account')
    result = _stripe_request('POST', '/v1/billing_portal/sessions',
                             {'customer': row[0], 'return_url': _origin() + '/billing.html'})
    url = result.get('url', '')
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'billing.stripe.com' or parsed.username or parsed.password:
        raise ValueError('Stripe returned an invalid billing portal URL')
    return {'url': url, 'mode': 'stripe_test'}


def _verify_signature(raw, signature):
    _stripe_configuration()
    secret = os.getenv('STRIPE_WEBHOOK_SECRET', '')
    if not secret.startswith('whsec_'):
        raise ValueError('Stripe webhook signing secret is not configured')
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 256 * 1024 or not isinstance(signature, str) or len(signature) > 4096:
        raise ValueError('Invalid webhook payload')
    fields = {}
    for part in signature.split(','):
        key, separator, value = part.strip().partition('=')
        if separator:
            fields.setdefault(key, []).append(value)
    try:
        if len(fields.get('t', [])) != 1:
            raise ValueError()
        timestamp = int(fields['t'][0])
    except (KeyError, ValueError):
        raise ValueError('Invalid webhook signature timestamp') from None
    if abs(_now() - timestamp) > 300:
        raise ValueError('Webhook signature timestamp is outside the five-minute window')
    digest = hmac.new(secret.encode(), str(timestamp).encode() + b'.' + raw, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(digest, candidate) for candidate in fields.get('v1', []) if len(candidate) == 64):
        raise ValueError('Webhook signature verification failed')


def _subscription_id(invoice):
    return _object_id(invoice.get('subscription') or (invoice.get('parent') or {}).get('subscription_details', {}).get('subscription'), 'sub_')


def _subscription_plan(subscription):
    items = (subscription.get('items') or {}).get('data', [])
    if len(items) != 1 or (subscription.get('items') or {}).get('has_more'):
        raise ValueError('Only a single monthly subscription item is supported')
    item = items[0]
    if item.get('quantity') != 1:
        raise ValueError('Subscription quantity must be one')
    price = item.get('price') or {}
    price_id = _object_id(price, 'price_')
    plan = _price_map().get(price_id)
    if not plan:
        raise ValueError('Subscription price is not an allowed studio plan')
    # Items returned by Stripe include an expanded Price object.
    _verify_price(price, price_id, require_active=False)
    renewal = item.get('current_period_end', subscription.get('current_period_end', 0))
    return plan, int(renewal or 0)


def _owner(c, customer):
    row = c.execute('SELECT uid,subscription,subscription_status,last_event FROM billing_accounts WHERE customer=?', (customer,)).fetchone()
    if not row:
        raise ValueError('Stripe customer is not linked to a studio account')
    return row


def _subscription_owner(c, subscription):
    """Authenticate ownership independently of the current subscription pointer.

    Retain old bindings so a late paid invoice can grant banked credits without
    reactivating or replacing the account's newer subscription.
    """
    sid = _object_id(subscription, 'sub_')
    _test_object(subscription, sid)
    customer = _object_id(subscription.get('customer'), 'cus_')
    uid, existing, old_status, last_event = _owner(c, customer)
    metadata = subscription.get('metadata') or {}
    if metadata.get('studio_uid') != uid:
        raise ValueError('Subscription ownership metadata does not match')
    pending = c.execute('SELECT nonce,plan FROM billing_checkouts WHERE uid=?', (uid,)).fetchone()
    history = c.execute('SELECT uid,customer,checkout_nonce FROM billing_subscriptions WHERE id=?', (sid,)).fetchone()
    if history and (history[0] != uid or history[1] != customer):
        raise ValueError('Subscription owner binding does not match')
    nonce = metadata.get('studio_checkout')
    original_plan = metadata.get('studio_plan')
    if not original_plan:
        original_plan = _subscription_plan(subscription)[0]
    matches_pending = bool(pending and (nonce == pending[0] if nonce else original_plan == pending[1]))
    if history:
        bound_nonce = history[2]
    elif existing == sid or matches_pending:
        bound_nonce = pending[0] if matches_pending else ''
        c.execute('INSERT INTO billing_subscriptions VALUES(?,?,?,?,?)',
                  (sid, uid, customer, bound_nonce, _now()))
    else:
        # Leave the event unprocessed so a later Checkout binding/retry can
        # reconcile it. Never permanently acknowledge an unbound paid invoice.
        raise ValueError('Subscription is not linked to a studio Checkout')
    is_current_checkout = bool(pending and bound_nonce and bound_nonce == pending[0])
    return uid, existing, old_status, last_event, is_current_checkout


def _sync_subscription(c, subscription, event_created):
    sid = _object_id(subscription, 'sub_')
    uid, existing, old_status, last_event, current_checkout = _subscription_owner(c, subscription)
    plan, renewal = _subscription_plan(subscription)
    status = subscription.get('status')
    if status not in ('active', 'trialing', 'past_due', 'canceled', 'unpaid', 'incomplete', 'incomplete_expired', 'paused'):
        raise ValueError('Unsupported Stripe subscription status')
    if existing != sid and ((existing and old_status not in ('canceled', 'incomplete_expired', 'free')) or not current_checkout):
        return uid, False
    if existing == sid and old_status == 'canceled' and status != 'canceled':
        return uid, False
    if event_created >= last_event:
        # Only paid invoices grant credit. A trial or browser success URL grants none.
        effective_plan = plan if status in ('active', 'trialing', 'past_due') else 'free'
        c.execute("""UPDATE billing_accounts SET plan=?,subscription=?,subscription_status=?,renewal_at=?,last_event=?
            WHERE uid=?""", (effective_plan, sid, status, renewal, event_created, uid))
    return uid, True


def _invoice_grant(c, invoice, uid, subscription):
    invoice_id = _object_id(invoice, 'in_')
    _test_object(invoice, invoice_id)
    if invoice.get('paid') is not True or invoice.get('status') != 'paid':
        raise ValueError('Invoice is not paid')
    if _object_id(invoice.get('customer'), 'cus_') != _object_id(subscription.get('customer'), 'cus_'):
        raise ValueError('Invoice customer does not match the subscription')
    if c.execute('SELECT 1 FROM billing_invoices WHERE id=?', (invoice_id,)).fetchone():
        return False
    lines = invoice.get('lines') or {}
    if lines.get('has_more'):
        raise ValueError('Invoice has too many lines for the supported single-plan subscription')
    credit_amount, start, end = 0, 0, 0
    if invoice.get('billing_reason') in ('subscription_create', 'subscription_cycle'):
        candidates = []
        for line in lines.get('data', []):
            details = (line.get('parent') or {}).get('subscription_item_details') or {}
            prorated = line.get('proration', details.get('proration', False))
            price_value = line.get('price') or (line.get('pricing') or {}).get('price_details', {}).get('price')
            price_id = price_value.get('id') if isinstance(price_value, dict) else price_value
            if not prorated and price_id in _price_map() and line.get('quantity') == 1:
                candidates.append((line, _price_map()[price_id]))
        if len(candidates) != 1:
            raise ValueError('Paid invoice requires one unprorated monthly studio plan line')
        line, plan = candidates[0]
        period = line.get('period') or {}
        start, end = int(period.get('start', 0)), int(period.get('end', 0))
        if not 0 < start < end:
            raise ValueError('Invoice billing period is invalid')
        sid = _object_id(subscription, 'sub_')
        reference = 'stripe-period:' + sid + ':' + str(start) + ':' + str(end)
        granted = _grant(c, uid, reference, PLANS[plan]['credits'], 'Stripe test ' + PLANS[plan]['name'] + ' paid billing period')
        credit_amount = PLANS[plan]['credits'] if granted else 0
    amount = invoice.get('amount_paid')
    currency = invoice.get('currency')
    if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0 or not isinstance(currency, str) or not re.fullmatch('[a-z]{3}', currency):
        raise ValueError('Invalid invoice amount or currency')
    c.execute('INSERT INTO billing_invoices VALUES(?,?,?,?,?,?,?,?,?)',
              (invoice_id, uid, _object_id(subscription, 'sub_'), currency, amount, credit_amount,
               int(invoice.get('created', _now())), start, end))
    return bool(credit_amount)


def webhook(db, raw_bytes, signature_header):
    _verify_signature(raw_bytes, signature_header)
    try:
        event = json.loads(raw_bytes)
    except (ValueError, UnicodeDecodeError):
        raise ValueError('Invalid webhook JSON') from None
    if not isinstance(event, dict) or event.get('livemode') is not False or event.get('account'):
        raise ValueError('Only direct-account Stripe test events are supported')
    eid = _object_id(event, 'evt_')
    kind = event.get('type', '')
    created = event.get('created')
    if not isinstance(kind, str) or isinstance(created, bool) or not isinstance(created, int) or created > _now() + 300:
        raise ValueError('Invalid webhook event')
    data = event.get('data')
    if not isinstance(data, dict):
        raise ValueError('A Stripe snapshot event is required')
    obj = data.get('object')
    if not isinstance(obj, dict):
        raise ValueError('A Stripe snapshot event is required')
    supported = {'checkout.session.completed', 'invoice.paid', 'invoice.payment_failed',
                 'customer.subscription.created', 'customer.subscription.updated',
                 'customer.subscription.deleted', 'customer.subscription.paused', 'customer.subscription.resumed'}
    # Verify/retrieve outside the control-plane write lock. The event timestamp
    # watermark prevents a delayed older event from reverting subscription state;
    # cancellation is terminal for a Stripe subscription ID.
    with db() as c:
        if c.execute('SELECT 1 FROM billing_events WHERE id=?', (eid,)).fetchone():
            return {'ok': True, 'duplicate': True}
    session = invoice = subscription = None
    if kind in supported:
        if kind == 'checkout.session.completed':
            session_id = _object_id(obj, 'cs_test_')
            session = _test_object(_stripe_request('GET', '/v1/checkout/sessions/' + session_id), session_id)
            if session.get('mode') != 'subscription' or session.get('status') != 'complete':
                raise ValueError('Checkout is not a completed subscription session')
            sid = _object_id(session.get('subscription'), 'sub_')
        elif kind.startswith('customer.subscription.'):
            sid = _object_id(obj, 'sub_')
        else:
            invoice_id = _object_id(obj, 'in_')
            invoice = _test_object(_stripe_request('GET', '/v1/invoices/' + invoice_id), invoice_id)
            sid = _subscription_id(invoice)
        subscription = _test_object(_stripe_request('GET', '/v1/subscriptions/' + sid), sid)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT 1 FROM billing_events WHERE id=?', (eid,)).fetchone():
            return {'ok': True, 'duplicate': True}
        result = 'ignored'
        if kind in supported:
            if session is not None:
                session_id = _object_id(session, 'cs_test_')
                customer = _object_id(session.get('customer'), 'cus_')
                uid = _owner(c, customer)[0]
                if session.get('client_reference_id') != uid or session.get('metadata', {}).get('studio_uid') != uid:
                    raise ValueError('Checkout ownership verification failed')
                pending = c.execute('SELECT session_id,nonce FROM billing_checkouts WHERE uid=?', (uid,)).fetchone()
                sid = _object_id(subscription, 'sub_')
                history = c.execute('SELECT uid,customer,checkout_nonce FROM billing_subscriptions WHERE id=?', (sid,)).fetchone()
                known = bool((history and history[0] == uid and history[1] == customer) or _owner(c, customer)[1] == sid)
                nonce = session.get('metadata', {}).get('studio_checkout') or subscription.get('metadata', {}).get('studio_checkout')
                current = bool(pending and pending[0] in ('', session_id) and
                               (nonce == pending[1] if nonce else not history or history[2] == pending[1]))
                if not current and not known:
                    raise ValueError('Checkout session was not initiated by this account')
                _, applied = _sync_subscription(c, subscription, created)
                if current:
                    c.execute("UPDATE billing_checkouts SET state='completed',session_id=? WHERE uid=? AND nonce=?", (session_id, uid, pending[1]))
                    result = 'subscription_synchronized' if applied else 'old_subscription_ignored'
                else:
                    result = 'historical_checkout_ignored'
            elif invoice is not None:
                uid, applies = _sync_subscription(c, subscription, created)
                if kind == 'invoice.paid':
                    # A paid historical period is still owed even when this
                    # event must not change the current subscription status.
                    result = 'credits_granted' if _invoice_grant(c, invoice, uid, subscription) else 'invoice_recorded'
                else:
                    result = 'subscription_synchronized' if applies else 'old_subscription_ignored'
            else:
                _, applied = _sync_subscription(c, subscription, created)
                result = 'subscription_synchronized' if applied else 'old_subscription_ignored'
        c.execute('INSERT INTO billing_events VALUES(?,?,?,?,?)', (eid, kind, created, _now(), result))
    return {'ok': True, 'duplicate': False, 'result': result}


def admin_summary(db):
    with db() as c:
        totals = c.execute('SELECT COUNT(*),COALESCE(SUM(balance),0),COALESCE(SUM(held),0),COALESCE(SUM(used),0) FROM billing_accounts').fetchone()
        plans = {row[0]: row[1] for row in c.execute('SELECT plan,COUNT(*) FROM billing_accounts GROUP BY plan')}
        accounts = [dict(zip(('id', 'plan', 'balance', 'reserved', 'used', 'subscription_status', 'created'), row))
                    for row in c.execute('''SELECT uid,plan,balance,held,used,subscription_status,created
                    FROM billing_accounts ORDER BY created DESC,uid LIMIT 100''')]
        revenue = [dict(currency=row[0], amount_minor_units=int(row[1]), invoices=int(row[2]), mode='stripe_test', is_real=False)
                   for row in c.execute('SELECT currency,SUM(amount_paid),COUNT(*) FROM billing_invoices GROUP BY currency')]
        events = c.execute('SELECT COUNT(*) FROM billing_events').fetchone()[0]
    return {'mode': mode(), 'accounts_count': int(totals[0]), 'balance': int(totals[1]), 'reserved': int(totals[2]),
            'used': int(totals[3]), 'plans': plans, 'accounts': accounts, 'test_revenue': revenue,
            'processed_webhooks': events, 'real_revenue': None,
            'revenue_note': 'Sandbox credits have no monetary value. Stripe test invoices are simulated payments, not revenue.'}
