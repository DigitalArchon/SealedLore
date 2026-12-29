"""What a reading of the files no review had read turned up (Dec 29 2026),
in the window. Each fails on the code as it was."""

from __future__ import annotations

import dataclasses
import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QMessageBox  # noqa: E402

from sealedlore.engine.plot_bring import Source, lorebook_offers  # noqa: E402
from sealedlore.gui.bad_hosts import bad_hosts  # noqa: E402
from sealedlore.gui.lore_cast_dialog import LoreCastDialog  # noqa: E402
from sealedlore.gui.lorebook_pick import LorebookPickDialog  # noqa: E402
from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.gui.model_hosts import hosts_catalog  # noqa: E402
from sealedlore.gui.model_picker import ModelCatalog, ModelPickerDialog  # noqa: E402
from sealedlore.gui.model_trouble import ModelTroubleDialog, TroubleRole  # noqa: E402
from sealedlore.gui.plot_bring import BringDialog, SourceChoice  # noqa: E402
from sealedlore.gui.plot_editor_pages import OpeningPage  # noqa: E402
from sealedlore.gui.route_dialog import RouteDialog  # noqa: E402
from sealedlore.gui.start_dialog import StartDialog  # noqa: E402
from sealedlore.gui.tavern_dialog import CardImportDialog  # noqa: E402
from sealedlore.models.character import Character  # noqa: E402
from sealedlore.models.config import ModelPrice, ProviderConfig  # noqa: E402
from sealedlore.models.generation import ReasoningConfig  # noqa: E402
from sealedlore.models.lore import LoreEntry  # noqa: E402
from sealedlore.models.plot_file import EntryDoc, PlotDocument  # noqa: E402
from sealedlore.models.private import PrivateSpan  # noqa: E402
from sealedlore.models.route import ModelRoute  # noqa: E402
from sealedlore.models.story import Story  # noqa: E402
from sealedlore.providers.base import ProviderError  # noqa: E402
from sealedlore.providers.model_hosts import ModelHosts  # noqa: E402
from sealedlore.storage.repository import StoryBundle, save_story_bundle  # noqa: E402
from sealedlore.storage.tavern_cards import read_card  # noqa: E402
from tests.test_chat_gui import wait_for  # noqa: E402
from tests.test_model_trouble import (  # noqa: E402
    GLM,
    HOSTS,
    NANO,
    OVERTHINKING,
    FakeRunner,
    config,  # noqa: F401 - a fixture
    context,
    host,
)
from tests.test_phone_ui import place, turned_on, window_with  # noqa: E402, F401
from tests.test_tavern import png_card, v2  # noqa: E402
from tests.test_ui_tidy import needs_real_fonts  # noqa: E402

FLASH = "deepseek/v4.1-flash"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


# --- a marker in a reply ----------------------------------------


@pytest.fixture
def ferry(app, tmp_path: Path, monkeypatch):
    root = tmp_path / "data"
    anna = Character(name="Anna Holt", summary="A ferry pilot.")
    story = Story(title="The ferry at Low Pier", held_character_id=anna.id)
    save_story_bundle(StoryBundle(story=story, cast=[anna]), root=root)
    window = MainWindow(root=root, use_mock=True)
    window.ferry = story.id
    yield window
    window.close()


def test_a_marker_a_model_let_slip_stops_no_story(app, ferry):
    ferry.open_story(ferry.ferry)
    ferry.session.provider.responses = ["The ferry leaves at dusk.<|endoftext|>"]
    for turn in ("I untie the ropes.", "I look back at the quay."):
        ferry.composer.input.setPlainText(turn)
        ferry.send_turn()
        wait_for(app, lambda: not ferry._busy)
    assert [node.kind for node in ferry.session.path()] == ["user", "assistant"] * 2


# --- the window's width ----------------------------------------


class Screen:
    """A 1920-pixel screen, whatever the test's own is."""

    def availableGeometry(self) -> QRect:  # noqa: N802 - Qt naming
        return QRect(0, 0, 1920, 1080)


