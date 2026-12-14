from __future__ import annotations

import csv
import datetime
import os
import re
from decimal import Decimal
from typing import Any, NamedTuple

from beancount.core import data, flags
from beancount.core.amount import Amount
from beangulp.importers import csvbase

HEADER = [
    "Date",
    "Time",
    "Time Zone",
    "Description",
    "Currency",
    "Gross",
    "Fee",
    "Net",
    "Balance",
    "Transaction ID",
    "From Email Address",
    "Name",
    "Bank Name",
    "Bank Account",
    "Shipping and Handling Amount",
    "Sales Tax",
    "Invoice ID",
    "Reference Txn ID",
]
DOWNLOADED_NAME = re.compile(
    r"-CSR-(?P<start>\d{8})\d{6}-(?P<end>\d{8})(?P<until>\d{6})-\d{14}"
    r"(?!\d).*\.csv$",
    re.IGNORECASE,
)
ARCHIVED_NAME = re.compile(
    r"^(?P<end>\d{4}-\d{2}-\d{2})\..+?-from-(?P<start>\d{4}-\d{2}-\d{2})"
    r"(?:-until-(?P<until>\d{6}))?\.csv$",
    re.IGNORECASE,
)
END_OF_DAY = "235959"
DAY = datetime.timedelta(days=1)
THOUSANDS_SEPARATORS = {".": ",", ",": ". \u00a0\u202f"}
WITHOUT_CENTS = frozenset({"HUF", "JPY", "TWD"})
CURRENCY = re.compile(r"[A-Z]{3}")


class _Statement(NamedTuple):
    start: datetime.date
    end: datetime.date
    until: str
    last_whole_day: datetime.date


def _day(digits: str) -> datetime.date:
    digits = digits.replace("-", "")
    return datetime.date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))


def _statement(filepath: str) -> _Statement | None:
    basename = os.path.basename(filepath)
    match = DOWNLOADED_NAME.search(basename) or ARCHIVED_NAME.match(basename)
    if not match:
        return None
    until = match["until"] or END_OF_DAY
    try:
        start = _day(match["start"])
        end = _day(match["end"])
        last_whole_day = end if until == END_OF_DAY else end - DAY
    except (ValueError, OverflowError):
        return None
    return _Statement(start, end, until, last_whole_day)


def _check_cents(row: Any) -> None:
    if row.currency in WITHOUT_CENTS:
        return
    for amount in (row.gross, row.fee, row.amount, row.balance):
        if amount.as_tuple().exponent == 0:
            raise ValueError(f"{row.currency} amount without cents: {amount}")


def _funded_in_full(rows: list[Any]) -> frozenset[str]:
    payments = {
        (row.paypal_id, row.date, row.time): (row.amount, row.currency) for row in rows
    }
    funded = set()
    for row in rows:
        payment = (row.paypal_reference, row.date, row.time)
        if row.amount > 0 and payments.get(payment) == (-row.amount, row.currency):
            funded |= {row.paypal_id, row.paypal_reference}
    return frozenset(funded)


class _Text(csvbase.Column):
    """A text column, its whitespace collapsed onto one line."""

    def parse(self, value: str) -> str:
        return " ".join(value.split())


class _Currency(csvbase.Column):
    """A currency column, an ISO 4217 code such as ``EUR``."""

    def parse(self, value: str) -> str:
        if not CURRENCY.fullmatch(value):
            raise ValueError(f"not a currency: {value!r}")
        return value


class _Money(csvbase.Column):
    """An amount column, ``-1,234.56`` or with a decimal comma ``-1.234,56``."""

    def __init__(self, name: str, decimal_mark: str = ".") -> None:
        super().__init__(name)
        separators = THOUSANDS_SEPARATORS[decimal_mark]
        self.decimal_mark = decimal_mark
        self.separators = re.compile(f"[{re.escape(separators)}]")
        self.pattern = re.compile(
            rf"-?(\d{{1,3}}({self.separators.pattern}\d{{3}})+|\d+)"
            rf"({re.escape(decimal_mark)}\d{{2}})?"
        )

    def parse(self, value: str) -> Decimal:
        value = value.strip()
        if not self.pattern.fullmatch(value):
            raise ValueError(f"not an amount of money: {value!r}")
        return Decimal(self.separators.sub("", value).replace(self.decimal_mark, "."))


