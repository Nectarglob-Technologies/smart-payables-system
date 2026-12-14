"""Fake penny-drop service: says who holds the accounts in our test data.

- The vendors' accounts from the fake BC -> the vendor's own name.
- 99887766554433 / SPTB0000999 (the "new bank account" on sample X-BANK) -> a different
  firm: looks like fraud.
- Anything else -> account not found.
"""

import hashlib

from app.integrations.bank.base import BankCheck
from app.integrations.bc.fake import BANK_ACCOUNTS, VENDORS

FRAUD_ACCOUNTS = {("99887766554433", "SPTB0000999"): "R K ENTERPRISES"}


class FakeBankVerifier:
    provider = "fake"

    def __init__(self) -> None:
        names = {number: name for number, name, *_ in VENDORS}
        self._holders = {
            (acc, ifsc): names[vendor].upper() for vendor, _bank, acc, ifsc in BANK_ACCOUNTS
        }
        self._holders.update(FRAUD_ACCOUNTS)

    def verify(self, account_no: str, ifsc: str) -> BankCheck:
        reference = (
            "FAKE-" + hashlib.sha256(f"{account_no}|{ifsc}".encode()).hexdigest()[:10].upper()
        )
        name = self._holders.get((account_no, ifsc.upper()))
        if name is None:
            return BankCheck(
                "failed", None, reference, "Account not found at the bank", {"fake": True}
            )
        return BankCheck(
            "success", name, reference, "Re 1 credited; account is active", {"fake": True}
        )
