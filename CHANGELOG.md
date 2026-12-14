# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/2.0.0/),
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `StatementImporter` for PayPal's "Statements - monthly and custom" CSV
  export with English headers. It asserts the balance the export ends on,
  archives each statement under its date range, reads the date format and
  decimal mark of the account's country, and can book fees to their own
  account and skip payments a card or bank deposit funds in full.

[Unreleased]: https://github.com/henrisota/beancount-paypal/commits/main
