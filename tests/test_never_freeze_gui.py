"""Nothing waits without a limit, and quitting always ends the app: the
window's part (tests/test_never_freeze.py has the engine's and storage's)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from tests.test_never_freeze import _run_python  # noqa: E402

# --- quitting ends the process ----------------------------------------------------------


def test_the_app_ends_with_a_thread_python_would_join_still_at_work(tmp_path):
    """Python joins every thread that isn't a daemon as it ends (a library's
    pool, say): the window had closed and the process stayed, holding the
    data folder's lock. `_leave` ends it once the exit handlers have run."""
    printed = _run_python(
        """
        import atexit, threading
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from sealedlore.gui import app as gui_app

        forever = threading.Event()
        threading.Thread(target=forever.wait, daemon=False).start()
        atexit.register(lambda: print("exit handlers ran", flush=True))
        qt = QApplication([])
        QTimer.singleShot(0, qt.quit)
        raise SystemExit(gui_app._leave(qt.exec()))
        """,
        env={"HOME": str(tmp_path)},
    )
    assert "exit handlers ran" in printed


def test_the_app_ends_with_a_jobs_thread_still_running(tmp_path):
    """A job's QThread let go of (a Close it couldn't take in time) is
    destroyed running as Python ends, which Qt treats as fatal: the process
    ends before that."""
    printed = _run_python(
        """
        import atexit, threading
        from PySide6.QtCore import QObject, QTimer, Signal, Slot
        from PySide6.QtWidgets import QApplication
        from sealedlore.gui import app as gui_app
        from sealedlore.gui.workers import WorkerThread

        forever = threading.Event()

        class Job(QObject):
            @Slot()
            def run(self):
                forever.wait()

        atexit.register(lambda: print("exit handlers ran", flush=True))
        qt = QApplication([])
        thread = WorkerThread()
        job = Job()
        job.moveToThread(thread)
        thread.started.connect(job.run)
        thread.start()
        QTimer.singleShot(200, qt.quit)
        raise SystemExit(gui_app._leave(qt.exec()))
        """,
        env={"HOME": str(tmp_path)},
    )
    assert "exit handlers ran" in printed


def test_with_nothing_left_behind_the_app_ends_as_it_always_has(tmp_path):
    # In a Python of its own: with a thread of another test's still alive,
    # this one would end with it.
    printed = _run_python(
        """
        from sealedlore.gui import app as gui_app

        print("left with", gui_app._leave(3), flush=True)
        """,
        env={"HOME": str(tmp_path)},
    )
    assert "left with 3" in printed


# --- a Stop or a Close gives the window back in seconds -----------------------------------

import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QProgressDialog, QPushButton  # noqa: E402


@pytest.fixture
def app() -> QApplication:
    return QApplication.instance() or QApplication([])


@pytest.fixture
def quick_let_go(monkeypatch):
    from sealedlore.gui import main_window, modal_job, workers

    monkeypatch.setattr(workers, "LET_GO_MS", 300)
    monkeypatch.setattr(modal_job, "LET_GO_MS", 300)
    monkeypatch.setattr(main_window, "LET_GO_MS", 300)


def _window(tmp_path: Path):
    from sealedlore.gui.main_window import MainWindow
    from sealedlore.models.story import Story
    from sealedlore.storage.repository import StoryBundle, save_story_bundle

    story = Story(title="Hellsville")
    save_story_bundle(StoryBundle(story=story), root=tmp_path / "data")
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    window.open_story(story.id)
    return window


def _press_stop(app) -> None:
    progress = next(w for w in app.topLevelWidgets() if isinstance(w, QProgressDialog))
    button = next(b for b in progress.findChildren(QPushButton) if b.text() == "Stop")
    button.click()


