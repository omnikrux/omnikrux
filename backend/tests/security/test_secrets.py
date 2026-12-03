import os
import stat

import pytest
from cryptography.fernet import Fernet

from omnikrux.config import Settings
from omnikrux.security.secrets import SecretBox, SecretError, write_private


def test_round_trip(tmp_path):
    box = SecretBox.from_settings(Settings(data_dir=tmp_path))
    assert box.decrypt(box.encrypt(b"kubeconfig")) == b"kubeconfig"


def test_generated_key_is_persisted_and_reused(tmp_path):
    token = SecretBox.from_settings(Settings(data_dir=tmp_path)).encrypt(b"x")
    assert (tmp_path / "secret.key").exists()
    assert SecretBox.from_settings(Settings(data_dir=tmp_path)).decrypt(token) == b"x"


def test_explicit_key_wins_and_wrong_key_fails(tmp_path):
    k1, k2 = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    token = SecretBox.from_settings(Settings(data_dir=tmp_path, secret_key=k1)).encrypt(b"x")
    with pytest.raises(SecretError):
        SecretBox.from_settings(Settings(data_dir=tmp_path, secret_key=k2)).decrypt(token)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_new_key_file_is_never_readable_by_others(tmp_path):
    old = os.umask(0)
    try:
        SecretBox.from_settings(Settings(data_dir=tmp_path))
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "secret.key").stat().st_mode) == 0o600


def test_write_private_never_replaces_a_file(tmp_path):
    (tmp_path / "k").write_bytes(b"old")
    with pytest.raises(FileExistsError):
        write_private(tmp_path / "k", b"new")
    assert (tmp_path / "k").read_bytes() == b"old"


def test_the_key_file_is_created_private_even_where_chmod_fails(tmp_path, monkeypatch, caplog):
    """SA-22: the file is born 0o600; a volume that refuses chmod only costs a warning."""
    modes = []
    real_open = os.open

    def recording_open(path, flags, mode=0o777):
        modes.append(mode)
        return real_open(path, flags, mode)

    def refuse(*args, **kwargs):
        raise PermissionError("not supported")

    monkeypatch.setattr(os, "open", recording_open)
    monkeypatch.setattr(os, "chmod", refuse)
    with caplog.at_level("WARNING"):
        SecretBox.from_settings(Settings(data_dir=tmp_path))
    assert modes == [0o600]
    assert (tmp_path / "secret.key").read_bytes()
    assert "secret.key readable by its owner only" in caplog.text


@pytest.mark.parametrize("content", [b"", b"not a key"])
def test_a_broken_key_file_gives_a_plain_message(tmp_path, content):
    (tmp_path / "secret.key").write_bytes(content)
    with pytest.raises(SecretError, match="secret.key"):
        SecretBox.from_settings(Settings(data_dir=tmp_path))


def test_a_failed_key_write_leaves_no_key_file(tmp_path, monkeypatch):
    real_fdopen = os.fdopen

    class FullDisk:
        def __init__(self, fd, mode):
            self._file = real_fdopen(fd, mode)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._file.close()

        def write(self, data):
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fdopen", FullDisk)
    with pytest.raises(OSError):
        SecretBox.from_settings(Settings(data_dir=tmp_path))
    monkeypatch.undo()
    assert not (tmp_path / "secret.key").exists()
    assert SecretBox.from_settings(Settings(data_dir=tmp_path))  # the next start makes a key
