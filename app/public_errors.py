"""Explicit user-facing input errors shared by game APIs."""


class PublicInputError(ValueError):
    """A deliberate validation response with a caller-safe message."""

    def __init__(self, public_message: str):
        super().__init__(public_message)
        self.public_message = public_message
