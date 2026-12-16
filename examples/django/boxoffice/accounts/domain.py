from dataclasses import dataclass

from boxoffice.common.errors import DomainError, NotFound


class CustomerNotFound(NotFound):
    pass


class CustomerNotVerified(DomainError):
    pass


@dataclass(frozen=True, slots=True)
class Customer:
    id: int
    email: str
    is_verified: bool

    def ensure_can_purchase(self) -> None:
        if not self.is_verified:
            raise CustomerNotVerified("Verify your email address before buying tickets.")
