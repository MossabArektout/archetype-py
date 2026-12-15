from dataclasses import dataclass
from enum import StrEnum

from boxoffice.common.errors import DomainError
from boxoffice.common.money import Money


class PaymentDeclined(DomainError):
    pass


class PaymentStatus(StrEnum):
    SUCCEEDED = "succeeded"
    DECLINED = "declined"


@dataclass(frozen=True, slots=True)
class Payment:
    reference: str
    amount: Money
    status: PaymentStatus
    provider_reference: str = ""
