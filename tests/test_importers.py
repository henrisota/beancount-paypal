import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from beancount.core import data
from beancount.core.amount import Amount
from beangulp import archive, testing
from beangulp.extract import DUPLICATE

from beancount_paypal import StatementImporter

DATA = Path(__file__).parent / "data"
EXPORT = DATA / "2025-03-14.paypal.csv"
HEADER_LINE = EXPORT.read_text(encoding="utf-8-sig").splitlines()[0]
EXPORT_ROWS = EXPORT.read_text(encoding="utf-8-sig").splitlines()[1:]
IMPORTER = StatementImporter("Assets:PayPal")
DOCUMENTS = sorted(p.name for p in DATA.iterdir() if p.suffix != ".beancount")
BALANCE_REPORT_HEADER = (
    '"RH","Report Name","Report Status","Report Start Date and Time",'
    '"Report End Date and Time","Report Generation Date and Time","Hierarchy",'
    '"Timezone"'
)


ROW = {
    "date": "15.03.2025",
    "time": "10:00:00",
    "time_zone": "Europe/Berlin",
    "description": "Payment Received",
    "currency": "EUR",
    "gross": "10.00",
    "fee": "-0.55",
    "net": "9.45",
    "balance": "9.45",
    "paypal_id": "TEST0000000000101",
    "email": "buyer@example.com",
    "name": "Some Buyer",
    "bank_name": "",
    "bank_account": "",
    "shipping": "0.00",
    "sales_tax": "0.00",
    "invoice": "",
    "reference": "",
}


def row(**cells: str) -> str:
    unknown = cells.keys() - ROW.keys()
    assert not unknown, f"no such column: {unknown}"
    values = {**ROW, **cells}.values()
    return ",".join('"' + value.replace('"', '""') + '"' for value in values)


def export(directory: Path, name: str, *rows: str) -> Path:
    path = directory / name
    path.write_text("\n".join([HEADER_LINE, *rows]) + "\n", encoding="utf-8-sig")
    return path


def statement(directory: Path, start: str, end: str, *rows: str, until: str) -> Path:
    name = f"ABCDEFGH12345-CSR-{start}000000-{end}{until}-{end}235959.CSV"
    return export(directory, name, *(rows or EXPORT_ROWS))


def archived(importer: StatementImporter, directory: Path, downloaded: Path) -> Path:
    path = directory / "documents" / archive.filepath(importer, str(downloaded))
    path.parent.mkdir(parents=True)
    path.write_bytes(downloaded.read_bytes())
    return path


def transactions(entries: data.Entries) -> list[data.Transaction]:
    return [e for e in entries if isinstance(e, data.Transaction)]


def balances(entries: data.Entries) -> list[tuple[str, str]]:
    return [
        (e.date.isoformat(), str(e.amount))
        for e in entries
        if isinstance(e, data.Balance)
    ]


def extract(path: Path, importer: StatementImporter = IMPORTER) -> data.Entries:
    return importer.extract(str(path), [])


def new_entries(entries: data.Entries, recorded: data.Entries) -> data.Entries:
    IMPORTER.deduplicate(entries, recorded)
    return [e for e in entries if DUPLICATE not in e.meta]


@pytest.mark.parametrize("document", DOCUMENTS)
def test_extract(document: str) -> None:
    path = str(DATA / document)
    assert IMPORTER.identify(path)
    expected = f"{path}.beancount"
    assert not testing.compare_expected(expected, *testing.run_importer(IMPORTER, path))


def test_a_repeated_export_is_entirely_duplicate() -> None:
    recorded = extract(EXPORT)
    assert new_entries(extract(EXPORT), recorded) == []


def test_a_new_transaction_next_to_recorded_ones_is_not_duplicate(
    tmp_path: Path,
) -> None:
    path = export(tmp_path, "a.csv", *EXPORT_ROWS, row())
    fresh = new_entries(extract(path), extract(EXPORT))
    assert [e.meta["paypal-id"] for e in transactions(fresh)] == ["TEST0000000000101"]


@pytest.mark.parametrize(
    "change",
    [
        {"amount": Amount(Decimal("99.00"), "EUR")},
        {"date": datetime.date(2025, 3, 16)},
        {"account": "Assets:PayPal:Other"},
    ],
    ids=["amount", "date", "account"],
)
def test_a_differing_balance_assertion_is_not_duplicate(change: dict) -> None:
    recorded = extract(EXPORT)
    [balance] = [e for e in extract(EXPORT) if isinstance(e, data.Balance)]
    assert new_entries([balance._replace(**change)], recorded) != []


