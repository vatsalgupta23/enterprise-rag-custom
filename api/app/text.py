"""Small text helpers shared by reading, splitting and searching."""

# For text people send. The database cannot store the NUL character.
STORABLE = r"^[^\x00]*$"


def estimate_tokens(text: str) -> int:
    """A deliberately high guess, so a real limit is never crossed by accident.

    English runs at about 4 characters a token. Hindi and other scripts use far more tokens.
    """
    plain = sum(character.isascii() for character in text)
    return plain // 3 + (len(text) - plain) + 1
