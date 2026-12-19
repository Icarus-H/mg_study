import hashlib
import hmac
import secrets


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    result = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600_000)
    return f"pbkdf2_sha256$600000${salt}${result.hex()}"


def matches(password, encoded):
    parts = encoded.split("$")
    return len(parts) == 4 and hmac.compare_digest(
        hash_password(password, parts[2]), encoded
    )
