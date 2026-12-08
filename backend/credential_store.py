import json
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class CredentialStoreError(ValueError):
    pass


def _validate_key(key: str, source: str) -> Fernet:
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise CredentialStoreError(f"The registrar credential encryption key in {source} is invalid") from exc


def _read_persistent_key(path: Path) -> str:
    try:
        key = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        raise
    except (OSError, UnicodeError) as exc:
        raise CredentialStoreError(
            f"Unable to read the registrar credential encryption key from {path}"
        ) from exc
    if not key:
        raise CredentialStoreError(f"The registrar credential encryption key file {path} is empty")
    _validate_key(key, str(path))
    return key


def _create_or_read_persistent_key(path: Path, candidate: str) -> str:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _read_persistent_key(path)
    except OSError as exc:
        raise CredentialStoreError(
            f"Unable to create the registrar credential encryption key in {path.parent}"
        ) from exc

    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as key_file:
            key_file.write(candidate)
            key_file.flush()
            os.fsync(key_file.fileno())
    except OSError as exc:
        try:
            path.unlink(missing_ok=True)
        except OSError as cleanup_error:
            raise CredentialStoreError(
                f"Unable to save the registrar credential encryption key to {path}; "
                "the incomplete key file could not be removed"
            ) from cleanup_error
        raise CredentialStoreError(
            f"Unable to save the registrar credential encryption key to {path}"
        ) from exc
    return candidate


def _persistent_key_path() -> Path:
    return Path(os.environ.get("DATA_DIR", "/data")) / "domain-credentials.key"


def _encryption_key() -> str:
    path = _persistent_key_path()
    configured_key = os.environ.get("DOMAIN_CREDENTIALS_ENCRYPTION_KEY", "").strip()
    if configured_key:
        _validate_key(configured_key, "DOMAIN_CREDENTIALS_ENCRYPTION_KEY")
        try:
            stored_key = _read_persistent_key(path)
        except FileNotFoundError:
            stored_key = _create_or_read_persistent_key(path, configured_key)
        if stored_key != configured_key:
            raise CredentialStoreError(
                "DOMAIN_CREDENTIALS_ENCRYPTION_KEY does not match the key in "
                f"{path}; remove the environment override or restore the matching key"
            )
        return stored_key

    try:
        return _read_persistent_key(path)
    except FileNotFoundError:
        pass
    return _create_or_read_persistent_key(path, new_fernet_key())


def _cipher() -> Fernet:
    return _validate_key(_encryption_key(), "persistent storage")


def encrypt_credentials(credentials: dict[str, str]) -> str:
    try:
        payload = json.dumps(credentials, separators=(",", ":"), ensure_ascii=True)
        return _cipher().encrypt(payload.encode("utf-8")).decode("ascii")
    except (TypeError, UnicodeError) as exc:
        raise CredentialStoreError("Registrar credentials could not be encrypted") from exc


def decrypt_credentials(value: str) -> dict[str, str]:
    try:
        payload = _cipher().decrypt(value.encode("ascii"))
        credentials = json.loads(payload)
    except (InvalidToken, UnicodeError, json.JSONDecodeError) as exc:
        raise CredentialStoreError(
            "Could not decrypt registrar credentials; check the encryption key"
        ) from exc
    if not isinstance(credentials, dict) or any(
        not isinstance(key, str) or not isinstance(secret, str)
        for key, secret in credentials.items()
    ):
        raise CredentialStoreError("Stored registrar credentials are invalid")
    return credentials


def new_fernet_key() -> str:
    return Fernet.generate_key().decode("ascii")


def credentials_key_configured() -> bool:
    try:
        _cipher()
    except CredentialStoreError:
        return False
    return True
