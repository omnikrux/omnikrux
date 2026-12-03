import logging
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from omnikrux.config import Settings

log = logging.getLogger(__name__)


def write_private(path: Path, data: bytes) -> None:
    """Create a new file only its owner can read (never a moment with wider permissions)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(data)
    try:
        os.chmod(path, 0o600)  # some mounted volumes ignore the mode given at creation
    except OSError as exc:
        log.warning("Could not make %s readable by its owner only (%s)", path.name, exc)


def _make_key(key_file: Path) -> None:
    """Write a new key whole or not at all: a crash or a full disk never leaves a half file."""
    tmp = key_file.with_name(f".{secrets.token_hex(4)}.{key_file.name}")
    try:
        write_private(tmp, Fernet.generate_key())
        try:
            os.link(tmp, key_file)  # never replaces a key another process just made
        except FileExistsError:
            pass
        except OSError:  # a volume without hard links
            os.replace(tmp, key_file)
    finally:
        tmp.unlink(missing_ok=True)


class SecretError(Exception):
    """Raised when a secret cannot be decrypted (wrong key or tampered data)."""


class SecretBox:
    def __init__(self, key: bytes) -> None:
        self._fernet = Fernet(key)

    @classmethod
    def from_settings(cls, settings: Settings) -> "SecretBox":
        if settings.secret_key:
            return cls(settings.secret_key.encode())
        key_file = settings.data_dir / "secret.key"
        if not key_file.exists():
            settings.data_dir.mkdir(parents=True, exist_ok=True)
            _make_key(key_file)
        try:
            return cls(key_file.read_bytes().strip())
        except ValueError as exc:  # Fernet's answer to an empty or malformed key
            raise SecretError(
                f"{key_file} is empty or not a valid key. Restore it from a backup; "
                "if nothing was ever saved with it, delete it and a new key is made."
            ) from exc

    def encrypt(self, data: bytes) -> bytes:
        return self._fernet.encrypt(data)

    def decrypt(self, token: bytes) -> bytes:
        try:
            return self._fernet.decrypt(token)
        except InvalidToken as exc:
            raise SecretError("could not decrypt secret: wrong key or tampered data") from exc
