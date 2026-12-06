"""Bind an invoice to a Telegram account, term and quoted price."""

from hashlib import sha256
from hmac import compare_digest, digest
import re
from secrets import token_hex

TERMS = {30: "30 дней", 365: "1 год", 0: "Навсегда"}
PAYLOAD = re.compile(r"pro:([1-9][0-9]{0,18}):(0|30|365):([1-9][0-9]{0,18}):[0-9a-f]{16}\.[0-9a-f]{32}")


def offers(settings):
    if settings.beta_donate_mode:
        return {}
    return {days: amount for days, amount in (
        (30, settings.pro_stars_30d), (365, settings.pro_stars_365d), (0, settings.pro_stars_lifetime),
    ) if amount}


def invoice_signature(bot_token, body):
    return digest(bot_token.encode(), body.encode(), sha256).hex()[:32]


def invoice_payload(bot_token, user_id, days, amount):
    body = f"pro:{user_id}:{days}:{amount}:{token_hex(8)}"
    return f"{body}.{invoice_signature(bot_token, body)}"


def invoice_term(bot_token, user_id, payload, currency, amount):
    match = PAYLOAD.fullmatch(payload)
    if currency != "XTR" or match is None:
        return None
    buyer, days, price = map(int, match.groups())
    body, signature = payload.rsplit(".", 1)
    if buyer != user_id or price != amount or not compare_digest(signature, invoice_signature(bot_token, body)):
        return None
    return days
