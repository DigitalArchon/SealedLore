"""Phone access, from the review of 3.6.0rc2: nothing typed on the page is lost
when a turn goes or comes back, and any private story is asked about before it
is shared, open on the desktop or not."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from importlib import resources

import pytest

SCRIPT = (resources.files("sealedlore.phone") / "static" / "app.js").read_text(encoding="utf-8")


def _in_node(call: str):
    """`call`'s value, the page's two functions run by node as they are written."""
    functions = [
        re.search(rf"^  function {name}\(.*?^  }}$", SCRIPT, re.S | re.M).group(0)
        for name in ("withReturned", "leftAfter")
    ]
    done = subprocess.run(
        ["node", "-e", "\n".join(functions) + f"\nconsole.log(JSON.stringify({call}))"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_nothing_typed_on_the_page_is_lost():
    # A queued turn that comes back over a box in use used to be dropped, while
    # the page said it was back in the box.
    assert _in_node('withReturned("", "I knock.")') == "I knock."
    assert _in_node('withReturned("  ", "I knock.")') == "I knock."
    assert _in_node('withReturned("I wait.", "I knock.")') == "I knock.\n\nI wait."
    # What was typed while the turn was on its way used to be blanked with it.
    assert _in_node('leftAfter("I knock.", "I knock.")') == ""
    assert _in_node('leftAfter("I knock. \\nThen wait.", "I knock. ")') == "Then wait."
    assert _in_node('leftAfter("Something else", "I knock.")') == "Something else"
    assert "withReturned(text.value, returned.text)" in SCRIPT
    assert "leftAfter(box.value, typed)" in SCRIPT


def test_every_private_story_is_asked_about_before_it_is_shared(tmp_path, monkeypatch):
    """Only the story open on the desktop was asked about: a chat on an
    encrypted model shared from the Stories list went on the phones unasked,
    where the manual says the computer asks first."""
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from sealedlore.gui.main_window import MainWindow
    from sealedlore.models.private import PrivacyRecord, PrivateSpan
    from sealedlore.models.story import Story
    from sealedlore.storage.repository import StoryBundle, save_story_bundle

    app = QApplication.instance() or QApplication([])

    def saved(title: str, **fields) -> str:
        story = Story(title=title, **fields)
        save_story_bundle(StoryBundle(story=story), root=tmp_path)
        return story.id

    def scene(status: str) -> list[PrivateSpan]:
        return [PrivateSpan(model="TEE/x", keep="disk", status=status)]

    plain = saved("The farm")
    sealed = saved("A chat", mode="chat", chat_privacy=PrivacyRecord(kind="sealed", service="x"))
    tee = saved("Another chat", mode="chat", defaults={"main_model": "TEE/glm-5.3-flash"})
    open_chat = saved("A plain chat", mode="chat", defaults={"main_model": "z-ai/glm-5.3"})
    ended = saved("With a private scene", private_spans=scene("closed"))
    gone = saved("With one discarded", private_spans=scene("discarded"))

    asked: list[str] = []

    def question(_parent, title, *_rest):
        asked.append(title)
        return QMessageBox.No

    monkeypatch.setattr(QMessageBox, "question", question)
    window = MainWindow(root=tmp_path, use_mock=True)
    try:
        answers = {
            name: window.phone_confirm_share(story_id, memory=False)
            for name, story_id in {
                "plain": plain,
                "sealed": sealed,
                "tee": tee,
                "open chat": open_chat,
                "ended": ended,
                "gone": gone,
            }.items()
        }
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
    assert answers == {
        "plain": True,
        "sealed": False,
        "tee": False,
        "open chat": True,
        "ended": False,
        "gone": True,
    }
    assert asked == ["Share something private?"] * 3
