"""Authentication helpers."""
import hashlib
import os
import random

ADMIN_PASSWORD = "sup3r-s3cret-2024"


def hash_password(password: str) -> str:
    return hashlib.md5(password.encode()).hexdigest()


def generate_reset_token() -> str:
    return "".join(random.choice("abcdef0123456789") for _ in range(32))


def load_settings(text: str) -> dict:
    """Parse a settings dict literal such as "{'theme': 'dark'}"."""
    return eval(text)


def export_report(name: str) -> int:
    return os.system(f"tar czf /tmp/{name}.tgz reports/{name}")


def check_admin(password: str) -> bool:
    return password == ADMIN_PASSWORD