def _settle(app, condition, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def test_a_job_that_cant_take_its_stop_is_let_go_of_and_saves_nothing(
    app, tmp_path: Path, quick_let_go
):
    """The dialog said "Stopping…" with no button for as long as the job
    took: for good, if it waited on something no Stop reaches."""
    from sealedlore.gui import workers
    from sealedlore.gui.modal_job import run_with_progress
    from sealedlore.gui.worker import as_job
    from sealedlore.storage.atomic import atomic_write_json

    window = _window(tmp_path)
    stuck = threading.Event()
    late = tmp_path / "late.json"

    @as_job
    def job():
        stuck.wait(30)  # nothing a Stop reaches
        atomic_write_json(late, {"late": True})

    result: dict = {}
    QTimer.singleShot(200, window, lambda: _press_stop(app))
    began = time.monotonic()
    run_with_progress(window, window.session, "Working…", job, result, title="A job")
    assert time.monotonic() - began < 3
    assert result.get("stopped") and result.get("let_go")
    assert not workers.lent(window.session), "the story is the window's again"
    assert workers.still_running(), "kept, never destroyed running"
    stuck.set()
    _settle(app, lambda: not workers.still_running())
    assert not workers.still_running()
    assert not late.exists(), "what it wrote once let go of was dropped"
    window.close()


def test_a_dialogs_job_that_cant_take_its_cancel_is_let_go_of(app, tmp_path: Path, quick_let_go):
    """Cancel closed the dialog only once its thread had ended."""
    from PySide6.QtWidgets import QDialog

    from sealedlore.gui import workers
    from sealedlore.gui.worker import GenerationWorker, as_job
    from sealedlore.gui.workers import WorkerThread, stop_then_let_go

    window = _window(tmp_path)
    stuck = threading.Event()

    class Dialog(QDialog):
        def __init__(self) -> None:
            super().__init__(window)
            self.finished_by_job = False
            self.closed = False

            @as_job
            def job():
                stuck.wait(30)

            self._worker = GenerationWorker(job)
            self._thread = WorkerThread(self, session=window.session)
            self._worker.moveToThread(self._thread)
            self._thread.started.connect(self._worker.run)
            self._worker.finished.connect(self._thread.quit)
            self._thread.finished.connect(self._on_written)
            self._thread.start()

        def _on_written(self) -> None:
            self.finished_by_job = True

        def reject(self) -> None:
            self._worker.stop()
            stop_then_let_go(self, self._thread, self._worker, self._on_written, self._gone)

        def _gone(self) -> None:
            self.closed = True
            super().reject()

    dialog = Dialog()
    dialog.show()
    dialog.reject()
    _settle(app, lambda: dialog.closed, 5)
    assert dialog.closed and not dialog.finished_by_job
    dialog.deleteLater()
    _settle(app, lambda: False, 0.2)  # the dialog deleted: its thread isn't
    assert workers.still_running()
    stuck.set()
    _settle(app, lambda: not workers.still_running())
    assert not workers.still_running()
    window.close()


def test_closing_during_a_job_that_cant_take_its_stop_closes_in_seconds(
    app, tmp_path: Path, quick_let_go
):
    """Close said "closes when the current response ends", and nothing ended
    a job stuck where no Stop reaches."""
    from sealedlore.gui import workers
    from sealedlore.gui.worker import as_job

    window = _window(tmp_path)
    window.show()
    stuck = threading.Event()
    nodes = next((tmp_path / "data").rglob("story.json"))
    saved_before = nodes.read_bytes()

    began_job = threading.Event()

    @as_job
    def job():
        began_job.set()
        stuck.wait(30)
        window.session.save()  # once let go of: dropped

    window._start(job, streaming=False)
    assert began_job.wait(5)
    began = time.monotonic()
    window.close()
    _settle(app, lambda: not window.isVisible(), 5)
    assert not window.isVisible() and time.monotonic() - began < 3
    assert workers.still_running(), "left to the process's end (app._leave)"
    stuck.set()
    _settle(app, lambda: not workers.still_running())
    assert nodes.read_bytes() == saved_before, "the story stands as last saved"


# --- files on a network share, off the window's thread -----------------------------------


def test_cancel_gives_the_window_back_from_a_share_that_doesnt_answer(app, tmp_path: Path):
    from sealedlore.gui import user_files
    from sealedlore.storage.atomic import atomic_write_json

    window = _window(tmp_path)
    window.show()
    stuck = threading.Event()
    late = tmp_path / "late.json"

    def work(cancel):
        stuck.wait(30)  # a read the share never answers, and no Python to end
        atomic_write_json(late, {"late": True})

    def press_cancel() -> None:
        progress = next(w for w in app.topLevelWidgets() if isinstance(w, QProgressDialog))
        next(b for b in progress.findChildren(QPushButton) if b.text() == "Cancel").click()

    QTimer.singleShot(user_files.SHOW_AFTER_MS + 200, window, press_cancel)
    began = time.monotonic()
    with pytest.raises(user_files.Cancelled):
        user_files.off_the_window("Reading…", work, parent=window)
    assert time.monotonic() - began < 2
    stuck.set()
    time.sleep(0.2)
    assert not late.exists(), "let go of: what it wrote after was dropped"
    window.close()


def test_a_plot_files_pictures_on_a_share_are_not_looked_at_on_the_windows_thread(
    app, tmp_path: Path, monkeypatch
):
    """Choosing an item stat'd and read each of its pictures beside the plot
    file, on the window's thread."""
    from sealedlore.gui import plot_pictures
    from sealedlore.models.plot_file import PictureDoc
    from sealedlore.storage import disk

    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: True)

    def never(*args, **kwargs):
        raise AssertionError("looked at on the window's thread")

    monkeypatch.setattr(Path, "is_file", never)
    monkeypatch.setattr(plot_pictures, "thumbnail", never)
    strip = plot_pictures.PlotPictureStrip(lambda: tmp_path)
    strip.set_pictures([PictureDoc(file="images/ada.png")], "char")
    assert strip.list.count() == 1
    assert "network share" in strip.list.item(0).toolTip()


