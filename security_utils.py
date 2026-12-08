MODULE_VERSION = "5.1"
import hashlib
import hmac
import os
import secrets


def _secret(name: str) -> str:
    try:
        import streamlit as st
        v = str(st.secrets.get(name, '')).strip()
        if v:
            return v
    except Exception:
        pass
    return os.getenv(name, '').strip()


def hash_password(plain: str) -> str:
    salt = secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac('sha256', plain.encode(), salt.encode(), 120_000).hex()
    return f'pbkdf2${salt}${digest}'


def verify_password(stored, supplied) -> bool:
    """Accepts pbkdf2$salt$hash (recommended), sha256 hex (contributors), or legacy plain text."""
    stored, supplied = str(stored or ''), str(supplied or '')
    if not stored or not supplied:
        return False
    if stored.startswith('pbkdf2$'):
        _, salt, digest = stored.split('$', 2)
        calc = hashlib.pbkdf2_hmac('sha256', supplied.encode(), salt.encode(), 120_000).hex()
        return hmac.compare_digest(calc, digest)
    if len(stored) == 64 and all(c in '0123456789abcdef' for c in stored.lower()):
        return hmac.compare_digest(hashlib.sha256(supplied.encode()).hexdigest(), stored.lower())
    return hmac.compare_digest(stored, supplied)


def default_admin_entry() -> dict:
    """No more admin/admin123. Set ADMIN_PASSWORD in Streamlit secrets; without it
    the fallback admin gets a random password nobody knows (use the Users tab)."""
    pwd = _secret('ADMIN_PASSWORD') or _stable_random('admin')
    return {"password": pwd, "role": "admin", "allowed_pages": ["all"], "last_login": "N/A",
            "expiry_date": "2099-12-31", "status": "active"}


_PROCESS_RANDOM = {}


def _stable_random(name: str) -> str:
    return _PROCESS_RANDOM.setdefault(name, secrets.token_urlsafe(18))


def default_download_code() -> str:
    """No more public 'premium2026': set DOWNLOAD_CODE in Streamlit secrets (or Admin -> Settings)."""
    return _secret('DOWNLOAD_CODE') or _stable_random('download')
