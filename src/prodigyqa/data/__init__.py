"""Compare data: CSV, TSV, Excel, JSON and JSON Lines, files or rows in memory.

In a test, one line:

.. code-block:: python

    from prodigyqa.data import assert_same


    def test_export(tmp_path):
        export_orders(tmp_path / "orders.csv")
        assert_same("tests/golden/orders.csv", tmp_path / "orders.csv", key="id")

Or list the pairs in ``[[tool.prodigyqa.data]]`` and ``prodigyqa check``
compares them, one check per pair. Excel needs the ``excel`` extra.
"""

from prodigyqa.data.compare import DataDiff, Difference, assert_same, compare
from prodigyqa.data.load import DataFileError
from prodigyqa.data.run import check_data

__all__ = ["DataDiff", "DataFileError", "Difference", "assert_same", "check_data", "compare"]