def test_a_drag_over_the_board_never_looks_at_a_file_on_a_share(app, monkeypatch):
    from PySide6.QtCore import QMimeData, QUrl

    from sealedlore.gui import cast_board
    from sealedlore.storage import disk

    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: True)

    def never(*args, **kwargs):
        raise AssertionError("looked at on the window's thread")

    monkeypatch.setattr(Path, "is_file", never)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile("/mnt/nas/ada.png"), QUrl.fromLocalFile("/mnt/nas/a.txt")])
    assert cast_board.picture_files(mime) == [Path("/mnt/nas/ada.png")]


def _never_opened_here(monkeypatch, folder: Path) -> None:
    """Any file under `folder` opened on the window's thread fails the test:
    on a share that has gone, that open waits as long as the share does."""
    import builtins
    import io

    def here(file) -> None:
        inside = isinstance(file, (str, os.PathLike)) and str(file).startswith(str(folder))
        if inside and threading.current_thread() is threading.main_thread():
            raise AssertionError(f"{file} looked at on the window's thread")

    def guard(real):
        def guarded(file=".", *args, **kwargs):
            here(file)
            return real(file, *args, **kwargs)

        return guarded

    monkeypatch.setattr(io, "open", guard(io.open))
    monkeypatch.setattr(builtins, "open", guard(builtins.open))
    for name in ("open", "stat", "lstat", "listdir", "scandir"):
        monkeypatch.setattr(os, name, guard(getattr(os, name)))