def test_a_row_carries_its_details_as_metadata(tmp_path: Path) -> None:
    path = export(
        tmp_path,
        "a.csv",
        row(
            gross="1,000.00",
            fee="-34.90",
            net="965.10",
            balance="1,234.50",
            bank_name="Musterbank",
            bank_account="XXXX-0001",
            invoice="INV-7",
            reference="TEST0000000000102",
        ),
    )
    [txn] = transactions(extract(path))
    assert [str(p.units) for p in txn.postings] == ["965.10 EUR"]
    assert {k: v for k, v in txn.meta.items() if k not in ("filename", "lineno")} == {
        "time": "10:00:00",
        "paypal-id": "TEST0000000000101",
        "paypal-reference": "TEST0000000000102",
        "counterparty-email": "buyer@example.com",
        "invoice": "INV-7",
        "bank-name": "Musterbank",
        "bank-account": "XXXX-0001",
        "gross": "1000.00 EUR",
        "fee": "-34.90 EUR",
    }
    assert balances(extract(path)) == [("2025-03-16", "1234.50 EUR")]


def test_each_currency_in_an_export_gets_its_own_balance_assertion(
    tmp_path: Path,
) -> None:
    path = export(
        tmp_path,
        "a.csv",
        row(),
        row(
            time="11:00:00",
            currency="USD",
            gross="20.00",
            fee="0.00",
            net="20.00",
            balance="20.00",
            paypal_id="TEST0000000000108",
        ),
        row(
            date="16.03.2025",
            gross="5.00",
            fee="0.00",
            net="5.00",
            balance="14.45",
            paypal_id="TEST0000000000109",
        ),
    )
    assert balances(extract(path)) == [
        ("2025-03-17", "14.45 EUR"),
        ("2025-03-16", "20.00 USD"),
    ]


def test_a_row_without_a_name_has_no_payee(tmp_path: Path) -> None:
    [txn] = transactions(extract(export(tmp_path, "a.csv", row(name=""))))
    assert txn.payee is None


def test_text_spanning_lines_stays_on_one_line(tmp_path: Path) -> None:
    path = export(tmp_path, "a.csv", row(name="Mallory\n;\n2025-01-01 open X"))
    [txn] = transactions(extract(path))
    assert txn.payee == "Mallory ; 2025-01-01 open X"


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "1E+3", "12"])
def test_an_amount_that_is_not_money_is_refused(tmp_path: Path, amount: str) -> None:
    path = export(tmp_path, "a.csv", row(net=amount))
    with pytest.raises(ValueError, match="amount"):
        extract(path)


@pytest.mark.parametrize("currency", ["EUR @ 2 USD", "eur", "", "EUR\n2025-01-01"])
def test_a_currency_that_is_not_one_is_refused(tmp_path: Path, currency: str) -> None:
    path = export(tmp_path, "a.csv", row(currency=currency))
    with pytest.raises(ValueError, match="currency"):
        extract(path)


@pytest.mark.parametrize(
    ("net", "balance", "decimal_mark", "expected"),
    [
        ("-2,246", "10,396", ".", ("-2246 JPY", "10396 JPY")),
        ("-2.246", "10.396", ",", ("-2246 JPY", "10396 JPY")),
        ("250,000.00", "250,000.00", ".", ("250000.00 JPY", "250000.00 JPY")),
    ],
    ids=["without-cents", "decimal-comma", "with-cents"],
)
def test_yen_amounts_may_come_without_cents(
    tmp_path: Path, net: str, balance: str, decimal_mark: str, expected: tuple
) -> None:
    importer = StatementImporter("Assets:PayPal", decimal_mark=decimal_mark)
    cells = {"currency": "JPY", "gross": net, "fee": "0", "net": net}
    path = export(tmp_path, "a.csv", row(**cells, balance=balance))
    entries = extract(path, importer)
    [txn] = transactions(entries)
    assert (str(txn.postings[0].units), balances(entries)[0][1]) == expected


def test_euro_amounts_without_cents_are_refused(tmp_path: Path) -> None:
    path = export(tmp_path, "a.csv", row(gross="10", fee="0", net="10", balance="10"))
    with pytest.raises(ValueError, match="EUR"):
        extract(path)


