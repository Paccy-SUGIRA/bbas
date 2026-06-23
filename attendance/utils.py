import base64
import hashlib
import hmac
import json
import logging
from datetime import timedelta
from io import BytesIO

import qrcode
from django.conf import settings
from django.utils import timezone
from django.utils.timezone import is_naive

DYNAMIC_QR_VALID_SECONDS = 20
CHECKOUT_GRACE_MINUTES = 10
QR_TOKEN_VERSION = 1


def _b64_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode('ascii').rstrip('=')


def _b64_decode(value: str) -> bytes:
    padded = value + '=' * (-len(value) % 4)
    return base64.urlsafe_b64decode(padded)


def _sign_payload(payload_b64: str) -> str:
    mac = hmac.new(settings.SECRET_KEY.encode('utf-8'), payload_b64.encode('utf-8'), hashlib.sha256).digest()
    return _b64_encode(mac)


def _build_payload(session_id: str, token_type: str, now=None, lifetime_seconds=None):
    now = now or timezone.now()
    expiry = now + timedelta(seconds=lifetime_seconds or DYNAMIC_QR_VALID_SECONDS)
    payload = {
        'v': QR_TOKEN_VERSION,
        'session_id': str(session_id),
        'type': token_type,
        'expires_at': expiry.isoformat(),
    }
    payload_json = json.dumps(payload, separators=(',', ':'), sort_keys=True)
    payload_b64 = _b64_encode(payload_json.encode('utf-8'))
    signature = _sign_payload(payload_b64)
    return f"{payload_b64}.{signature}"


def build_dynamic_qr_token(session, now=None):
    token_type = get_session_qr_mode(session, now)
    if not token_type:
        return None
    return _build_payload(str(session.id), token_type, now=now)


def parse_dynamic_qr_token(token):
    if not isinstance(token, str) or '.' not in token:
        logging.getLogger(__name__).debug('parse_dynamic_qr_token: invalid format')
        return None
    payload_b64, signature = token.rsplit('.', 1)
    expected = _sign_payload(payload_b64)
    if not hmac.compare_digest(expected, signature):
        logging.getLogger(__name__).debug('parse_dynamic_qr_token: signature mismatch')
        return None
    try:
        payload_json = _b64_decode(payload_b64).decode('utf-8')
        payload = json.loads(payload_json)
    except Exception:
        logging.getLogger(__name__).debug('parse_dynamic_qr_token: payload decode/json error', exc_info=True)
        return None
    if payload.get('v') != QR_TOKEN_VERSION:
        logging.getLogger(__name__).debug('parse_dynamic_qr_token: version mismatch %s', payload.get('v'))
        return None
    if payload.get('type') not in {'CHECKIN', 'CHECKOUT'}:
        logging.getLogger(__name__).debug('parse_dynamic_qr_token: invalid type %s', payload.get('type'))
        return None
    expires_at = payload.get('expires_at')
    if not isinstance(expires_at, str):
        return None
    try:
        expires_dt = timezone.datetime.fromisoformat(expires_at)
    except Exception:
        return None
    if is_naive(expires_dt):
        expires_dt = timezone.make_aware(expires_dt)
    if timezone.now() > expires_dt:
        logging.getLogger(__name__).debug('parse_dynamic_qr_token: token expired at %s', expires_dt)
        return None
    return payload


def get_session_qr_mode(session, now=None):
    now = now or timezone.now()
    if not session:
        return None
    if session.requires_sign_out and session.expires_at:
        checkout_start = session.expires_at - timedelta(minutes=CHECKOUT_GRACE_MINUTES)
        checkout_end = session.expires_at + timedelta(minutes=CHECKOUT_GRACE_MINUTES)
        if checkout_start <= now <= checkout_end:
            return 'CHECKOUT'
        if now <= session.expires_at:
            return 'CHECKIN'
        return None
    if session.expires_at and session.is_active and now <= session.expires_at:
        return 'CHECKIN'
    return None


def build_dynamic_qr_data_uri(session, now=None):
    token = build_dynamic_qr_token(session, now=now)
    if not token:
        return None
    img = qrcode.make(token)
    buf = BytesIO()
    img.save(buf, format='PNG')
    data = base64.b64encode(buf.getvalue()).decode('ascii')
    return f"data:image/png;base64,{data}"