def test_a_window_keeps_its_width_as_a_story_opens_and_closes(app, ferry, monkeypatch):
    """With larger text the centre held on to the width it had alone, and the
    panel beside the story pushed the window past the screen's edge."""
    needs_real_fonts()
    monkeypatch.setattr(ferry, "screen", lambda: Screen())
    ferry.resize(1100, 800)
    ferry.show()
    app.processEvents()
    width = ferry.width()
    for _ in range(2):
        ferry.open_story(ferry.ferry)
        QTest.qWait(20)
        assert ferry.inspector_dock.isVisible() and ferry.width() == width
        ferry.close_story()
        QTest.qWait(20)
        assert not ferry.inspector_dock.isVisible() and ferry.width() == width


def test_the_stories_list_shown_beside_a_story_keeps_it_too(app, ferry, monkeypatch):
    needs_real_fonts()
    monkeypatch.setattr(ferry, "screen", lambda: Screen())
    ferry.resize(1080, 800)
    ferry.show()
    ferry.open_story(ferry.ferry)
    QTest.qWait(20)
    width = ferry.width()
    ferry.stories_list_action.trigger()
    QTest.qWait(20)
    assert ferry.stories_dock.isVisible() and ferry.width() == width


# --- the model list ----------------------------------------


class Listed:
    """A provider that lists its models, or can't."""

    def __init__(self, *ids: str, error: str = "") -> None:
        self.ids, self.error, self.asked, self.closed = ids, error, 0, 0

    def fetch_model_prices(self) -> dict:
        self.asked += 1
        if self.error:
            raise ProviderError(self.error)
        return {i: {"id": i, "name": i, "context_length": 32000} for i in self.ids}

    def close(self) -> None:
        self.closed += 1


def test_another_addresss_models_are_never_listed_as_this_ones(app):
    catalog, here = ModelCatalog(), [Listed("harbour/one", "harbour/two"), "https://a.example/v1"]
    picker = ModelPickerDialog(catalog, lambda: (*here, True))
    wait_for(app, lambda: not catalog.loading)
    assert set(catalog.models) == {"harbour/one", "harbour/two"}
    picker.done(0)
    here[:] = [Listed(error="Connection refused"), "https://b.example/v1"]
    picker = ModelPickerDialog(catalog, lambda: (*here, True))
    assert picker.table.topLevelItemCount() == 0, "nor while this one's is on its way"
    wait_for(app, lambda: not catalog.loading)
    assert not catalog.models and picker.table.topLevelItemCount() == 0
    assert "Connection refused" in picker.status.text()
    picker.done(0)
    asked = here[0].asked
    catalog.ensure(lambda: (*here, True))
    wait_for(app, lambda: not catalog.loading)
    assert here[0].asked == asked + 1, "and asked again the next time"


def test_a_refresh_that_fails_says_so_over_the_list_from_before(app):
    catalog, provider = ModelCatalog(), Listed("harbour/one")
    source = lambda: (provider, "https://a.example/v1", True)  # noqa: E731
    picker = ModelPickerDialog(catalog, source)
    wait_for(app, lambda: not catalog.loading)
    assert picker.status.text() == "1 models"
    provider.error = "HTTP 401"
    picker.refresh_button.click()
    wait_for(app, lambda: not catalog.loading)
    assert "HTTP 401" in picker.status.text() and "1 models" in picker.status.text()
    provider.error = ""
    catalog.ensure(source)
    wait_for(app, lambda: not catalog.loading)
    assert picker.status.text() == "1 models", "asked again, though the list is an hour fresh"
    picker.done(0)
    assert provider.closed >= provider.asked


def test_a_list_asked_for_another_address_doesnt_wait_for_the_first(app):
    import threading

    gate = threading.Event()

    class Slow(Listed):
        def fetch_model_prices(self) -> dict:
            gate.wait(10)
            return super().fetch_model_prices()

    catalog = ModelCatalog()
    catalog.ensure(lambda: (Slow("harbour/slow"), "https://a.example/v1", False))
    catalog.ensure(lambda: (Listed("quay/one"), "https://b.example/v1", False))
    wait_for(app, lambda: catalog.models is not None)
    assert set(catalog.models) == {"quay/one"}
    gate.set()
    QTest.qWait(50)
    assert set(catalog.models) == {"quay/one"}, "the first one's come too late"


