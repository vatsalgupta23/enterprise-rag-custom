"""Password hashing with Argon2id."""

from threading import BoundedSemaphore

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH, MAX_LENGTH = 12, 128

_hasher = PasswordHasher()
# Each hash uses 64 MB, so a burst of logins must not all run at once.
_slots = BoundedSemaphore(3)
_decoy = _hasher.hash("no account uses this")


def hash_password(password: str) -> str:
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        raise ValueError(f"Passwords must be {MIN_LENGTH} to {MAX_LENGTH} characters")
    with _slots:
        return _hasher.hash(password)


def verify_password(password: str, stored: str | None) -> bool:
    """With no stored hash, does the same work, so timing does not reveal unknown emails."""
    with _slots:
        try:
            return _hasher.verify(stored or _decoy, password) and stored is not None
        except (VerificationError, InvalidHashError):
            return False