@pytest.mark.parametrize(
    ("net", "expected"),
    [("1.199,66", "1199.66"), ("-203\u00a0844,28", "-203844.28"), ("12,50", "12.50")],
    ids=["dot-thousands", "space-thousands", "plain"],
)
def test_amounts_can_be_read_with_a_decimal_comma(
    tmp_path: Path, net: str, expected: str
) -> None:
    importer = StatementImporter("Assets:PayPal", decimal_mark=",")
    path = export(tmp_path, "a.csv", row(gross=net, fee="0,00", net=net, balance=net))
    [txn] = transactions(extract(path, importer))
    assert txn.postings[0].units == Amount(Decimal(expected), "EUR")


def test_a_decimal_point_is_refused_where_a_comma_is_expected(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", decimal_mark=",")
    with pytest.raises(ValueError, match="amount"):
        extract(export(tmp_path, "a.csv", row()), importer)


def test_only_a_point_or_a_comma_is_a_decimal_mark() -> None:
    with pytest.raises(ValueError, match="decimal_mark"):
        StatementImporter("Assets:PayPal", decimal_mark="'")


def test_the_date_format_is_an_option(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", date_format="%m/%d/%Y")
    [txn] = transactions(
        extract(export(tmp_path, "a.csv", row(date="03/15/2025")), importer)
    )
    assert txn.date == datetime.date(2025, 3, 15)


def test_fees_can_be_booked_to_their_own_account(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", fees="Expenses:Fees")
    path = export(tmp_path, "a.csv", *EXPORT_ROWS, row())
    assert [
        [(p.account, str(p.units)) for p in t.postings]
        for t in transactions(extract(path, importer))
    ] == [
        [("Assets:PayPal", "18.20 EUR")],
        [("Assets:PayPal", "6.35 EUR")],
        [("Assets:PayPal", "9.45 EUR"), ("Expenses:Fees", "0.55 EUR")],
    ]


def test_the_flag_is_an_option() -> None:
    importer = StatementImporter("Assets:PayPal", flag="*")
    assert {t.flag for t in transactions(extract(EXPORT, importer))} == {"*"}


def test_balance_assertions_can_be_left_out() -> None:
    entries = extract(EXPORT, StatementImporter("Assets:PayPal", balances=False))
    assert entries
    assert balances(entries) == []


def test_a_newest_first_file_does_not_change_the_order_of_the_next(
    tmp_path: Path,
) -> None:
    importer = StatementImporter("Assets:PayPal")
    extract(
        export(tmp_path, "a.csv", row(date="16.03.2025"), row(date="15.03.2025")),
        importer,
    )
    assert balances(extract(EXPORT, importer)) == [("2025-03-15", "24.55 EUR")]


def test_no_balance_is_asserted_for_a_day_the_statement_ends_partway_through(
    tmp_path: Path,
) -> None:
    path = statement(tmp_path, "20250301", "20250315", row(), until="215959")
    assert balances(extract(path)) == []


def test_a_balance_is_asserted_after_a_statement_ending_at_midnight(
    tmp_path: Path,
) -> None:
    path = statement(tmp_path, "20250301", "20250315", row(), until="235959")
    assert balances(extract(path)) == [("2025-03-16", "9.45 EUR")]


@pytest.mark.parametrize(
    ("until", "expected"),
    [("215959", []), ("235959", [("2025-03-16", "9.45 EUR")])],
    ids=["partway", "midnight"],
)
def test_an_archived_statement_asserts_what_the_download_did(
    tmp_path: Path, until: str, expected: list
) -> None:
    downloaded = statement(tmp_path, "20250301", "20250315", row(), until=until)
    assert balances(extract(archived(IMPORTER, tmp_path, downloaded))) == expected


def test_a_statement_is_archived_under_its_range(tmp_path: Path) -> None:
    path = statement(tmp_path, "20250301", "20250317", until="235959")
    assert archive.filepath(IMPORTER, str(path)) == (
        "Assets/PayPal/2025-03-17.paypal-from-2025-03-01.csv"
    )


def test_a_statement_ending_partway_through_a_day_is_archived_with_its_end(
    tmp_path: Path,
) -> None:
    path = statement(tmp_path, "20250301", "20250317", until="215959")
    assert archive.filepath(IMPORTER, str(path)) == (
        "Assets/PayPal/2025-03-17.paypal-from-2025-03-01-until-215959.csv"
    )


def test_overlapping_statements_ending_the_same_day_do_not_collide(
    tmp_path: Path,
) -> None:
    quarter = statement(tmp_path, "20250101", "20250317", until="215959")
    month = statement(tmp_path, "20250301", "20250317", until="215959")
    assert archive.filepath(IMPORTER, str(quarter)) != archive.filepath(
        IMPORTER, str(month)
    )


def test_a_renamed_export_is_dated_by_its_last_row(tmp_path: Path) -> None:
    path = export(
        tmp_path, "paypal.csv", row(date="13.03.2025"), row(date="15.03.2025"), ""
    )
    assert IMPORTER.date(str(path)) == datetime.date(2025, 3, 15)


def test_a_renamed_export_without_transactions_has_no_date(tmp_path: Path) -> None:
    assert IMPORTER.date(str(export(tmp_path, "paypal.csv"))) is None


def test_a_statement_name_with_an_impossible_date_is_dated_by_its_rows(
    tmp_path: Path,
) -> None:
    name = "X-CSR-20251301000000-20251399215959-20250314145946.CSV"
    path = export(tmp_path, name, row(date="12.03.2025"))
    assert IMPORTER.date(str(path)) == datetime.date(2025, 3, 12)


def test_a_statement_name_ending_partway_through_the_first_date_is_dated_by_its_rows(
    tmp_path: Path,
) -> None:
    name = "X-CSR-00010101000000-00010101215959-20250314145946.CSV"
    path = export(tmp_path, name, row(date="12.03.2025"))
    assert IMPORTER.date(str(path)) == datetime.date(2025, 3, 12)


def test_an_account_id_limits_the_importer_to_its_exports(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", account_id="ABCDEFGH12345")
    assert importer.identify(str(export(tmp_path, "ABCDEFGH12345-CSR-x.CSV", row())))


def test_an_account_id_names_the_importer_by_its_last_four_characters() -> None:
    importer = StatementImporter("Assets:PayPal", account_id="ABCDEFGH12345")
    assert importer.name == "paypal.2345"


def test_an_account_id_still_identifies_its_archived_exports(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", account_id="ABCDEFGH12345")
    downloaded = statement(tmp_path, "20250301", "20250317", until="215959")
    assert importer.identify(str(archived(importer, tmp_path, downloaded)))


@pytest.mark.parametrize(
    ("name", "content", "account_id"),
    [
        ("a.pdf", None, None),
        ("ZYXWVUTS98765-CSR-x.CSV", None, "ABCDEFGH12345"),
        ("ABCD-CSR-x.CSV", None, "ABC"),
        ("2025-03-14.paypal.csv", None, "ABC"),
        ("2025-03-14.paypal.ABCD.csv", None, "ABC"),
        ("a.csv", HEADER_LINE.replace('"Reference Txn ID"', '"Reference"'), None),
        ("a.csv", BALANCE_REPORT_HEADER, None),
        ("a.csv", '"Buchungstag";"Begünstigter"', None),
        ("a.csv", '"' + "x" * 200_000 + '"', None),
    ],
    ids=[
        "pdf",
        "other-account",
        "account-id-prefix",
        "renamed-with-account-id",
        "archived-for-another-account",
        "renamed-column",
        "balance-report",
        "latin-1",
        "oversized-field",
    ],
)
def test_identify_rejects(
    tmp_path: Path, name: str, content: str | None, account_id: str | None
) -> None:
    path = tmp_path / name
    encoding = "iso-8859-1" if content and "ü" in content else "utf-8-sig"
    path.write_text((content or HEADER_LINE) + "\n", encoding=encoding)
    importer = StatementImporter("Assets:PayPal", account_id=account_id)
    assert not importer.identify(str(path))


def funded_payment(net: str, deposit: str, after: str = "9.45") -> tuple[str, str]:
    payment = row(
        gross=net,
        fee="0.00",
        net=net,
        balance=str(Decimal(after) + Decimal(net)),
        paypal_id="TEST0000000000103",
        name="Shop GmbH",
    )
    funding = row(
        description="General Card Deposit",
        gross=deposit,
        fee="0.00",
        net=deposit,
        balance=str(Decimal(after) + Decimal(net) + Decimal(deposit)),
        paypal_id="TEST0000000000104",
        email="",
        name="",
        reference="TEST0000000000103",
    )
    return payment, funding


def test_a_funded_payment_keeps_both_rows_by_default(tmp_path: Path) -> None:
    path = export(tmp_path, "a.csv", row(), *funded_payment("-12.34", "12.34"))
    assert [str(t.postings[0].units) for t in transactions(extract(path))] == [
        "9.45 EUR",
        "-12.34 EUR",
        "12.34 EUR",
    ]


def test_a_payment_funded_in_full_can_be_skipped_with_its_deposit(
    tmp_path: Path,
) -> None:
    importer = StatementImporter("Assets:PayPal", ignore_funded=True)
    path = export(tmp_path, "a.csv", row(), *funded_payment("-12.34", "12.34"))
    entries = extract(path, importer)
    assert [t.meta["paypal-id"] for t in transactions(entries)] == ["TEST0000000000101"]
    assert balances(entries) == [("2025-03-16", "9.45 EUR")]


def test_a_payment_funded_in_part_keeps_both_rows(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", ignore_funded=True)
    path = export(tmp_path, "a.csv", row(), *funded_payment("-12.34", "10.00"))
    assert [t.meta["paypal-id"] for t in transactions(extract(path, importer))] == [
        "TEST0000000000101",
        "TEST0000000000103",
        "TEST0000000000104",
    ]


def test_a_refund_of_a_payment_is_not_its_funding(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", ignore_funded=True)
    payment, _ = funded_payment("-12.34", "12.34")
    refund = row(
        date="18.03.2025",
        gross="12.34",
        fee="0.00",
        net="12.34",
        balance="9.45",
        paypal_id="TEST0000000000105",
        reference="TEST0000000000103",
    )
    path = export(tmp_path, "a.csv", row(), payment, refund)
    assert [t.meta["paypal-id"] for t in transactions(extract(path, importer))] == [
        "TEST0000000000101",
        "TEST0000000000103",
        "TEST0000000000105",
    ]


def test_a_deposit_in_another_currency_is_not_the_funding(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", ignore_funded=True)
    payment, funding = funded_payment("-12.34", "12.34")
    funding = funding.replace('"EUR"', '"USD"')
    path = export(tmp_path, "a.csv", payment, funding)
    assert [t.meta["paypal-id"] for t in transactions(extract(path, importer))] == [
        "TEST0000000000103",
        "TEST0000000000104",
    ]


def test_money_moved_out_at_once_is_not_funding(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", ignore_funded=True)
    received = row(paypal_id="TEST0000000000106", net="12.34", fee="0.00")
    withdrawal = row(
        description="General Withdrawal",
        gross="-12.34",
        fee="0.00",
        net="-12.34",
        balance="0.00",
        paypal_id="TEST0000000000107",
        name="",
        email="",
        reference="TEST0000000000106",
    )
    path = export(tmp_path, "a.csv", received, withdrawal)
    assert [t.meta["paypal-id"] for t in transactions(extract(path, importer))] == [
        "TEST0000000000106",
        "TEST0000000000107",
    ]


def test_a_deposit_at_another_time_is_not_the_funding(tmp_path: Path) -> None:
    importer = StatementImporter("Assets:PayPal", ignore_funded=True)
    payment, funding = funded_payment("-12.34", "12.34")
    later = funding.replace('"10:00:00"', '"10:00:01"')
    path = export(tmp_path, "a.csv", payment, later)
    assert [t.meta["paypal-id"] for t in transactions(extract(path, importer))] == [
        "TEST0000000000103",
        "TEST0000000000104",
    ]


def test_rows_keep_their_line_numbers_when_funded_rows_are_skipped(
    tmp_path: Path,
) -> None:
    importer = StatementImporter("Assets:PayPal", ignore_funded=True)
    path = export(tmp_path, "a.csv", *funded_payment("-12.34", "12.34"), row())
    entries = extract(path, importer)
    assert [e.meta["lineno"] for e in entries] == [4, 4]


@pytest.mark.parametrize("suffix", [" (1)", "(1)", "-1", " 2"])
def test_a_second_download_of_the_same_statement_keeps_its_range(
    tmp_path: Path, suffix: str
) -> None:
    first = statement(tmp_path, "20250301", "20250315", row(), until="215959")
    again = first.rename(first.with_name(first.stem + suffix + first.suffix))
    assert balances(extract(again)) == []
    assert archive.filepath(IMPORTER, str(again)) == (
        "Assets/PayPal/2025-03-15.paypal-from-2025-03-01-until-215959.csv"
    )
