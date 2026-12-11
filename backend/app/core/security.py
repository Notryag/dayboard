"""Password hashing and token digests shared by authentication services."""

from hashlib import sha256

from pwdlib import PasswordHash

password_hasher = PasswordHash.recommended()


def token_digest(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()
