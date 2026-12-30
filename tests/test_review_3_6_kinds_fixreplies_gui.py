"""What a review by kind of fault found (Dec 30 2026), the part about replies
that come in a shape or a size nobody expects, in the window: each fails on
80d55912 but where it says it is a guard."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sealedlore.engine.catalog import ModelInfo
from sealedlore.gui.model_picker import COLUMNS, ModelCatalog, ModelPickerDialog

CONTEXT = COLUMNS.index("Context")


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _catalog(*models: ModelInfo) -> ModelCatalog:
    catalog = ModelCatalog()
    catalog.models = {info.id: info for info in models}
    catalog._endpoint, catalog._fetched_at = "e", datetime.now(UTC)
    return catalog


# --- a listing's numbers --------------------------------------------------------------------


@pytest.mark.parametrize("odd", [2**64 - 1, 10**400, 2**63, -7], ids=lambda odd: repr(odd)[:22])
def test_the_model_list_opens_whatever_number_a_model_is_listed_with(app, odd):
    """One model listed with a context length of 18446744073709551615 (a
    server's "no limit"), or of 400 digits, and Browse… and the model button
    did nothing: the list couldn't be made, for every endpoint's models."""
    odd_one = ModelInfo(id="local/odd", name="Odd", context_length=odd, max_output_tokens=odd)
    good = ModelInfo(id="z-ai/glm-5.3", name="GLM", context_length=200_000, max_output_tokens=8192)
    dialog = ModelPickerDialog(_catalog(odd_one, good), lambda: (None, "e", False))
    table = dialog.table
    rows = {table.topLevelItem(i).text(0): table.topLevelItem(i) for i in range(2)}
    assert set(rows) == {"local/odd", "z-ai/glm-5.3"}
    # No context length is shown for it, as for one that states none.
    assert rows["local/odd"].text(CONTEXT) == ""
    assert rows["local/odd"].data(CONTEXT, Qt.UserRole) is None
    assert "Writes up to" not in rows["local/odd"].toolTip(0)
    assert rows["z-ai/glm-5.3"].text(CONTEXT) == "200k"
    assert rows["z-ai/glm-5.3"].data(CONTEXT, Qt.UserRole) == 200_000
    assert "Writes up to 8,192 tokens" in rows["z-ai/glm-5.3"].toolTip(0)
    # And the list still sorts by that column, either way.
    for order in (Qt.DescendingOrder, Qt.AscendingOrder):
        table.sortItems(CONTEXT, order)
        assert {table.topLevelItem(i).text(0) for i in range(2)} == set(rows)
    dialog.deleteLater()