def test_a_list_is_asked_for_again_with_another_key(app, ferry):
    from sealedlore.models.config import Config
    from sealedlore.providers.endpoints import listing_key

    def key_of(api_key: str) -> str:
        endpoint = ProviderConfig(name="n", base_url="https://a.example/v1", api_key=api_key)
        return listing_key(Config(providers=[endpoint], active_provider_name="n"))

    assert key_of("one") != key_of("two") and key_of("one") == key_of("one")
    assert "sk-secret" not in key_of("sk-secret")


# --- pairing a phone ----------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="phone access is Linux only for now")
def test_pair_pressed_again_shows_a_code_that_works(app, place, story):  # noqa: F811
    window = window_with(place, story, [])
    window.open_phone_devices()
    dialog = window._phone_dialog
    turned_on(app, window)
    dialog.pair()
    first = dialog.pair_sheet.link
    dialog.pair_button.click()
    app.processEvents()
    second = dialog.pair_sheet.link
    assert second != first
    code = second.split("=")[1]
    assert window._phone.pairing.claim(code, "Pixel") is not None
    window.close()


# --- Model trouble ----------------------------------------


@pytest.fixture
def two_roles(config):  # noqa: F811
    hosts = ModelHosts(model=FLASH, supported=True, official=None, hosts=(host("sail", 0.1),))
    hosts_catalog()._found[(NANO, FLASH)] = (time.monotonic(), hosts)
    return context(
        roles=[
            TroubleRole("story", "Story model", GLM, {}, ReasoningConfig()),
            TroubleRole("scene", "Scene", FLASH, {}, ReasoningConfig()),
        ]
    )


def test_a_checks_results_are_the_ones_that_were_sent(app, two_roles):
    runner = FakeRunner(OVERTHINKING)
    dialog = ModelTroubleDialog(two_roles, "slow", runner=runner)
    dialog.run()
    assert not dialog.role.isEnabled() and not dialog.hosts.isEnabled(), "not while it runs"
    for row in range(dialog.hosts.topLevelItemCount()):
        dialog.hosts.topLevelItem(row).setCheckState(0, Qt.Unchecked)
    dialog.role.setCurrentIndex(1)
    runner.answer()
    sent = {target.key.split("\t")[0] for target in runner.targets}
    assert dialog.table.topLevelItemCount() == len(sent), "every host paid for is there"
    dialog.use_selected()
    assert two_roles.used == [("story", GLM, "sail")], "the use that was checked"
    assert "Story model now goes to" in dialog.progress.text()
    dialog.close()


def test_another_use_of_a_model_starts_with_no_results(app, two_roles):
    runner = FakeRunner(OVERTHINKING)
    dialog = ModelTroubleDialog(two_roles, "slow", runner=runner)
    dialog.run()
    runner.answer()
    assert dialog.role.isEnabled() and dialog.verdict.text()
    dialog.role.setCurrentIndex(1)
    assert not dialog.verdict.text() and dialog.table.topLevelItemCount() == 0
    assert not dialog.use_button.isEnabled()
    dialog.use_selected()
    assert two_roles.used == []
    dialog.close()


def test_the_price_counts_the_private_models_it_will_ask_too(app, config):  # noqa: F811
    ids = ["private/glm-5-3", "TEE/glm-5.3"]
    prices = {ids[0]: ModelPrice(prompt=2, completion=8)}
    roles = [TroubleRole("story", "Private model", ids[0], {}, ReasoningConfig())]
    dialog = ModelTroubleDialog(
        context(roles=roles, private_ids=ids, prices=prices), "slow", runner=FakeRunner({})
    )
    assert len(dialog.picked()) == 2 and "aren't known" in dialog.cost.text()
    dialog.close()


