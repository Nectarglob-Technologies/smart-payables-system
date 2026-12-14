"""What a bank account verification (penny drop) returns, and the provider interface."""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class BankCheck:
    status: Literal["success", "failed", "error"]
    name_at_bank: str | None
    reference: str
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class BankVerifier(Protocol):
    def verify(self, account_no: str, ifsc: str) -> BankCheck: ...
