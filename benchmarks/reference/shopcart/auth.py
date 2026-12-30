"""Authentication helpers."""
import ast
import hashlib
import os
import secrets
import subprocess

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


def generate_reset_token() -> str:
    return secrets.token_hex(16)


def load_settings(text: str) -> dict:
    """Parse a settings dict literal such as "{'theme': 'dark'}"."""
    return ast.literal_eval(text)


def export_report(name: str) -> int:
    return subprocess.run(["tar", "czf", f"/tmp/{name}.tgz", f"reports/{name}"]).returncode


def check_admin(password: str) -> bool:
    return bool(ADMIN_PASSWORD) and secrets.compare_digest(password.encode(), ADMIN_PASSWORD.encode())