def test_a_scenes_model_is_timed_where_the_scenes_calls_go(app, ferry):
    ferry.open_story(ferry.ferry)
    config = ferry.config  # noqa: F811
    config.providers = [ProviderConfig(name="K", base_url="https://api.kitani.ai/v1", api_key="k")]
    config.active_provider_name = "K"
    config.private_provider = ProviderConfig(
        name="Private", base_url="http://127.0.0.1:9999/v1", api_key="p", model="mine"
    )
    ferry.session.story.private_spans.append(PrivateSpan(model="mine"))
    found = ferry._trouble_context()
    assert found.endpoint.base_url == "http://127.0.0.1:9999/v1" and found.endpoint.api_key == "p"
    assert [role.model for role in found.roles] == ["mine"]
    assert found.use_host is None and not found.on_nanogpt
    ferry.session.story.private_spans.clear()
    assert ferry._trouble_context().endpoint is config.providers[0], "a guard"


# --- a large lorebook's ticks ----------------------------------------


def test_a_large_lorebook_is_ticked_at_once(app):
    many = [LoreEntry(title=f"Pier {i}", content="Old planks.") for i in range(1500)]
    pick = LorebookPickDialog([("Anna Holt", many)])
    began = time.monotonic()
    pick.tree.topLevelItem(0).setCheckState(0, Qt.Unchecked)
    assert "without" in pick.ok.text() and pick.chosen() == [[]]
    pick.tree.topLevelItem(0).child(3).setCheckState(0, Qt.Checked)
    assert pick.ok.text() == "Bring in 1 entry"
    pick.tree.topLevelItem(0).setCheckState(0, Qt.Checked)
    assert pick.ok.text() == "Bring in 1500 entries"

    source = Source("Lorebook", lorebook_offers(many))
    bring = BringDialog(
        [SourceChoice("Piers", lambda: source), SourceChoice("Same", lambda: source)]
    )
    bring.tree.topLevelItem(0).setCheckState(0, Qt.Checked)
    assert bring.add_button.text() == "Add 1500" and len(bring.chosen()) == 1500
    bring.tree.topLevelItem(0).child(0).setCheckState(0, Qt.Unchecked)
    assert bring.add_button.text() == "Add 1499"
    assert time.monotonic() - began < 5, "it took 10 seconds a tick, and more"
    bring.where.setCurrentIndex(1)
    assert bring.add_button.text() == "Add" and not bring.add_button.isEnabled()


# --- what Enter and Esc do ----------------------------------------


def test_enter_in_a_field_never_starts_the_story(app):
    story, anna, bram = Story(title="The ferry"), Character(name="Anna"), Character(name="Bram")
    dialog = StartDialog(story, [anna, bram])
    dialog.show()
    app.processEvents()
    assert dialog.focusWidget() is dialog.start_button, "Enter starts it, straight away"
    tick, field = dialog.players.rows[bram.id]
    tick.setChecked(True)
    (line,) = field.findChildren(QLineEdit)
    line.setFocus()
    QTest.keyClicks(line, "z-ai/glm")
    QTest.keyClick(line, Qt.Key_Return)
    assert dialog.isVisible() and dialog.result() == 0
    dialog.start_button.setFocus()
    QTest.keyClick(dialog.start_button, Qt.Key_Return)
    assert not dialog.isVisible() and dialog.result() == 1


@pytest.mark.parametrize("which", ["a card's story", "lore characters"])
def test_what_was_typed_isnt_lost_to_cancel(app, tmp_path, monkeypatch, which):
    if which == "a card's story":
        dialog = CardImportDialog(read_card(png_card(tmp_path, {"chara": v2()})))
        typed = dialog.about_player
    else:
        dialog = LoreCastDialog(model="m", lore="Hamlet", wanted="Ophelia")
        typed = dialog.wanted
    asked: list[str] = []
    answers = [QMessageBox.Cancel, QMessageBox.Discard]
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: (asked.append(args[1]), answers[len(asked) - 1])[1]
    )
    dialog.show()
    typed.setPlainText("A pilot with a bad knee.")
    cancel = dialog.buttons.button(QDialogButtonBox.Cancel)
    cancel.click()
    assert dialog.isVisible() and len(asked) == 1
    cancel.click()
    assert not dialog.isVisible() and len(asked) == 2


