"""Check a built distribution installs, imports and carries its type marker.

Run against each file in dist/ before it is published:

    uv run --isolated --no-project --with dist/*.whl tests/smoke.py
"""

from importlib.resources import files

from beancount_paypal import StatementImporter

StatementImporter("Assets:PayPal", account_id="ABCDEFGH12345")
assert files("beancount_paypal").joinpath("py.typed").is_file()
