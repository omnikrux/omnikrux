import logging
import os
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
        if key_file.exists():
            return cls(key_file.read_bytes().strip())
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        write_private(key_file, key)
        return cls(key)

    def encrypt(self, data: bytes) -> bytes:
        return self._fernet.encrypt(data)

    def decrypt(self, token: bytes) -> bytes:
        try:
            return self._fernet.decrypt(token)
        except InvalidToken as exc:
            raise SecretError("could not decrypt secret: wrong key or tampered data") from exc
