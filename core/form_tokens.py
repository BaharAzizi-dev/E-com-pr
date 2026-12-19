"""One-shot hidden tokens for create forms (Phase 10 double-click hardening).

A double-clicked submit button sends the same form twice. Money and order
forms already have idempotency keys or state guards; the simple create forms
(cart add, product create/edit, image upload, category create) use a random
hidden token per rendered form. The first successful use is remembered in the
signed session; a replay of the same token is a no-op redirect. A POST without
a token (older clients/forms) still works as before, so this is a double-click
guard, not a security boundary (CSRF remains the security control).
"""
import uuid

SESSION_KEY = 'form_once_tokens'
MAX_TOKENS = 40


def new_token():
    return uuid.uuid4().hex


def is_replayed(request, token):
    token = str(token or '').strip()
    if not token:
        return False
    used = request.session.get(SESSION_KEY) or []
    return token in used


def remember(request, token):
    token = str(token or '').strip()
    if not token:
        return
    used = list(request.session.get(SESSION_KEY) or [])
    if token not in used:
        used.append(token)
    request.session[SESSION_KEY] = used[-MAX_TOKENS:]