def test_file_import_never_opens_a_file_on_a_share_on_the_windows_thread(
    app, tmp_path: Path, monkeypatch
):
    """Windows 11 lab, Nov 29 2026: File → Import… of a story backup on a
    share cut a moment before froze the window for 82 seconds, telling its
    kind from its first bytes on the window's thread before the import that
    reads it off the thread began. A backup, and a card, from a share."""
    import json

    from sealedlore.gui import file_dialogs
    from sealedlore.models.story import Story
    from sealedlore.storage import disk
    from sealedlore.storage.archive import write_archive
    from sealedlore.storage.repository import StoryBundle

    nas = tmp_path / "nas"
    nas.mkdir()
    backup = nas / "harbor.sealedlore-story.json"
    write_archive(backup, StoryBundle(story=Story(title="Glass Harbor")), [], {})
    card = nas / "ada.json"
    card.write_text(
        json.dumps(
            {
                "spec": "chara_card_v2",
                "spec_version": "2.0",
                "data": {"name": "Ada Vell", "description": "A lighthouse keeper."},
            }
        ),
        encoding="utf-8",
    )
    window = _window(tmp_path)
    window.show()
    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: str(path).startswith(str(nas)))
    _never_opened_here(monkeypatch, nas)
    chosen = [str(backup)]
    monkeypatch.setattr(file_dialogs, "open_file_name", lambda *a, **k: (chosen.pop(0), ""))
    window.import_file()
    assert window.session.story.title.startswith("Glass Harbor")
    chosen.append(str(card))
    window.import_file()
    assert any(c.name == "Ada Vell" for c in window._kept())
    assert not list(Path(tempfile.gettempdir()).glob("sealedlore-import-*")), "the copy is gone"
    window.close()


def test_a_scenario_or_markdown_export_to_a_share_is_written_off_the_windows_thread(
    app, tmp_path: Path, monkeypatch
):
    """Windows 11 lab, Nov 29 2026: Export as scenario to a mapped drive
    whose share had been cut a moment before froze the window for 83
    seconds; Export as Markdown wrote on the window's thread the same way."""
    from sealedlore.gui import file_dialogs
    from sealedlore.gui.main_window import MainWindow
    from sealedlore.models.story import Story
    from sealedlore.storage import disk
    from sealedlore.storage.repository import StoryBundle, save_story_bundle
    from sealedlore.storage.scenario import read_scenario
    from tests.conftest import make_exchange

    nas = tmp_path / "nas"
    nas.mkdir()
    nodes = make_exchange(2)
    nodes[-1].content = "The fog came in over Glass Harbor."
    story = Story(title="Hellsville", active_leaf_id=nodes[-1].id)
    save_story_bundle(StoryBundle(story=story, nodes=nodes), root=tmp_path / "data")
    window = MainWindow(root=tmp_path / "data", use_mock=True)
    window.open_story(story.id)
    window.show()
    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: str(path).startswith(str(nas)))
    _never_opened_here(monkeypatch, nas)
    chosen = [str(nas / "harbor.sealedlore-scenario.json"), str(nas / "harbor.md")]
    monkeypatch.setattr(file_dialogs, "save_file_name", lambda *a, **k: (chosen.pop(0), ""))
    window.export_scenario()
    window.export_markdown(chapter_only=False)
    window.close()
    monkeypatch.undo()
    assert read_scenario(nas / "harbor.sealedlore-scenario.json").title == "Hellsville"
    assert "Glass Harbor" in (nas / "harbor.md").read_text(encoding="utf-8")


def test_a_listing_that_never_comes_is_given_up_on(app, monkeypatch):
    """Its fetch held the catalog loading until it came back, if ever: no
    Refresh began another."""
    from sealedlore.gui import workers
    from sealedlore.gui.model_picker import ModelCatalog

    gate = threading.Event()
    asked: list[int] = []

    class Silent:
        def fetch_model_prices(self):
            asked.append(1)
            gate.wait(30)
            return {"late/model": {"id": "late/model"}}

    catalog = ModelCatalog()
    catalog.ensure(lambda: (Silent(), "https://x.example/v1", False))
    assert catalog.loading
    # Below nothing: Windows' clock moves in steps of about 16 ms, and a
    # limit of 0.0 measured in the same step wasn't passed yet.
    monkeypatch.setattr(workers, "FETCH_GIVE_UP_SECONDS", -1.0)
    assert not catalog.loading, "given up on"
    catalog.ensure(lambda: (Silent(), "https://x.example/v1", False), force=True)
    assert len(asked) == 2, "another began"
    gate.set()
    _settle(app, lambda: catalog._fetching is None, 5)
    assert catalog.models is None, "what the ones given up on brought is dropped"


