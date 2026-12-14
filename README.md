# beancount-paypal

A [Beancount](https://beancount.github.io/) v3 importer for PayPal statement
exports, built on [beangulp](https://github.com/beancount/beangulp).

```
pip install beancount-paypal
```

`StatementImporter` reads the CSV from **Activity → Statements → Statements -
monthly and custom**, for a month or a custom range. Each row becomes a
transaction on the PayPal account, and the export's closing balance becomes a
balance assertion.

The export's column headers must be in English, as PayPal writes them for
German accounts in either language. Exports with translated headers are not
identified.

```python
import beangulp
from beancount_paypal import StatementImporter

importers = [
    StatementImporter(account="Assets:PayPal"),
]

if __name__ == "__main__":
    beangulp.Ingest(importers)()
```

## Options

- `account_id="ABCDEFGH12345"` identifies only the exports of that PayPal
  account, whose ID begins the downloaded file's name. Use it when the ledger
  has more than one PayPal account.
- `fees="Expenses:Fees:PayPal"` books each fee as a second posting. Without
  it the fee and the gross amount are kept as metadata.
- `balances=False` leaves out the balance assertions.
- `ignore_funded=True` skips a payment that a card or bank deposit funds in
  full, together with the deposit. PayPal lists both, so a ledger that books
  the payment from the card's or bank account's own export would otherwise
  count it twice.
- `flag="*"` marks extracted transactions as cleared rather than `!`.
- `date_format="%m/%d/%Y"` and `decimal_mark=","` read the dates and amounts
  of the account's country. The defaults read `31.12.2025` and `1,234.56`.
  Amounts in HUF, JPY and TWD, which have no cents, are read with or without
  them.

## Statement ranges

A statement can end partway through a day, and its file name says when, in
the account's time zone. `StatementImporter` asserts the balance only after a
whole day, and archives each statement under its range, so overlapping
statements ending the same day are kept side by side:

```
Assets/PayPal/2025-04-30.paypal-from-2025-04-01-until-182959.csv
```

Transactions repeated across overlapping statements are recognised by their
PayPal transaction ID.

## Development

With Nix and direnv, `direnv allow` enters a shell with uv and Python, synced
dependencies and the hooks installed; `nix develop path:./nix` does the same
without direnv. The repository uses SHA-256 object IDs, which Nix cannot read
a flake from, so the flake is loaded as the plain `nix` directory. Without
Nix:

```
uv run prek install --hook-type pre-commit --hook-type pre-push
```

Then `uv run pytest`, or `pytest` inside the Nix shell.

## Releasing

Pushing a `v*` tag publishes to PyPI with attestations and creates the GitHub
release, its notes taken from the version's section of `CHANGELOG.md`. The
release fails before publishing if `pyproject.toml` disagrees with the tag or
the changelog has no section for it, and waits for approval of the `pypi`
environment.

```
uv version --bump minor
# Rename CHANGELOG.md's Unreleased section to the new version and update the
# compare links at the bottom.
git commit -am "Release 0.2.0"
git tag -a v0.2.0 -m v0.2.0
git push origin main v0.2.0
```
