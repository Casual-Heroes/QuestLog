"""Explicit user-facing input errors shared by game APIs."""


class PublicInputError(ValueError):
    """A deliberate validation response with a caller-safe message."""

    def __init__(self, public_message: str):
        super().__init__(public_message)
        self.public_message = public_message



class PublicPermissionError(PermissionError):
    """An intentional permission denial that is safe to return to the caller."""

    def __init__(self, public_message: str):
        super().__init__(public_message)
        self.public_message = public_message


def public_validation_message(error: Exception, fallback: str) -> str:
    """Use deliberately authored messages and conceal unexpected diagnostics."""
    if isinstance(error, (PublicInputError, PublicPermissionError)):
        return error.public_message
    return fallback