class StatementImporter(csvbase.Importer):
    """PayPal's "Statements - monthly and custom" CSV, one transaction per row.

    The export's headers must be in English. Its date format and decimal
    mark follow the account's country, so they are options.

    Args:
        account: The account the PayPal balance is booked to.
        account_id: The PayPal account ID that prefixes the export's file
            name. Given, only that account's exports are identified, for
            ledgers with more than one PayPal account.
        flag: The flag extracted transactions carry.
        fees: Book each fee to this account as a second posting. Without it
            the fee is only metadata, and each transaction has one posting.
        balances: Assert the balance the export ends on, the day after its
            last row, unless the export ends partway through that row's day.
        ignore_funded: Skip a payment a card or bank deposit funds in full,
            and the deposit, for ledgers that book the payment from the
            card or bank account it is charged to.
        date_format: The ``strptime`` format of the Date column.
        decimal_mark: ``"."`` for amounts like ``1,234.56``, ``","`` for
            amounts like ``1.234,56`` or ``1 234,56``.
    """

    encoding = "utf-8-sig"
    comments = None
    order = csvbase.Order.ASCENDING

    time = _Text("Time")
    narration = _Text("Description")
    currency = _Currency("Currency")
    gross = _Money("Gross")
    fee = _Money("Fee")
    amount = _Money("Net")
    balance = _Money("Balance")
    paypal_id = _Text("Transaction ID")
    counterparty_email = _Text("From Email Address")
    payee = _Text("Name")
    bank_name = _Text("Bank Name")
    bank_account = _Text("Bank Account")
    invoice = _Text("Invoice ID")
    paypal_reference = _Text("Reference Txn ID")

    def __init__(  # noqa: PLR0913
        self,
        account: str,
        *,
        account_id: str | None = None,
        flag: str = flags.FLAG_WARNING,
        fees: str | None = None,
        balances: bool = True,
        ignore_funded: bool = False,
        date_format: str = "%d.%m.%Y",
        decimal_mark: str = ".",
    ) -> None:
        if decimal_mark not in THOUSANDS_SEPARATORS:
            raise ValueError(f"decimal_mark must be '.' or ',', not {decimal_mark!r}")
        super().__init__(account, "EUR", flag)
        self.columns = {
            **type(self).columns,
            "date": csvbase.Date("Date", date_format),
            **{
                key: _Money(*column.names, decimal_mark=decimal_mark)
                for key, column in type(self).columns.items()
                if isinstance(column, _Money)
            },
        }
        self.account_id = account_id
        self.fees = fees
        self.balances = balances
        self.ignore_funded = ignore_funded
        self._funded: frozenset[str] = frozenset()

    @property
    def name(self) -> str:
        return f"paypal.{self.account_id[-4:]}" if self.account_id else "paypal"

    def identify(self, filepath: str) -> bool:
        if not filepath.lower().endswith(".csv"):
            return False
        if self.account_id and not self._names_own_account(filepath):
            return False
        try:
            with open(filepath, encoding=self.encoding, newline="") as f:
                return next(csv.reader(f), None) == HEADER
        except (OSError, UnicodeDecodeError, csv.Error):
            return False

    def _names_own_account(self, filepath: str) -> bool:
        basename = os.path.basename(filepath)
        archived = rf"\d{{4}}-\d{{2}}-\d{{2}}\.{re.escape(self.name)}[.-]"
        return basename.startswith(f"{self.account_id}-") or bool(
            re.match(archived, basename)
        )

    def date(self, filepath: str) -> datetime.date | None:
        statement = _statement(filepath)
        if statement:
            return statement.end
        return max((row.date for row in self.read(filepath) if row), default=None)

    def filename(self, filepath: str) -> str:
        statement = _statement(filepath)
        if statement:
            until = "" if statement.until == END_OF_DAY else f"-until-{statement.until}"
            return f"{self.name}-from-{statement.start.isoformat()}{until}.csv"
        return f"{self.name}.csv"

    def metadata(self, filepath: str, lineno: int, row: Any) -> data.Meta:
        meta = super().metadata(filepath, lineno, row)
        for key in (
            "time",
            "paypal_id",
            "paypal_reference",
            "counterparty_email",
            "invoice",
            "bank_name",
            "bank_account",
        ):
            if value := getattr(row, key):
                meta[key.replace("_", "-")] = value
        if row.fee:
            meta["gross"] = f"{row.gross} {row.currency}"
            meta["fee"] = f"{row.fee} {row.currency}"
        return meta

    def finalize(self, txn: data.Transaction, row: Any) -> data.Transaction | None:
        _check_cents(row)
        if row.paypal_id in self._funded:
            return None
        txn = txn._replace(payee=txn.payee or None)
        if self.fees and row.fee:
            fee = data.Posting(
                self.fees, Amount(-row.fee, row.currency), None, None, None, None
            )
            txn = txn._replace(postings=[*txn.postings, fee])
        return txn

    def extract(self, filepath: str, existing: data.Entries) -> data.Entries:
        rows = [row for row in self.read(filepath) if row]
        self._funded = _funded_in_full(rows) if self.ignore_funded else frozenset()
        statement = _statement(filepath)
        return [
            e
            for e in super().extract(filepath, existing)
            if not isinstance(e, data.Balance)
            or (
                self.balances
                and (statement is None or e.date <= statement.last_whole_day + DAY)
            )
        ]

    def cmp(self, entry: data.Directive, existing: data.Directive) -> bool:
        if isinstance(entry, data.Transaction):
            return (
                isinstance(existing, data.Transaction)
                and "paypal-id" in entry.meta
                and entry.meta["paypal-id"] == existing.meta.get("paypal-id")
            )
        return (
            isinstance(entry, data.Balance)
            and isinstance(existing, data.Balance)
            and (entry.date, entry.account, entry.amount)
            == (existing.date, existing.account, existing.amount)
        )
