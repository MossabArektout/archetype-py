class DomainError(Exception):
    """A business rule refused the operation. Views turn it into a 4xx response."""


class NotFound(DomainError):
    """The requested object does not exist, or the caller may not see it."""