def test_a_server_settings_asks_that_never_answers_gives_its_button_back(
    app, tmp_path: Path, monkeypatch
):
    from PySide6.QtWidgets import QPushButton

    from sealedlore.gui import settings_dialog
    from sealedlore.gui.settings_dialog import SettingsDialog
    from sealedlore.models.config import Config

    monkeypatch.setattr(settings_dialog, "ASK_GIVE_UP_MS", 200)
    dialog = SettingsDialog(Config(), None, root=tmp_path)
    gate = threading.Event()
    button = QPushButton()
    said: list = []
    dialog._ask_server("test", button, lambda: gate.wait(30), lambda r, e: said.append(e))
    assert not button.isEnabled()
    _settle(app, lambda: button.isEnabled(), 3)
    assert button.isEnabled() and said and "no answer" in said[0]
    gate.set()
    dialog.deleteLater()


def _png() -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage

    image = QImage(8, 8, QImage.Format_RGB32)
    image.fill(QColor(40, 90, 160))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def test_every_import_and_export_of_a_file_on_a_share_waits_off_the_windows_thread(
    app, tmp_path: Path, monkeypatch
):
    """Windows 11 lab, Nov 29 2026: an import or an export on the window's
    thread froze it for about 82 seconds on a share cut a moment before. A
    card into the cast and into Your characters, a lorebook, a prompt set, a
    file onto a card, a backup of Your characters out and back, a card out
    as JSON and CHARX, cards into a folder (twice: the second get numbers),
    a story's lorebook, its pictures into a folder, a picture saved: none of
    it looks at the share on the window's thread."""
    import json
    import zipfile

    from sealedlore.engine.prompt_edits import set_text
    from sealedlore.gui import file_dialogs, image_dialog
    from sealedlore.gui.prompt_editor import PromptEditorDialog
    from sealedlore.models.image import ImageRef
    from sealedlore.models.lore import LoreEntry
    from sealedlore.storage import disk
    from sealedlore.storage.collection_backup import open_backup
    from sealedlore.storage.prompt_sets import PROMPT_SET_SUFFIX, read_prompt_set, write_prompt_set

    nas = tmp_path / "nas"
    (nas / "cards").mkdir(parents=True)
    card = nas / "ada.json"
    card.write_text(
        json.dumps(
            {
                "spec": "chara_card_v2",
                "spec_version": "2.0",
                "data": {"name": "Ada Vell", "description": "A lighthouse keeper."},
            }
        ),
        encoding="utf-8",
    )
    lorebook = nas / "harbor lore.json"
    lorebook.write_text(
        json.dumps({"entries": {"0": {"uid": 0, "key": ["fog"], "content": "The fog bell."}}}),
        encoding="utf-8",
    )
    notes = nas / "notes.txt"
    notes.write_text("Glass Harbor tide tables.", encoding="utf-8")
    pack = nas / "faces.zip"
    with zipfile.ZipFile(pack, "w") as archive:
        archive.writestr("joy.png", _png())
    window = _window(tmp_path)
    window.show()
    window.session.story.reference_images.append(
        ImageRef(id="p1", file="images/refs/p1.png", caption="the bell")
    )
    window.session.pictures.write("images/refs/p1.png", _png())
    window.session.add_lore(
        [LoreEntry(title="Fog bell", content="It rings at dusk.", keywords=["bell"])]
    )
    incoming: dict = {}
    set_text(incoming, "storyteller.rules", "Keep the fog in every scene.")
    prompts = nas / f"harbor{PROMPT_SET_SUFFIX}"
    write_prompt_set(prompts, incoming)
    monkeypatch.setattr(disk, "remote", lambda path, mountinfo=None: str(path).startswith(str(nas)))
    _never_opened_here(monkeypatch, nas)
    answers: list[str] = []
    answer = lambda *a, **k: (answers.pop(0), "")  # noqa: E731
    monkeypatch.setattr(file_dialogs, "open_file_name", answer)
    monkeypatch.setattr(file_dialogs, "save_file_name", answer)
    monkeypatch.setattr(file_dialogs, "existing_directory", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr(window, "_ask_replace_kept", lambda names: True)
    into_cast: list[str] = []
    monkeypatch.setattr(window, "_card_into_story", lambda tavern: into_cast.append(tavern.name))

    answers.append(str(card))
    window.import_card_to_cast()
    assert into_cast == ["Ada Vell"]
    window._import_to_collection([str(card)])
    kept = next(c for c in window._kept() if c.name == "Ada Vell")
    window.import_lorebooks([lorebook])
    window._add_card_files(kept, [str(notes)])
    assert any(asset.name == "notes" for asset in kept.tavern.assets)
    index = next(i for i, a in enumerate(kept.tavern.assets) if a.name == "notes")
    answers.append(str(notes))
    window._replace_card_file(kept, index)
    answers.append(str(nas / "notes out.txt"))
    window._collection_file("save", index, kept.id)
    answers.append(str(lorebook))
    window._collection_lorebook("import", kept.id)
    answers.append(str(nas / "ada lore.json"))
    window._collection_lorebook("export", kept.id)
    answers.append(str(pack))
    window._collection_expressions(kept.id)
    assert any(ref.expression == "joy" for ref in kept.reference_images)
    lore_in: list[str] = []
    monkeypatch.setattr(window, "_lore_into_story", lambda imported, source: lore_in.append(source))
    answers.append(str(lorebook))
    window.import_lorebook()
    assert lore_in == ["harbor lore.json"]
    answers += [str(nas / "ada out.json"), str(nas / "ada out.charx")]
    window._export_kept(kept.id, "json")
    window._export_kept(kept.id, "charx")
    answers += [str(nas / "cards"), str(nas / "cards")]
    window._export_chosen([kept], "json")
    window._export_chosen([kept], "json")
    answers.append(str(nas / "Your characters.zip"))
    window._backup_collection()
    answers.append(str(nas / "Your characters.zip"))
    window.restore_collection()
    answers.append(str(nas / "story lore.json"))
    window.export_lorebook()
    answers.append(str(nas / "pictures"))
    (nas / "pictures").mkdir()
    window.save_all_pictures()
    answers.append(str(nas / "bell.png"))
    image_dialog.save_picture_as(window, _png(), "bell.png")
    editor = PromptEditorDialog(window.config, window.session.story, root=tmp_path, parent=window)
    assert editor.import_set(prompts, how="add")
    answers.append(str(nas / f"out{PROMPT_SET_SUFFIX}"))
    editor.export_button.click()
    editor.deleteLater()
    window.close()
    monkeypatch.undo()
    names = sorted(p.name for p in (nas / "cards").iterdir())
    assert names == ["Ada Vell 2.json", "Ada Vell.json"], names
    assert (nas / "ada out.json").exists() and (nas / "ada out.charx").exists()
    with open_backup(nas / "Your characters.zip") as backup:
        assert "Ada Vell" in [c.name for c in backup.characters]
    assert "Fog bell" in (nas / "story lore.json").read_text(encoding="utf-8")
    assert "fog bell" in (nas / "ada lore.json").read_text(encoding="utf-8").lower()
    assert (nas / "notes out.txt").read_text(encoding="utf-8") == "Glass Harbor tide tables."
    assert [p.name for p in (nas / "pictures").iterdir()] == ["added-1.png"]
    assert (nas / "bell.png").read_bytes()[:4] == b"\x89PNG"
    assert "storyteller.rules" in read_prompt_set(nas / f"out{PROMPT_SET_SUFFIX}").edits
