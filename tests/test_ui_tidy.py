"""The interface tidy-up (Sept 2026): fields that read from the start, an
inspector that keeps its width, labels in the glossary's words. Offscreen,
mocks only."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from sealedlore.gui.main_window import MainWindow  # noqa: E402
from sealedlore.models.scene import SceneState  # noqa: E402
from sealedlore.models.summary import Summary  # noqa: E402
from sealedlore.storage.repository import StoryBundle, save_story_bundle  # noqa: E402
from tests.conftest import make_exchange  # noqa: E402

LONG = "The east gate at the edge of the tree line, within sight of the Hellsville watchtower"


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path: Path, story, cast):
    bundle = StoryBundle(story=story, cast=cast, nodes=make_exchange(2))
    bundle.story.active_leaf_id = "a1"
    bundle.story.held_character_id = "char-serrik"
    save_story_bundle(bundle, root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.resize(1366, 768)
    window.show()
    window.open_story(story.id)
    yield window
    window.close()


def has_real_fonts() -> bool:
    """Whether Qt has fonts to measure text with. Offscreen on Windows has
    no font database: every glyph is a box as wide as the font is high, so
    "i" is as wide as "W" and a label ran to 297px where Linux's was 143px
    (tools/smoke/qt_metrics.py, GitHub's runner)."""
    from PySide6.QtGui import QFont, QFontMetrics

    metrics = QFontMetrics(QFont())
    return metrics.horizontalAdvance("i") != metrics.horizontalAdvance("W")


def needs_real_fonts() -> None:
    """Skip a test that measures text when Qt has no fonts to measure with."""
    if not has_real_fonts():
        pytest.skip("no real fonts on this Qt platform: every glyph is a box")


def settle(app: QApplication) -> None:
    for _ in range(10):
        app.processEvents()


def test_a_long_field_opens_at_its_start(app, window: MainWindow):
    scene = SceneState(location=LONG, time_of_day="Mid-morning")
    window.scene_panel.set_scene(scene, window.session.cast)
    assert window.scene_panel.location.cursorPosition() == 0
    style = window.session.story.style.model_copy(update={"prose_density": LONG})
    window.style_panel.set_style(style)
    assert window.style_panel.density.lineEdit().cursorPosition() == 0


def test_the_inspector_keeps_its_width_whatever_the_page(app, window: MainWindow):
    # "Archive 10 turns" and a long detail line once made Story so far the
    # widest page: the dock grew when it was shown and the transcript reflowed.
    summary = Summary(
        content="x",
        covered_node_ids=["u0"],
        model="anthropic/claude-sonnet-4.6",
        hand_edited=True,
        stale=True,
    )
    window.summaries_panel.set_summaries([summary], on_path_ids=set(), archivable_turns=10)
    tabs = window.right_tabs
    settle(app)
    # The minimum is what pushes the dock: it must not move with the page
    # (on the long story the dock went 413 -> 440 and never came back).
    minimums = set()
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        settle(app)
        minimums.add(tabs.minimumSizeHint().width())
    assert len(minimums) == 1, minimums


def test_direction_turns_are_labelled_direction(app, window: MainWindow):
    from sealedlore.gui.transcript import speaker_label_for
    from sealedlore.models.node import DIRECTOR_SPEAKER_ID

    assert speaker_label_for(DIRECTOR_SPEAKER_ID, window.session.cast) == "Direction"


def test_no_dialog_hides_qwidget_size(app, window: MainWindow):
    from sealedlore.gui.review_dialog import ReviewRequestDialog

    session = window.session
    dialog = ReviewRequestDialog(
        sizes=session.review_sizes(),
        model="",
        default_model=session.authoring_model,
        context_for=session.cached_context_length,
        price_for=session.cached_price,
        output_limit_for=session.cached_output_limit,
        browse=window._browse_models,
        last_complaint="",
        clear_marks=session.review_marks.clear,
        parent=window,
    )
    assert callable(dialog.size) and QWidget.size(dialog) == dialog.size()


# --- the inspector's pages and the chapters ------------------------------------------


def test_every_page_is_one_click_away_and_plot_shows_only_with_a_plot(app, window: MainWindow):
    tabs = window.right_tabs
    plot = tabs.indexOf(window.plot_panel)
    assert not tabs.isTabVisible(plot), "the story has no plot"
    assert not tabs.isTabVisible(tabs.indexOf(window.inspector)), "Prompt is under View"
    shown = [i for i in range(tabs.count()) if tabs.isTabVisible(i)]
    assert len(shown) == tabs.count() - 2  # Plot and Prompt hidden
    # No scrolling strip: every visible page has its own button on screen.
    settle(app)
    for index in shown:
        assert tabs._buttons[index].isVisible()
    tabs.setCurrentIndex(plot)
    assert tabs.currentIndex() != plot, "a hidden page can't be chosen"

    from sealedlore.engine.plot_md import parse_plot_markdown
    from tests.test_private import PLOT

    window.session.story.plot = parse_plot_markdown(PLOT).scenario.plot
    window._refresh_plot_panel()
    assert tabs.isTabVisible(plot)
    tabs.setCurrentIndex(plot)
    assert tabs.currentWidget() is window.plot_panel
    window.session.story.plot = None
    window._refresh_plot_panel()
    assert not tabs.isTabVisible(plot)
    assert tabs.currentWidget() is not window.plot_panel, "hiding the page leaves it"


def test_double_clicking_a_chapter_goes_to_it(app, window: MainWindow):
    on_path = Summary(content="x", covered_node_ids=["u0", "a0"])
    elsewhere = Summary(content="y", covered_node_ids=["zz"])
    panel = window.summaries_panel
    panel.set_summaries([on_path, elsewhere], on_path_ids={on_path.id}, archivable_turns=0)
    chosen: list[str] = []
    panel.chapter_chosen.connect(chosen.append)
    panel.chapters.setCurrentRow(0)
    panel.chapters.itemDoubleClicked.emit(panel.chapters.item(0))
    panel.chapters.setCurrentRow(1)
    panel.chapters.itemDoubleClicked.emit(panel.chapters.item(1))
    assert chosen == ["u0"], "only a chapter on this branch has a place to go to"
    assert not hasattr(window, "navigator"), "chapters are listed once; branches are above"


# --- the composer and the transcript ------------------------------------------------


def test_the_story_defaults_lead_with_their_value(app, window: MainWindow):
    from sealedlore.gui.composer import DEFAULT_SUFFIX

    for combo in (window.composer.length, window.composer.agency):
        first = combo.itemText(0)
        assert first.endswith(DEFAULT_SUFFIX) and not first.startswith("Story default")


def test_the_keep_selector_does_not_take_the_row(app, window: MainWindow):
    # It is in the More row: closed, it is never laid out and keeps any width.
    window.composer.set_more(True)
    window.resize(1920, 1080)
    settle(app)
    keep = window.composer.private_keep
    assert keep.isVisibleTo(window)
    widest = max(keep.fontMetrics().horizontalAdvance(keep.itemText(i)) for i in range(2))
    # Never narrower than its own minimum, which Qt counts in capital X's: in
    # a font whose X is wide for its letters (Liberation Sans, Omarchy's) that
    # is past the longest label. Uncapped, it took the row's spare width.
    assert keep.width() <= max(widest + 60, keep.minimumSizeHint().width())


def test_delete_is_in_the_message_menu_not_on_the_card(app, window: MainWindow):
    from sealedlore.gui.transcript import MessageWidget

    cards = [w for w in window.transcript.findChildren(MessageWidget) if w.node_id]
    assert cards
    for card in cards:
        assert "delete" in card.actions_
        assert not hasattr(card, "delete_button")


def test_the_column_stops_at_a_reading_width(app, window: MainWindow):
    from sealedlore.gui.transcript import READING_WIDTH, MessageWidget

    window.resize(1920, 1080)
    settle(app)
    cards = [w for w in window.transcript.findChildren(MessageWidget) if w.isVisible()]
    assert cards and all(card.width() <= READING_WIDTH for card in cards)


def test_every_prompt_section_has_a_plain_name():
    import sealedlore.engine.continuation as continuation
    import sealedlore.engine.private_prompt as private_prompt
    import sealedlore.engine.prompt as prompt
    import sealedlore.engine.revision as revision
    from sealedlore.gui.inspector import SECTION_LABELS

    names = {
        value
        for module in (prompt, private_prompt, continuation, revision)
        for key, value in vars(module).items()
        if key.startswith("SECTION_") and isinstance(value, str)
    }
    assert names <= set(SECTION_LABELS), names - set(SECTION_LABELS)


# --- Settings ---------------------------------------------------------------------------


def _settings(window: MainWindow, story=None):
    from sealedlore.gui.settings_dialog import SettingsDialog

    return SettingsDialog(window.config, story, window, catalog=window.catalog)


def test_settings_tabs_and_every_model_in_one_place(app, window: MainWindow):
    from PySide6.QtWidgets import QScrollArea

    dialog = _settings(window, window.session.story)
    tabs = dialog.tabs
    names = [tabs.tabText(i) for i in range(tabs.count())]
    assert names == [
        "Endpoints",
        "Models",
        "Generation",
        "Context",
        "Lore",
        "Images",
        "Video",
        "Private",
        "Phone",
    ]
    assert all(isinstance(tabs.widget(i), QScrollArea) for i in range(tabs.count()))
    models = tabs.widget(names.index("Models"))
    for field in (
        dialog.model,
        dialog.summarization_model,
        dialog.authoring_model,
        dialog.scene_model,
        dialog.plot_model,
        dialog.lore_model,
        dialog.image_prompt_model,
    ):
        assert models.isAncestorOf(field)
    without_story = _settings(window)
    # Generation is for every story now, so it's there with no story open too.
    assert "Generation" in [
        without_story.tabs.tabText(i) for i in range(without_story.tabs.count())
    ]
    # Every model can be chosen before any story is open: the summarisation
    # model was the story's alone, and greyed out here.
    assert without_story.summarization_model.isEnabled()


def test_the_summarisation_model_is_set_for_every_story(app, window: MainWindow):
    story = window.session.story
    assert window.session.summarization_model == window.session.model

    without_story = _settings(window)
    without_story.summarization_model.setText("every/story")
    without_story._save()
    assert window.config.summarization_model == "every/story"
    assert story.defaults.summarization_model is None
    assert window.session.summarization_model == "every/story"

    # A story's own (Story → Setup → Models) wins, and Settings is the one
    # for every story: it doesn't show it, and no save reaches it.
    story.defaults.summarization_model = "this/story"
    dialog = _settings(window, story)
    assert dialog.summarization_model.text() == "every/story"
    dialog.lore_model.setText("lore/model")
    dialog._save()
    assert window.config.summarization_model == "every/story"
    assert story.defaults.summarization_model == "this/story"
    assert window.session.summarization_model == "this/story"

    dialog = _settings(window, story)
    dialog.summarization_model.setText("")
    dialog._save()
    assert window.config.summarization_model is None
    assert story.defaults.summarization_model == "this/story"
    story.defaults.summarization_model = None
    assert window.session.summarization_model == window.session.model


def test_generation_is_for_every_story_and_says_what_reasoning_sends(app, window: MainWindow):
    """The author (Sept 30 2026): generation settings were each story's own,
    so they couldn't be set with no story open; and "off" with an effort
    stored looked like low while sending nothing."""
    from sealedlore.models.config import ModelReasoning

    window.config.model_reasoning["moonshotai/kimi-k3"] = ModelReasoning(
        reasons=True, efforts=["low", "high", "max"], unasked_at="2999-01-01T00:00:00+00:00"
    )
    dialog = _settings(window)
    assert dialog.reasoning_story.currentData() == "least"
    dialog.model.setText("anthropic/claude-sonnet-4.6")
    assert "nothing" in dialog.reasoning_story_note.text()
    dialog.model.setText("moonshotai/kimi-k3")
    assert dialog.reasoning_story_note.text().endswith("low.")
    assert "moonshotai/kimi-k3" in dialog.reasoning_caught.text()

    dialog.temperature.setValue(0.8)
    dialog.max_tokens.setValue(3000)
    dialog.reasoning_story.setCurrentIndex(dialog.reasoning_story.findData("medium"))
    assert dialog.reasoning_story_note.text().endswith("high."), "Kimi lists low/high/max"
    dialog.reasoning_side.setCurrentIndex(dialog.reasoning_side.findData("high"))
    dialog._save()
    assert window.config.generation.temperature == 0.8
    assert window.config.generation.max_tokens == 3000
    assert (window.config.reasoning_story, window.config.reasoning_side) == ("medium", "high")
    assert _settings(window, window.session.story).temperature.value() == 0.8


def test_the_models_tab_saves_where_the_old_tabs_did(app, window: MainWindow):
    story = window.session.story
    dialog = _settings(window, story)
    dialog.summarization_model.setText("summary/model")
    dialog.lore_model.setText("lore/model")
    dialog.image_prompt_model.setText("prompt/model")
    dialog._save()
    assert window.config.summarization_model == "summary/model"
    assert story.defaults.summarization_model is None
    assert window.config.lore_model == "lore/model"
    assert window.config.image_prompt_model == "prompt/model"


def test_recommended_models_are_offered_never_imposed(app, window: MainWindow, monkeypatch):
    """The small per-turn calls fall back to the story model when blank, the
    most expensive place for them. A new setup on NanoGPT starts with the
    recommended ones; a saved setup keeps its blanks until the button."""
    from sealedlore.gui.settings_dialog import SettingsDialog
    from sealedlore.models import config as config_module
    from sealedlore.models.config import Config, recommended_models

    table = {
        "scene_model": "small/scene",
        "plot_model": "small/plot",
        "lore_model": "small/lore",
    }
    for field, model in table.items():
        monkeypatch.setitem(config_module.RECOMMENDED_MODELS, field, model)
    assert recommended_models("https://nano-gpt.com/api/v1") == table
    assert recommended_models("https://openrouter.ai/api/v1") == {}
    assert recommended_models("https://not-nano-gpt.com/api/v1") == {}

    # A saved setup: nothing is filled in until the author asks.
    from sealedlore.models.config import ProviderConfig

    window.config.providers.append(ProviderConfig(name="default", api_key="key", model="a/model"))
    window.config.active_provider_name = "default"
    window.config.scene_model = window.config.plot_model = None
    dialog = _settings(window)
    assert dialog.scene_model.text() == "" and dialog.plot_model.text() == ""
    dialog._fill_recommended()
    assert dialog.scene_model.text() == "small/scene"
    assert dialog.plot_model.text() == "small/plot"
    assert dialog.lore_model.text() == "small/lore"
    assert window.config.scene_model is None  # not until Save
    dialog._save()
    assert window.config.scene_model == "small/scene"
    assert window.config.plot_model == "small/plot"

    # Another endpoint: the ids aren't its own, so the button says so.
    dialog = _settings(window)
    dialog.base_url.setText("https://openrouter.ai/api/v1")
    dialog.scene_model.setText("")
    dialog._fill_recommended()
    assert dialog.scene_model.text() == ""
    assert "NanoGPT" in dialog.recommended_note.text()

    # A new setup starts with them, on NanoGPT only.
    fresh = SettingsDialog(Config(), None, window, catalog=window.catalog)
    assert fresh.scene_model.text() == "small/scene"
    fresh.api_key.setText("key")
    fresh._save()
    assert fresh.config.scene_model == "small/scene"
    elsewhere = SettingsDialog(Config(), None, window, catalog=window.catalog)
    elsewhere.base_url.setText("https://openrouter.ai/api/v1")
    elsewhere._save()
    assert elsewhere.config.scene_model is None and elsewhere.config.plot_model is None


def test_dice_rolls_are_a_view_choice(app, window: MainWindow):
    from sealedlore.storage.repository import load_config

    assert window.dice_rolls_action.isChecked() == window.config.show_dice_rolls
    window.dice_rolls_action.setChecked(False)
    assert window.config.show_dice_rolls is False
    assert load_config(root=window.root).show_dice_rolls is False


# --- menus -------------------------------------------------------------------------------


def _menu(window: MainWindow, title: str):
    return next(a.menu() for a in window.menuBar().actions() if a.text().replace("&", "") == title)


def _items(menu) -> list[str]:
    return [a.text().replace("&", "") for a in menu.actions() if not a.isSeparator()]


def test_the_menus_are_grouped(app, window: MainWindow, monkeypatch):
    file_items = _items(_menu(window, "File"))
    # One import for every kind of file; a link is a source, not a kind.
    assert [i for i in file_items if i.startswith("Import")] == [
        "Import…",
        "Import from a link…",
    ]
    story = _menu(window, "Story")
    assert _items(window.export_menu) == [
        "Scenario…",
        "Story backup…",
        "Markdown (this branch)…",
        "Current chapter as Markdown…",
        "SillyTavern card…",
        "SillyTavern lorebook…",
    ]
    assert "Export" in _items(story) and not any("background" in i for i in _items(story))
    assert {"Show dice rolls", "Background picture…", "Clear background"} <= set(
        _items(_menu(window, "View"))
    )
    opened: list[str] = []
    import sealedlore.gui.main_window as main_window

    monkeypatch.setattr(
        main_window.QDesktopServices,
        "openUrl",
        lambda url: opened.append(url.toLocalFile()) or True,
    )
    help_menu = _menu(window, "Help")
    next(a for a in help_menu.actions() if "Plot format guide" in a.text()).trigger()
    assert opened and opened[0].endswith("SampleStories")
    # The guide to wording a plot opens itself, not the folder.
    writing = "Writing a plot that plays well"
    next(a for a in help_menu.actions() if a.text().replace("&", "") == writing).trigger()
    assert opened[-1].endswith("SampleStories/WRITING_PLOTS.md")


# --- scrolling the inspector's pages --------------------------------------------------


def _wheel(widget, notches: int = -1) -> None:
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent

    local = QPointF(5, 5)
    event = QWheelEvent(
        local,
        QPointF(widget.mapToGlobal(local.toPoint())),
        QPoint(0, 0),
        QPoint(0, 120 * notches),
        Qt.NoButton,
        Qt.NoModifier,
        Qt.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_no_inspector_page_asks_for_more_than_its_floor(app, window: MainWindow):
    """A page wider than the Inspector's floor widens the window: in one row
    the Lore page's buttons asked 433px here, and with Windows' fonts the
    window passed 1,282px (the lab's Windows 11, Nov 20 2026). Rows wrap."""
    from sealedlore.gui.main_window import INSPECTOR_PAGES_FLOOR

    needs_real_fonts()
    tabs = window.right_tabs
    for index in range(tabs.count()):
        if tabs.isTabVisible(index):
            tabs.setCurrentIndex(index)
            settle(app)
            width = tabs.widget(index).minimumSizeHint().width()
            assert width <= INSPECTOR_PAGES_FLOOR, (tabs.tabText(index), width)


def test_at_the_default_size_nothing_is_cut_off_at_the_side(app, window: MainWindow):
    from PySide6.QtWidgets import QScrollArea

    window.resize(1280, 860)  # the window's own default
    settle(app)
    tabs = window.right_tabs
    for index in range(tabs.count()):
        if not tabs.isTabVisible(index):
            continue
        tabs.setCurrentIndex(index)
        settle(app)
        for area in tabs.widget(index).findChildren(QScrollArea):
            form = area.widget()
            if form is None or area.objectName() == "transcript":
                continue
            assert form.width() <= area.viewport().width(), tabs.tabText(index)
            # The mechanism, whatever this cast's widths: the area asks for
            # its form's width, so the dock can't shrink below it (on the
            # long story the Cast form ran 46px past the edge).
            assert area.minimumSizeHint().width() >= form.minimumSizeHint().width(), tabs.tabText(
                index
            )
    assert window.minimumSizeHint().width() <= 1282


def test_the_wheel_scrolls_the_page_not_the_combo_under_it(app, window: MainWindow):
    from PySide6.QtWidgets import QComboBox, QScrollArea

    window.resize(1280, 700)
    tabs = window.right_tabs
    tabs.setCurrentWidget(window.style_panel)
    settle(app)
    area = window.style_panel.findChild(QScrollArea)
    bar = area.verticalScrollBar()
    assert bar.maximum() > 0
    combo = next(c for c in window.style_panel.findChildren(QComboBox) if c.isVisible())
    before = combo.currentIndex()
    _wheel(combo)
    settle(app)
    assert combo.currentIndex() == before, "the story's style changed under the wheel"
    assert bar.value() > 0, "the page didn't scroll"
    # Clicked into, a combo takes the wheel as usual.
    combo.setFocus()
    settle(app)
    _wheel(combo)
    settle(app)
    assert combo.currentIndex() != before or combo.count() == before + 1


# --- no story open ---------------------------------------------------------------------


def test_with_no_story_open_the_window_says_so_and_offers_a_start(app, tmp_path: Path, story, cast):
    from sealedlore.gui.composer import NO_STORY_PLACEHOLDER

    needs_real_fonts()  # the dock's width follows the forms' text
    save_story_bundle(StoryBundle(story=story, cast=cast, nodes=make_exchange(2)), root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.resize(1920, 1050)  # 1080p, the floor
    window.show()
    settle(app)
    try:
        tabs = window.right_tabs
        # Greyed forms looked usable and answered nothing, scrollbars included.
        assert tabs.is_empty_shown()
        assert not tabs.isTabVisible(tabs.indexOf(window.plot_panel))
        # The start page in the transcript's place, every way to begin a card
        # (gui/start_page.py), the story played last first; the composer and
        # the row above the transcript put away, greyed they only looked usable.
        assert window.centre_stack.currentWidget() is window.start_page
        cards = window.start_page.cards
        assert {"premise", "blank", "chat", "import", "collection", f"open:{story.id}"} <= set(
            cards
        )
        assert not window.composer.isVisible() and _top_row_hidden(window)
        assert window.composer.input.placeholderText() == NO_STORY_PLACEHOLDER
        assert not window.story_menu.menuAction().isVisible()
        assert not window.close_story_action.isVisible()
        # The side panel is the open story's: away with none open (its empty
        # page only said to open one), so the start page has the room.
        assert window.inspector_dock.isHidden()

        # The list kept beside the story, so only the forms could move the dock.
        window.config.stories_list = True
        cards[f"open:{story.id}"].activated.emit()
        settle(app)
        assert window.session is not None and window.session.story.id == story.id
        assert not tabs.is_empty_shown()
        assert window.centre_stack.currentWidget() is window.transcript
        assert window.composer.isVisible() and _top_row_shown(window)
        assert window.composer.input.placeholderText() != NO_STORY_PLACEHOLDER
        assert window.story_menu.menuAction().isVisible()
        assert window.close_story_action.isVisible()
        assert not window.inspector_dock.isHidden()

        window._close_story()
        settle(app)
        assert tabs.is_empty_shown() and window.inspector_dock.isHidden()
        assert window.centre_stack.currentWidget() is window.start_page
    finally:
        window.close()


def _shown(menu) -> list[str]:
    return [
        a.text().replace("&", "") for a in menu.actions() if a.isVisible() and not a.isSeparator()
    ]


def test_the_file_menu_has_one_new_and_only_what_applies(app, tmp_path: Path, story, cast):
    """The author (Oct 18 2026): New story, from a premise, simple chat, from
    a sample and Import side by side, and Close story with nothing open. One
    New… shows every way to begin, said; Close story and the Story menu are
    there only while a story is."""
    from PySide6.QtGui import QKeySequence

    save_story_bundle(StoryBundle(story=story, cast=cast, nodes=make_exchange(2)), root=tmp_path)
    window = MainWindow(root=tmp_path, use_mock=True)
    window.show()
    settle(app)
    try:
        file_menu = window.menuBar().actions()[0].menu()
        assert _shown(file_menu) == [
            "New…",
            "Import…",
            "Import from a link…",
            "Your characters…",
            "Lorebooks…",
            "Plot file editor…",
            "Settings…",
            "Prompts (advanced)…",
            "Phone access",
            "Phone devices…",
            "Quit",
        ]
        bar = [a.text().replace("&", "") for a in window.menuBar().actions() if a.isVisible()]
        assert bar == ["File", "View", "Help"]
        # A story saves itself as it goes; Ctrl+S still saves at once.
        assert any(a.shortcut() == QKeySequence(QKeySequence.Save) for a in window.actions())

        window.open_story(story.id)
        settle(app)
        assert "Close story" in _shown(file_menu)
        bar = [a.text().replace("&", "") for a in window.menuBar().actions() if a.isVisible()]
        assert bar == ["File", "Story", "View", "Help"]
        # Begun, it can only restart: Start story… is put away.
        assert "Start story…" not in _shown(window.story_menu)
        assert "Restart as new playthrough…" in _shown(window.story_menu)
    finally:
        window.close()


def _start_screen(app, tmp_path: Path, provider=None) -> MainWindow:
    """A real (not mock) window with no story open over this config."""
    from sealedlore.models.config import Config
    from sealedlore.storage.repository import save_config

    config = Config()
    if provider is not None:
        config.providers.append(provider)
        config.active_provider_name = provider.name
    save_config(config, root=tmp_path)
    window = MainWindow(root=tmp_path)
    window.show()
    settle(app)
    return window


def _start_screen_text(window: MainWindow) -> tuple[str, set[str]]:
    from PySide6.QtWidgets import QLabel, QPushButton

    labels = [
        label.text()
        for label in window.transcript.findChildren(QLabel)
        if label.isVisible() and label.objectName() in {"welcome", "placeholder"}
    ]
    buttons = {b.text() for b in window.transcript.findChildren(QPushButton) if b.isVisible()}
    return "\n".join(labels), buttons


def test_a_first_run_is_welcomed_with_how_to_set_up(app, tmp_path: Path):
    """No endpoint: say what to set up, recommend nano-gpt with its plain link
    first and the developer's referral link second, saying what it does."""
    from sealedlore.gui.app import load_stylesheet

    before = app.styleSheet()
    app.setStyleSheet(load_stylesheet())  # unstyled, the column lays out zero high
    window = _start_screen(app, tmp_path)
    try:
        text, buttons = _start_screen_text(window)
        assert "Welcome to SealedLore" in text
        assert 'href="https://nano-gpt.com/"' in text
        assert 'href="https://nano-gpt.com/r/cDT4qL3x"' in text
        assert text.index('href="https://nano-gpt.com/"') < text.index("/r/cDT4qL3x")
        assert "5% discount" in text and "up to 10%" in text
        # The website and the API's default route alike.
        assert "most NanoGPT website and API default route usage" in text
        assert "doesn't discount" not in text
        assert "Still missing" not in text  # nothing is set: the steps say it all
        assert buttons == {"Set up NanoGPT…", "Set up Kitani…", "Import…"}
        # It opens at its heading, not followed to its last steps. The view is
        # made shorter than the page can be in any font (on the CI runner's
        # fonts the page fit a 500 px window, and there was nothing to scroll).
        assert not window.composer.isVisible() and _top_row_hidden(window)
        window.transcript.setFixedHeight(200)
        settle(app)
        bar = window.transcript.verticalScrollBar()
        assert bar.maximum() > 0 and bar.value() == 0
    finally:
        window.close()
        app.setStyleSheet(before)


def test_the_welcome_names_only_what_is_still_missing(app, tmp_path: Path):
    from sealedlore.models.config import ProviderConfig

    window = _start_screen(app, tmp_path, ProviderConfig(name="default", api_key="sk-test"))
    try:
        text, buttons = _start_screen_text(window)
        assert "Still missing: a story model." in text
        assert buttons == {"Open Settings…", "Import…"}, "an endpoint saved: Settings as it is"
    finally:
        window.close()


def test_a_local_server_needs_no_key_to_start(app, tmp_path: Path):
    from sealedlore.models.config import ProviderConfig

    local = ProviderConfig(name="local", base_url="http://localhost:8080/v1", model="m")
    window = _start_screen(app, tmp_path, local)
    try:
        assert window.centre_stack.currentWidget() is window.start_page
        assert "blank" in window.start_page.cards
    finally:
        window.close()


def test_saving_settings_replaces_the_welcome(app, tmp_path: Path, monkeypatch):
    from PySide6.QtCore import QEvent

    from sealedlore.gui import main_window
    from sealedlore.models.config import ProviderConfig

    class FilledIn:
        Accepted = 1

        class saved:  # noqa: N801 - the dialog's signal, which this one never sends
            @staticmethod
            def connect(_slot) -> None:
                pass

        def __init__(self, config, *args, **kwargs) -> None:
            self.config = config

        def exec(self) -> int:
            self.config.providers.append(
                ProviderConfig(name="default", api_key="sk-test", model="some/model")
            )
            self.config.active_provider_name = "default"
            return self.Accepted

        def deleteLater(self) -> None:  # noqa: N802 - the window frees its dialogs
            pass

    window = _start_screen(app, tmp_path)
    try:
        monkeypatch.setattr(main_window, "SettingsDialog", FilledIn)
        window.open_settings()
        # The old welcome is deleted later: flush it before looking.
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        settle(app)
        assert window.centre_stack.currentWidget() is window.start_page
        assert "blank" in window.start_page.cards
    finally:
        window.close()


def test_the_prompt_copies_in_one_click(app, window: MainWindow):
    inspector = window.inspector
    window.right_tabs.setCurrentWidget(inspector)
    window._reassemble_inspector()
    settle(app)
    assert inspector.copy_text.isEnabled()
    inspector.copy_text.click()
    copied = QApplication.clipboard().text()
    assert copied.startswith("===== SYSTEM =====")
    assert "===== USER =====" in copied
    system = inspector._messages[0].text
    assert system in copied, "the whole system prompt, unaltered"
    inspector.copy_json.click()
    import json

    payload = json.loads(QApplication.clipboard().text())
    assert payload["messages"]
    assert inspector.copy_json.text() == "Copied"

    window._close_story()
    settle(app)
    assert not inspector.copy_text.isEnabled()


def test_a_new_opening_on_a_started_story_offers_a_new_playthrough(app, window, monkeypatch):
    """The opening looked like the one thing a started story couldn't change:
    saved in Setup, it did nothing. Now saving it offers a new playthrough."""
    from PySide6.QtWidgets import QDialogButtonBox, QMessageBox

    from sealedlore.gui import main_window as mw
    from sealedlore.models.scene import OffstageCharacter

    # Who is nearby at the start (a drafted story sets it) isn't on the tab,
    # and a Save used to drop it: every Save then looked like a new start.
    start = window.session.story.setup.starting_scene
    start.offstage_but_nearby = [OffstageCharacter(character_id="char-serrik", note="at the bar")]
    start.privacy = "private"

    asked: list[str] = []
    restarted: list[bool] = []
    monkeypatch.setattr(window, "restart_story", lambda: restarted.append(True))

    def answer(*args, **kwargs):
        asked.append(args[1])
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)

    def run_setup(change):
        class Dialog(mw.SetupDialog):
            def exec(self):  # noqa: A003 - Qt naming
                change(self)
                self.findChild(QDialogButtonBox).accepted.emit()  # Save
                return mw.SetupDialog.Accepted

        monkeypatch.setattr(mw, "SetupDialog", Dialog)
        window.open_setup()

    run_setup(lambda d: None)  # saved unchanged
    run_setup(lambda d: d.description.setPlainText("A new blurb"))
    assert not asked, "only a change to how it starts asks"
    start = window.session.story.setup.starting_scene
    assert [o.note for o in start.offstage_but_nearby] == ["at the bar"]
    assert start.privacy == "private"

    run_setup(lambda d: d.opening.setPlainText("John is stranded; Jane comes looking."))
    assert asked == ["Start a new playthrough?"]
    assert restarted == [True]
    assert window.session.story.setup.opening_text.startswith("John is stranded")


def _roster(panel) -> dict[str, bool]:
    from PySide6.QtWidgets import QCheckBox

    return {
        panel.roster.item(row, 1).text(): panel.roster.cellWidget(row, 0)
        .findChild(QCheckBox)
        .isChecked()
        for row in range(panel.roster.rowCount())
        if panel.roster.item(row, 1) is not None  # the supporting heading
    }


def test_people_come_first_and_the_scene_lists_the_supporting_characters(
    app, window: MainWindow, monkeypatch
):
    """Playtesting: the scene read is wrong too often to go unwatched. The long
    test story's cast is two people and the station's regulars are supporting cards,
    so the roster showed two rows and the rest was a comma list. Since Oct 18
    2026 a story without a map opens on People, who is here by their faces
    (the author: keep it visual), with the Scene page a click away."""
    from PySide6.QtWidgets import QCheckBox

    from sealedlore.models.character import Character

    assert window.right_tabs.currentWidget() is window.people_page
    first = next(i for i in range(window.right_tabs.count()) if window.right_tabs.isTabVisible(i))
    assert window.right_tabs.tabText(first) == "People"  # Map comes first only with a map
    window.right_tabs.setCurrentWidget(window.cast_page)
    window.open_story(window.session.story.id)
    assert window.right_tabs.currentWidget() is window.people_page, "a story opens on People"

    session = window.session
    hale = Character(id="sup-hale", name="Frank Hale")
    rosa = Character(id="sup-rosa", name="Rosa Delgado")
    session.supporting.extend([hale, rosa])
    session.story.scene.present_others = ["Sergeant Hale", "a gate guard"]
    session.story.scene.tracked = False
    window._refresh_scene_panel()
    panel = window.scene_panel
    rows = _roster(panel)
    assert "Serrik Vaun  · you" in rows, "the character being played is marked"
    assert rows["Frank Hale"] is True, "matched by name: 'Sergeant Hale'"
    assert rows["Rosa Delgado"] is False
    assert panel.others.text() == "a gate guard", "only people without a card"
    assert panel.roster.item(len(session.cast), 0).text() == "Supporting characters"
    assert panel.roster.verticalScrollBar().maximum() == 0, "every row shows"

    def box(name: str) -> QCheckBox:
        row = next(
            r
            for r in range(panel.roster.rowCount())
            if panel.roster.item(r, 1) is not None and panel.roster.item(r, 1).text() == name
        )
        return panel.roster.cellWidget(row, 0).findChild(QCheckBox)

    box("Rosa Delgado").setChecked(True)
    scene = session.story.scene
    assert scene.present_others == ["Sergeant Hale", "Rosa Delgado", "a gate guard"]
    assert scene.tracked, "saying who is here keeps track of everyone"
    box("Frank Hale").setChecked(False)
    assert scene.present_others == ["Rosa Delgado", "a gate guard"]

    # The plot's hidden people stay off the roster, as on the Cast page.
    monkeypatch.setattr(session, "hidden_ids", lambda *a, **k: {"sup-rosa"})
    window._refresh_scene_panel()
    assert not any(name.startswith("Rosa") for name in _roster(panel))
    assert window.minimumSizeHint().width() <= 1220


def test_the_arrows_swap_a_take_in_place(app, window: MainWindow):
    """The author's rule: a take is another version of one passage. ‹ › on an
    older passage used to switch lines, taking along what followed it."""
    from PySide6.QtWidgets import QToolButton

    from sealedlore.providers.mock import MockChatProvider

    session = window.session
    session.provider = MockChatProvider(["A second take of turn 0."])
    list(session.regenerate("a0"))
    window.reload_transcript()
    settle(app)
    retake = session.path()[1]
    widget = window.transcript.message_widget(retake.id)
    assert widget.variant_label.text() == "2 / 2"
    assert window.transcript.message_widget("u1").variant_label is None, "turns have no takes"

    back = next(b for b in widget.findChildren(QToolButton) if b.text() == "‹")
    back.click()
    settle(app)
    assert [n.id for n in session.path()] == ["u0", "a0", "u1", "a1"]
    assert session.story.active_leaf_id == "a1", "the story after it stays"


def _top_row(window: MainWindow) -> list[bool]:
    """Whether each of the row above the transcript shows: Stories, the
    view toggle, Find, the map's button and the branch bar."""
    return [
        w.isVisible()
        for w in (
            window.stories_button,
            window.view_toggle,
            window.find_button,
            window.branch_bar,
        )
    ]


def _top_row_shown(window: MainWindow) -> bool:
    return all(_top_row(window)[:3])


def _top_row_hidden(window: MainWindow) -> bool:
    return not any(_top_row(window))


def _wait_idle(app, window: MainWindow, timeout: float = 20.0) -> None:
    import time

    deadline = time.monotonic() + timeout
    while window._busy:
        assert time.monotonic() < deadline, "the job never finished"
        app.processEvents()
        time.sleep(0.005)
    settle(app)


def test_a_branch_is_made_by_rewriting_and_the_bar_names_it(app, window: MainWindow, monkeypatch):
    """The author's rule (Sept 2026): editing an earlier message forks, and a
    branch has a name, shown above the transcript. Branch from here is gone."""
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from sealedlore.providers.mock import MockChatProvider

    session = window.session
    bar = window.branch_bar
    assert bar.button.text().startswith("Main") and bar.hint.text() == "the only one"
    widget = window.transcript.message_widget("u1")
    assert "rewrite" in widget.actions_ and "branch" not in widget.actions_

    # An author turn, rewritten: a new branch, answered at once.
    window._current_provider = lambda: MockChatProvider(["The new branch's reply."])
    widget.begin_edit(rewrite=True)
    widget._editor.setPlainText("Author turn 1, another way.")
    widget._commit_edit()
    _wait_idle(app, window)
    assert [n.content for n in session.path()][-2:] == [
        "Author turn 1, another way.",
        "The new branch's reply.",
    ]
    assert bar.button.text().startswith("Branch 2") and bar.hint.text() == "2 branches"
    start = session.path()[2]
    label = window.transcript.message_widget(start.id).branch_label
    assert label is not None and "Branch “Branch 2” starts here" in label.text()

    # Switch back through the bar; the old line is whole.
    main_action = next(a for a in bar.menu.actions() if a.text().startswith("Main"))
    main_action.trigger()
    assert [n.id for n in session.path()] == ["u0", "a0", "u1", "a1"]

    # Rename, then delete, from the bar.
    window._switch_branch(start.id)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("What if", True))
    next(a for a in bar.menu.actions() if a.text().startswith("Rename")).trigger()
    assert bar.button.text().startswith("What if")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    next(a for a in bar.menu.actions() if a.text().startswith("Delete")).trigger()
    assert bar.button.text().startswith("Main") and len(session.branch_list()) == 1
    assert session.story.active_leaf_id == "a1"


def test_rewriting_a_passage_waits_for_the_author(app, window: MainWindow):
    session = window.session
    widget = window.transcript.message_widget("a0")
    widget.begin_edit(rewrite=True)
    widget._editor.setPlainText("The author's own version.")
    widget._commit_edit()
    settle(app)
    assert not window._busy, "nothing is sent"
    assert [n.content for n in session.path()] == ["Author turn 0.", "The author's own version."]
    assert window.branch_bar.button.text().startswith("Branch 2")


def test_a_new_branch_is_named_in_its_editor(app, window: MainWindow):
    """⋯ → New branch from here… takes a name beside its Save button; blank
    is the next "Branch N", as its placeholder says."""
    session = window.session
    widget = window.transcript.message_widget("a0")
    action = widget.actions_["rewrite"]
    assert action.text() == "New branch from here…"
    action.trigger()
    assert widget._branch_name.placeholderText() == "Name (blank: Branch 2)"
    widget._editor.setPlainText("The author's own version.")
    widget._branch_name.setText("  Stay   aboard ")
    widget._commit_edit()
    settle(app)
    assert window.branch_bar.button.text().startswith("Stay aboard")
    assert session.path()[1].meta.branch_name == "Stay aboard"
    # Unchanged, from anywhere: still a branch.
    window._switch_branch(None)
    widget = window.transcript.message_widget("a1")
    widget.begin_edit(rewrite=True)
    widget._commit_edit()
    settle(app)
    assert [b.name for b in session.branch_list()] == ["Main", "Stay aboard", "Branch 3"]
    # The bar's menu tells them apart by how each begins.
    tips = {
        a.text().split("  ·")[0].strip(" ↳"): a.toolTip() for a in window.branch_bar.menu.actions()
    }
    assert tips["Stay aboard"] == "The author's own version."


def _map_window(app, window: MainWindow):
    from sealedlore.providers.mock import MockChatProvider

    session = window.session
    session.provider = MockChatProvider(["A reply on the new branch."])
    list(session.rewrite_from("u1", "Author turn 1, another way, and at some length."))
    window.refresh_branch_bar()
    window.branch_bar.map_button.click()
    settle(app)
    return session, window.story_map.view


def test_clicking_a_branch_on_the_map_moves_to_it(app, window: MainWindow):
    """The author asked for a map of every branch, and to move between them
    by clicking: a click on a lane or its name picks that branch and the map
    stays; a double-click opens the story there; Esc goes back."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    session, view = _map_window(app, window)
    branch_start = session.path()[2].id
    assert window.map_shown() and not window.composer.isVisible()
    assert [lane.branch.name for lane in view.lanes] == ["Main", "Branch 2"]
    wait = QApplication.doubleClickInterval() + 60

    # Message 2 of Main: the story goes to Main, and the map stays.
    main = view.lanes[0]
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.point_for(main, 2))
    assert session.current_branch().start_id == branch_start, "a click waits for a double"
    QTest.qWait(wait)
    settle(app)
    assert session.current_branch().is_main and window.map_shown()
    assert view.lanes[0].branch.is_current, "redrawn with Main as the one read"
    assert window.branch_bar.button.text().startswith("Main")

    # Its name, beside the lane: that branch, at its end.
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.label_point(view.lanes[1]))
    QTest.qWait(wait)
    settle(app)
    assert session.current_branch().start_id == branch_start
    assert session.story.active_leaf_id == session.current_branch().end_id, "its end"

    # A double-click on Main's first message opens the story there.
    QTest.mouseDClick(view.viewport(), Qt.LeftButton, pos=view.point_for(view.lanes[0], 1))
    QTest.qWait(wait)
    settle(app)
    assert not window.map_shown() and window.composer.isVisible()
    assert session.current_branch().is_main
    assert not window.branch_bar.map_button.isChecked()

    window.show_map(True)
    window._on_escape()
    assert not window.map_shown()


def test_the_map_shows_how_each_branch_begins_and_its_card_stays(app, window: MainWindow):
    """Each lane is labelled with the opening of the message rewritten for
    it; hovering shows a card that stays while it is read (a tooltip went
    as soon as the pointer moved)."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QGraphicsSimpleTextItem

    from sealedlore.gui import story_map

    needs_real_fonts()  # how many words fit the gap between lanes
    _session, view = _map_window(app, window)
    texts = [i.text() for i in view.scene().items() if isinstance(i, QGraphicsSimpleTextItem)]
    assert any(t.startswith("“Author turn 1, another way") for t in texts), texts

    def move(to: QPoint) -> None:
        event = QMouseEvent(
            QMouseEvent.MouseMove,
            to,
            view.viewport().mapToGlobal(to),
            Qt.NoButton,
            Qt.NoButton,
            Qt.NoModifier,
        )
        view.mouseMoveEvent(event)

    move(view.point_for(view.lanes[1], 4))
    card = view.card
    assert card.isVisible() and "Branch 2" in card.text()
    assert "Begins: “Author turn 1, another way" in card.text()
    move(QPoint(2, view.viewport().height() - 2))  # off every lane
    assert card.isVisible(), "it lingers once the pointer has gone"
    card._linger.setInterval(1)
    from PySide6.QtTest import QTest

    QTest.qWait(30)
    assert not card.isVisible()
    assert story_map.CARD_LINGER_MS >= 1000


def test_the_map_zooms_with_its_buttons(app, window: MainWindow):
    _session, view = _map_window(app, window)
    story_map = window.story_map
    before = view.zoom()
    story_map.zoom_in.click()
    assert view.zoom() > before
    story_map.zoom_out.click()
    story_map.zoom_out.click()
    assert view.zoom() < before
    story_map.fit_button.click()
    assert abs(view.zoom() - story_map.fit_zoom()) < 1e-6
    # A branch picked on the map keeps the zoom it was read at.
    story_map.zoom_in.click()
    kept = view.zoom()
    window._select_from_map(None, None)
    assert view.zoom() == kept


def test_the_text_size_reaches_every_part_of_the_window(app, window: MainWindow):
    """For people with poor eyesight: View → Text size scales every font the
    stylesheet sets, the application font, and the map's, and is kept."""
    from PySide6.QtCore import QEvent

    from sealedlore.gui import text_size
    from sealedlore.gui.app import load_stylesheet
    from sealedlore.storage.repository import load_config

    # A stylesheet change restyles every widget alive: earlier tests' closed
    # windows made this take a minute in the suite (half a second in the app).
    for other in app.topLevelWidgets():
        if isinstance(other, MainWindow) and other is not window:
            other.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    app.setStyleSheet(load_stylesheet())
    points = app.font().pointSizeF()
    try:
        window.text_size_choices[1.5].trigger()
        assert "font-size: 21px" in app.styleSheet(), "QWidget's 14px"
        assert app.font().pointSizeF() == points * 1.5
        assert text_size.points(8) == 12
        assert load_config(root=window.root).text_scale == 1.5
        assert window.text_size_choices[1.5].isChecked()
        larger = next(
            a
            for a in window.findChildren(type(window.text_size_choices[1.0]))
            if a.text() == "&Larger"
        )
        larger.trigger()
        assert window.config.text_scale == 1.75
        assert window.transcript.message_widget("a1") is not None, "rebuilt"
    finally:
        window.set_text_scale(1.0)
        app.setStyleSheet("")
    assert app.font().pointSizeF() == points


def test_a_stylesheet_scales_only_its_font_sizes():
    from sealedlore.gui.text_size import scaled_stylesheet, step

    qss = "QWidget { font-size: 14px; padding: 7px 10px; }\n#a { font-size:11px }"
    assert scaled_stylesheet(qss, 1.3) == (
        "QWidget { font-size: 18px; padding: 7px 10px; }\n#a { font-size:14px }"
    )
    assert step(1.0, 1) == 1.15 and step(1.0, -1) == 0.9 and step(2.0, 1) == 2.0


def test_regenerating_an_older_passage_in_the_window_keeps_the_story(app, window: MainWindow):
    from sealedlore.providers.mock import MockChatProvider

    window._current_provider = lambda: MockChatProvider(["A new take of turn 0."])
    window._regenerate_node("a0")
    _wait_idle(app, window)
    path = window.session.path()
    assert [n.content for n in path][1] == "A new take of turn 0."
    assert [n.id for n in path][2:] == ["u1", "a1"], "the story after it stays"
    assert window.transcript.message_widget(path[1].id).variant_label.text() == "2 / 2"
    assert len(window.session.branch_list()) == 1


def test_saving_an_edit_keeps_the_readers_place(app, tmp_path: Path, story, cast):
    """Playtesting: Save rebuilt the transcript and dropped the reader at the
    bottom, when Cancel left them where they were."""
    from PySide6.QtTest import QTest

    from sealedlore.gui.app import load_stylesheet

    bundle = StoryBundle(story=story, cast=cast, nodes=make_exchange(20))
    bundle.story.active_leaf_id = "a19"
    save_story_bundle(bundle, root=tmp_path)
    # Offscreen with no stylesheet, the column never lays its messages out
    # (all zero high); the app always has one.
    app.setStyleSheet(load_stylesheet())
    window = MainWindow(root=tmp_path, use_mock=True)
    window.resize(1366, 768)
    window.show()
    try:
        window.open_story(story.id)
        QTest.qWait(200)
        view = window.transcript
        view.scroll_to_node("a10")
        QTest.qWait(60)
        bar = view.verticalScrollBar()
        widget = view.message_widget("a10")
        offset = widget.y() - bar.value()
        assert bar.value() < bar.maximum() - 200, "the test starts away from the end"

        widget.begin_edit()
        widget._editor.setPlainText("The world answers, turn 10, corrected.")
        widget._commit_edit()
        QTest.qWait(120)
        settle(app)
        edited = view.message_widget("a10")
        assert edited is not widget and edited.body.text().endswith("corrected.")
        assert abs((edited.y() - bar.value()) - offset) <= 2, "the message stays put"
        assert bar.value() < bar.maximum() - 200
    finally:
        window.close()
        app.setStyleSheet("")


def test_a_wrap_row_keeps_one_line_while_it_fits_and_wraps_whole_groups(app):
    """Under a large text size the composer's rows held the window past a
    laptop's width; they wrap instead, a caption staying with its control."""
    from PySide6.QtWidgets import QLabel, QPushButton

    from sealedlore.gui.wrap_row import WrapRow

    host = QWidget()
    row = WrapRow(host)
    groups = []
    for name in ("One", "Two", "Three"):
        caption, button = QLabel(name), QPushButton(f"{name} button")
        for widget in (caption, button):
            widget.setFixedWidth(100)
        row.add_group([caption, button])
        groups.append((caption, button))
    host.resize(700, 200)
    host.show()
    settle(app)

    def line(widget: QWidget) -> int:
        return widget.geometry().center().y()

    assert len({line(w) for g in groups for w in g}) == 1, "one line while it fits"
    one_line = row.heightForWidth(700)

    host.resize(440, 200)
    settle(app)
    assert line(groups[0][0]) == line(groups[0][1]) == line(groups[1][1])
    assert line(groups[2][0]) == line(groups[2][1]) > line(groups[0][0]), "down a line, whole"
    assert row.heightForWidth(440) > one_line
    assert row.minimumSize().height() >= row.heightForWidth(440), "nothing below overlaps it"
    assert row.minimumSize().width() == 208, "the widest group, not the whole row"
    host.close()


def test_the_transcripts_place_asks_only_for_the_page_showing(app, window: MainWindow):
    stack = window.centre_stack
    assert stack.minimumSizeHint().height() == window.transcript.minimumSizeHint().height()
    window.show_map(True)
    assert stack.minimumSizeHint().height() == window.story_map.minimumSizeHint().height()


def test_the_prompt_tab_points_out_notes_that_say_who_plays_whom(app, window: MainWindow):
    window._reassemble_inspector()
    assert "who plays whom" not in window.inspector.summary.text()
    window.session.story.style.notes = "Keep it grim. The author now plays Serrik Vaun."
    window._reassemble_inspector()
    assert "Style notes say who plays whom (1 sentence)" in window.inspector.summary.text()


def test_the_prompt_tab_goes_back_to_the_whole_request(app, window: MainWindow):
    """The author: the whole request showed first, but once a section was
    chosen nothing in the list went back to it. Its own row comes first, and
    a section chosen stays chosen when the prompt is assembled again."""
    from sealedlore.gui.inspector import WHOLE_REQUEST

    window._reassemble_inspector()
    inspector = window.inspector
    whole = inspector.sections.topLevelItem(0)
    assert whole.text(0) == WHOLE_REQUEST and inspector.sections.currentItem() is whole
    request = inspector.payload.toPlainText()
    assert request == inspector._payload_json and request.startswith("{")
    section = inspector.sections.topLevelItem(1)
    name = section.data(0, 0x0100)
    inspector.sections.setCurrentItem(section)
    assert inspector.payload.toPlainText() != request
    window._reassemble_inspector()  # every row is made again
    assert inspector.sections.currentItem().data(0, 0x0100) == name
    inspector.sections.setCurrentItem(inspector.sections.topLevelItem(0))
    assert inspector.payload.toPlainText() == request


def test_setup_sets_the_style_before_the_story_begins(app, window: MainWindow, monkeypatch):
    """The author (Sept 2026): a new story's style could only be set once it had
    begun, its opening already written. Setup has the Style form; it edits a
    copy, so Cancel changes nothing, and the Style page follows a Save."""
    from PySide6.QtWidgets import QDialogButtonBox

    import sealedlore.gui.main_window as mw

    story = window.session.story

    def run_setup(change, save=True):
        class Dialog(mw.SetupDialog):
            def exec(self):  # noqa: A003 - Qt naming
                change(self)
                if save:
                    self.findChild(QDialogButtonBox).accepted.emit()
                    return mw.SetupDialog.Accepted
                return mw.SetupDialog.Rejected

        monkeypatch.setattr(mw, "SetupDialog", Dialog)
        return window.open_setup()

    def second_person(dialog):
        panel = dialog.style_panel
        panel.person.setCurrentIndex(panel.person.findData("second"))
        panel.length.setCurrentIndex(panel.length.findData("brief"))

    assert run_setup(second_person, save=False) is False
    assert story.style.person != "second", "Cancel leaves the style as it was"
    assert run_setup(second_person) is True
    assert window.session.story.style.person == "second"
    assert window.session.story.style.response_style == "brief"
    # The Style page edits the style Setup saved, not the one it replaced.
    page = window.style_panel
    page.tense.setCurrentIndex(page.tense.findData("present"))
    assert window.session.story.style.tense == "present"
    assert "Brief" in window.composer.length.itemText(0), "the story default follows"


def test_a_premise_draft_begins_only_once_setup_is_saved(app, window: MainWindow, monkeypatch):
    import sealedlore.gui.main_window as mw

    started: list[bool] = []
    monkeypatch.setattr(window, "start_story", lambda: started.append(True))
    monkeypatch.setattr(window, "_needs_provider", lambda: False)
    story_id = window.session.story.id

    class Draft:
        def build(self, **_):
            return window.session.bundle, []

    class Generate:
        Accepted = 1

        def __init__(self, *a, **k):
            self.draft = Draft()

        def exec(self):  # noqa: A003 - Qt naming
            return 1

        def model_text(self):
            return ""

        def plot_wishes(self):
            return None  # no plot: Start follows Setup at once

        def deleteLater(self):  # noqa: N802 - the window frees its dialogs
            pass

    monkeypatch.setattr(mw, "GenerateDialog", Generate)
    monkeypatch.setattr(window, "open_story", lambda _id: None)
    monkeypatch.setattr(window, "open_setup", lambda: False)
    window.new_story_from_premise()
    assert started == [] and window.session.story.id == story_id
    monkeypatch.setattr(window, "open_setup", lambda: True)
    window.new_story_from_premise()
    assert started == [True]


def test_an_import_opens_setup_before_it_begins(app, window: MainWindow, tmp_path, monkeypatch):
    """The author may want changes, the style above all, before an imported
    story's opening is written: Setup first, Start only once it is saved."""
    from sealedlore.storage.scenario import scenario_from_bundle, write_scenario

    path = tmp_path / "shared.sealedlore-scenario.json"
    write_scenario(path, scenario_from_bundle(window.session.bundle, {}))
    started: list[str] = []
    monkeypatch.setattr(window, "start_story", lambda: started.append(window.session.story.id))
    before = window.session.story.id

    monkeypatch.setattr(window, "open_setup", lambda: False)
    window._import_scenario(path)
    assert window.session.story.id != before, "the import is saved and opened"
    assert started == [], "Cancel in Setup: not begun"

    monkeypatch.setattr(window, "open_setup", lambda: True)
    window._import_scenario(path)
    assert started == [window.session.story.id]


def test_story_export_as_scenario_writes_a_file_the_import_reads_back(
    app, window: MainWindow, tmp_path, monkeypatch
):
    """Story → Export ▸ Scenario, through the window (the map mode archived,
    Oct 24 2026: it called a helper that had gone with the map, so the menu
    entry raised instead of writing)."""
    from sealedlore.gui import file_dialogs
    from sealedlore.storage.scenario import read_scenario

    path = tmp_path / "out.sealedlore-scenario.json"
    monkeypatch.setattr(file_dialogs, "save_file_name", lambda *a, **k: (str(path), ""))
    window.export_scenario()
    scenario = read_scenario(path)
    assert scenario.title == window.session.story.title
    assert [c.name for c in scenario.cast] == [c.name for c in window.session.cast]
    monkeypatch.setattr(window, "open_setup", lambda: False)
    before = window.session.story.id
    window._import_scenario(path)
    assert window.session.story.id != before


def test_person_and_tense_are_fixed_once_the_story_has_begun(app, window: MainWindow):
    """Shown greyed, for reference, with the way to a new telling. One not set
    may be set once; nothing is fixed before the first passage."""
    from sealedlore.gui.style_panel import StylePanel
    from sealedlore.models.story import StyleDirectives

    panel = StylePanel()
    panel.set_style(StyleDirectives(person="second", tense=None), started=False)
    assert panel.person.isEnabled() and panel.tense.isEnabled()
    assert panel.fixed_hint.isHidden()

    panel.set_started(True)
    assert not panel.person.isEnabled() and panel.tense.isEnabled()
    assert "Restart or Duplicate settings" in panel.fixed_hint.text()
    assert "Not set yet" in panel.fixed_hint.text()

    # Choosing the unset one doesn't lock it on the spot: a slip can be put right.
    panel.tense.setCurrentIndex(panel.tense.findData("past"))
    panel.set_started(True)  # the window asks after every job
    assert panel.tense.isEnabled()
    panel.set_style(panel._style)
    assert not panel.tense.isEnabled()

    # The window's page follows the story.
    started = bool(window.session.nodes)
    window.session.story.style.person = "third"
    window.style_panel.set_style(window.session.story.style, started=started)
    assert window.style_panel.person.isEnabled() is not started


def test_the_opening_asks_for_the_story_voice(app, window: MainWindow):
    from sealedlore.gui.setup_dialog import SetupDialog

    window.session.story.style.person = None
    window.session.story.style.tense = None
    dialog = SetupDialog(window.session.story, window.session.cast)
    assert "set them on the Style tab" in dialog.voice_hint.text()
    panel = dialog.style_panel
    panel.person.setCurrentIndex(panel.person.findData("second"))
    panel.tense.setCurrentIndex(panel.tense.findData("present"))
    assert "(second person, present tense, from the Style tab)" in dialog.voice_hint.text()
    dialog.deleteLater()


def test_the_menus_restart_opens_setup_first(app, window: MainWindow, monkeypatch):
    """Person and tense can change only in a new playthrough, so the menu's
    Restart lets them be set before its opening is written."""
    seen: list[bool] = []
    monkeypatch.setattr(window, "_open_new_bundle", lambda _b, review=False: seen.append(review))
    window.restart_action.trigger()
    window.restart_story()
    assert seen == [True, False]


def test_the_wheel_guard_reaches_controls_made_later(app, window: MainWindow):
    """The guard sits on each combo and spin box as it is polished, not on the
    whole application (every event through Python made long stories slow to
    build): a spin box made after the window, in a page that scrolls, is
    guarded too."""
    from PySide6.QtWidgets import QScrollArea, QSpinBox, QVBoxLayout

    area = QScrollArea()
    page = QWidget()
    layout = QVBoxLayout(page)
    spin = QSpinBox()
    spin.setRange(0, 100)
    spin.setValue(50)
    layout.addWidget(spin)
    layout.addSpacing(2000)
    area.setWidget(page)
    area.resize(300, 200)
    area.show()
    settle(app)
    spin.clearFocus()  # the first control takes focus as its window shows
    _wheel(spin)
    settle(app)
    assert spin.value() == 50, "the wheel changed a value it was only passing over"
    assert area.verticalScrollBar().value() > 0
    area.close()


def test_an_author_turn_s_ooc_note_is_edited_with_it_and_on_a_new_branch(app, window: MainWindow):
    """The author (Oct 2026): a past turn's OOC note could only be changed by
    Take back; Edit changed the body alone, and New branch from here… kept
    the old note. The editor carries the note for an author's turn (blank
    for none); a passage has no such field."""
    from sealedlore.providers.mock import MockChatProvider

    session = window.session
    turn = next(n for n in session.nodes if n.id == "u1")
    turn.ooc = "Keep it dark."
    window.reload_transcript()
    settle(app)
    widget = window.transcript.message_widget("u1")
    assert widget.ooc is not None and widget.ooc.text() == "OOC — Keep it dark."
    widget.begin_edit()
    assert widget._ooc_editor is not None and widget._ooc_editor.toPlainText() == "Keep it dark."
    assert widget.ooc.isHidden()
    widget._editor.setPlainText("Author turn 1, edited.")
    widget._ooc_editor.setPlainText("Keep it darker.")
    widget._commit_edit()
    settle(app)
    turn = next(n for n in session.nodes if n.id == "u1")
    assert turn.content == "Author turn 1, edited." and turn.ooc == "Keep it darker."
    # Cleared: the note is gone.
    widget = window.transcript.message_widget("u1")
    widget.begin_edit()
    widget._ooc_editor.setPlainText("  ")
    widget._commit_edit()
    settle(app)
    assert next(n for n in session.nodes if n.id == "u1").ooc is None
    assert window.transcript.message_widget("u1").ooc is None
    # A passage has no note to edit.
    passage = window.transcript.message_widget("a0")
    passage.begin_edit()
    assert passage._ooc_editor is None
    passage.cancel_edit()
    # A new branch from the turn takes the note as rewritten.
    window._current_provider = lambda: MockChatProvider(["The branch's reply."])
    widget = window.transcript.message_widget("u1")
    widget.begin_edit(rewrite=True)
    widget._editor.setPlainText("Author turn 1, another way.")
    widget._ooc_editor.setPlainText("A note for the branch.")
    widget._commit_edit()
    _wait_idle(app, window)
    start = session.path()[2]
    assert start.content == "Author turn 1, another way." and start.ooc == "A note for the branch."
    assert window.transcript.message_widget(start.id).ooc.text() == "OOC — A note for the branch."