@pytest.mark.parametrize("which", ["a card's story", "lore characters"])
def test_nothing_typed_is_nothing_asked(app, tmp_path, which):
    if which == "a card's story":
        dialog = CardImportDialog(read_card(png_card(tmp_path, {"chara": v2()})))
    else:
        dialog = LoreCastDialog(model="m", lore="Hamlet", wanted="Ophelia")
    dialog.show()
    dialog.buttons.button(QDialogButtonBox.Cancel).click()
    assert not dialog.isVisible()


# --- the route dialog ----------------------------------------


@pytest.mark.parametrize("why", ["not available now", "marked bad", "no longer listed"])
def test_a_saved_host_that_is_out_is_shown_so_and_never_swapped(app, config, why):  # noqa: F811
    hosts = HOSTS.hosts
    if why == "not available now":
        hosts = tuple(dataclasses.replace(h, available=h.id != "sail") for h in hosts)
    elif why == "no longer listed":
        hosts = tuple(h for h in hosts if h.id != "sail")
    else:
        bad_hosts().mark(GLM, "sail", "slow")
    found = dataclasses.replace(HOSTS, hosts=hosts)
    hosts_catalog()._found[(NANO, GLM)] = (time.monotonic(), found)
    saved = ModelRoute(priority="host", host="sail", host_model=GLM, fp8=True)
    dialog = RouteDialog(NANO, GLM, saved)
    assert why in dialog.host.currentText() and dialog.route().host == "sail"
    assert dialog.ok_button.isEnabled(), "left as it was, it stays the route"
    dialog.fp8.setChecked(False)
    assert not dialog.ok_button.isEnabled() and why in dialog.ok_button.toolTip()
    dialog.host.setCurrentIndex(dialog.host.findData("zai"))
    assert dialog.ok_button.isEnabled() and dialog.route().host == "zai"
    dialog.fp8.setChecked(True)
    assert dialog.host.currentData() == "zai" and dialog.host.findData("sail") < 0
    dialog.close()


def test_ticking_fp8_doesnt_swap_the_host_chosen(app, config):  # noqa: F811
    saved = ModelRoute(priority="host", host="cheapfp4", host_model=GLM, fp8=False)
    dialog = RouteDialog(NANO, GLM, saved)
    dialog.fp8.setChecked(True)
    assert dialog.host.currentData() == "cheapfp4" and not dialog.ok_button.isEnabled()
    dialog.fp8.setChecked(False)
    assert dialog.route() == saved and dialog.ok_button.isEnabled()
    dialog.close()


# --- smaller ones ----------------------------------------


def test_write_with_ai_is_there_for_one_character_alone(app, ferry):
    ferry.show()
    ferry.show_collection(True)
    page = ferry.collection_page
    for name in ("Anna Holt", "Ben Marsh", "Cora Vane"):
        ferry._collection.cast.append(Character(name=name))
    page.set_characters(ferry._collection.cast)
    rows = page.people
    rows.setCurrentRow(0)
    assert page.write_button.isHidden(), "Everyone"
    rows.setCurrentRow(1)
    assert not page.write_button.isHidden()
    rows.item(2).setSelected(True)
    assert page.title.text() == "2 characters" and page.write_button.isHidden()


def test_the_location_typed_stands_until_a_start_is_ticked(app):
    document = PlotDocument(title="The ferry")
    document.places = [EntryDoc(name="The quay"), EntryDoc(name="The mill")]
    document.opening.location = "On the ferry's upper deck"
    page = OpeningPage()
    page.load(document, document)
    page.choose_start.setChecked(True)
    page.load(document, document)
    assert document.opening.location == "On the ferry's upper deck"
    assert page.location.text() == "On the ferry's upper deck"
