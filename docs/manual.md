# SealedLore manual

Everything the [README](../README.md) leaves out: installing in detail, every
part of the window, and what each feature does. The README's
[First five minutes](../README.md#first-five-minutes) is the quickest way in.

![Playing The Silverwood: the story on the left, and beside it the People page with who is here now, by their faces](screenshots/playing.webp)

## Contents

- [Features at a glance](#features-at-a-glance)
- [Installing](#installing)
  - [Linux: the AppImage](#linux-the-appimage)
  - [Linux: from source](#linux-from-source)
  - [Windows (from source)](#windows-from-source)
- [Running the app](#running-the-app)
- [Getting around](#getting-around)
- [Models](#models)
- [When a model misbehaves](#when-a-model-misbehaves)
- [Models SealedLore recommends and adjusts for](#models-sealedlore-recommends-and-adjusts-for)
- [Setting up a story](#setting-up-a-story)
  - [A plot written by the model](#a-plot-written-by-the-model)
  - [The plot editor on a story](#the-plot-editor-on-a-story)
  - [Playing a story with your own characters (a trial)](#playing-a-story-with-your-own-characters-a-trial)
- [Your characters](#your-characters)
- [Lorebooks](#lorebooks)
- [SillyTavern cards and lorebooks](#sillytavern-cards-and-lorebooks)
- [Starting from your own text](#starting-from-your-own-text)
- [Drafting a story, and reviewing its settings](#drafting-a-story-and-reviewing-its-settings)
- [Changing the prompts (advanced)](#changing-the-prompts-advanced)
- [Perspective and supporting characters](#perspective-and-supporting-characters)
- [The People page](#the-people-page)
- [The scene, and who can walk into it](#the-scene-and-who-can-walk-into-it)
- [Branches, takes and export](#branches-takes-and-export)
- [Outcomes and dice](#outcomes-and-dice)
- [Response length and style](#response-length-and-style)
- [Lore retrieval](#lore-retrieval)
  - [Lore that hasn't happened yet](#lore-that-hasnt-happened-yet)
- [Pictures](#pictures)
  - [Pictures of your own](#pictures-of-your-own)
  - [Pictures for the cards](#pictures-for-the-cards)
  - [A story's picture style, and how much a portrait shows](#a-storys-picture-style-and-how-much-a-portrait-shows)
  - [Pictures in another style, or showing more of someone](#pictures-in-another-style-or-showing-more-of-someone)
  - [Pictures of places](#pictures-of-places)
  - [A picture kept as a card's own](#a-picture-kept-as-a-cards-own)
- [Videos](#videos)
- [Private scenes](#private-scenes)
- [Simple chat](#simple-chat)
- [Playing from your phone](#playing-from-your-phone)
- [The context budget and archiving](#the-context-budget-and-archiving)
- [The terminal client](#the-terminal-client)
- [Where your data goes](#where-your-data-goes)
  - [No telemetry](#no-telemetry)
  - [On Windows](#on-windows)

## Features at a glance

- **Playing**: you write from inside the story as a character you can switch
  at any time; the model never writes your character, and nobody walks into a
  scene by shortcut. Speaking as a character, as narration or as direction;
  OOC notes; questions to the model out of character.
- **Your characters**: every character you keep, outside any story, with
  every field of a SillyTavern V3 card and their pictures; put into any story,
  with what the story changes of them saved to their card, as a new version,
  or in that story only, and a story's own characters kept there; a simple
  chat started from one, or a story drafted around them.
- **Faces and places**: a portrait for every character and a picture for
  every lore entry, drawn from their cards; the People page shows who is here
  by their faces; pictures labelled by look and expression, the one that fits
  shown as the story goes, and the cast board showing them all with the gaps
  to fill; a picture of each place the story goes to stands behind the story
  while it is there.
- **Sample stories**: Doomsville and four other worlds, each with a plot, a
  background and a picture of everyone and of every place, all on the start
  page.
- **The world and the cast**: world bible, cast sheets with skills (condensed
  when the cast outgrows its room), supporting characters the story introduces
  (suggested, never added by themselves), a lorebook sent whole when small and
  selected per turn when large.
- **The scene keeps itself**: after each passage a small model reads who came
  and went, where the scene moved and whether it is private; the Scene page
  follows, with Undo. Recent scenes and who was in them stay with the story.
- **Simple chat**: a plain conversation with your own system prompt (or a
  saved one, or one of your characters' cards), with branches, pictures and
  summaries, kept on disk or in memory only; a part
  of it can be held in private on another model, and on a TEE model all of
  it is attested (end-to-end encrypted on a `private/` model).
- **Plots**: a Markdown plot file with facts, places and events; a director
  brings events about at the right moment and a clock keeps story time. A
  form-based editor writes the file for you, or opens a story you already
  have, everything filled in, and saves it with your changes as a new story.
  A plot can also be written by the model, from the story alone or from what
  you describe, and kept a surprise until you meet it.
- **Outcomes and dice**: fiat, plausible, contested, or d100 rolls against the
  character's skills, per story and per turn.
- **Length and style**: presets with measured word counts, a per-turn
  override that sticks, and a hand-editable style block.
- **Long stories**: archival into chapter summaries written in the background,
  old chapters merged into parts, an optional fact ledger, and the prompt
  laid out for Anthropic prompt caching through OpenRouter or NanoGPT.
- **Takes and branches**: regenerate any passage (the take swaps in place),
  continue the latest one from where it stops, rewrite any earlier message as
  a named branch, take a turn back into the composer; every take is kept.
- **Pictures**: a prompt written from the story on the story's cached prefix,
  approved before anything is sent, with the cast's reference pictures. A
  picture style for each story, ready-made, in your own words or taken from a
  picture, and pictures redrawn in another style. Every picture and video in
  one place, the Media page. An image model is chosen once: its editing
  version is sent whenever a picture goes with the prompt.
- **Videos**: a few seconds of the story, from a prompt written for video,
  optionally starting or ending on a picture; its price shown and accepted
  before it is sent, on a key of its own; played in place.
- **Private scenes**: a span of the story played on a local or TEE model
  alone, end-to-end encrypted on NanoGPT's `private/` models, kept on disk
  or in memory only, handed back as a summary you approve.
- **Drafting and review**: a whole story from a premise, as briefly or in as
  much detail as you choose, around characters of your own if you like; a
  settings review that proposes typed changes you tick.
- **SillyTavern cards and lorebooks**: character cards kept in Your
  characters (a PNG, JSON or CHARX file, or a link to one on Chub or
  RisuRealm), a story from a card's own scenario, a card into a story, and
  characters and lore exported for SillyTavern.
- **From your phone**: play the stories you share from a phone's Tor
  Browser, anywhere, through SealedLore's own tor; paired by scanning a code,
  with nothing to set up on your router. Text stories and chats, on Linux.
- **Costs**: per passage, per session and per story, from the endpoint's own
  figures or the model's listed prices.
- **Endpoints**: any OpenAI-compatible endpoint, Anthropic's own API, and
  several at once, each with its own key.
- **Packaging**: a single-file AppImage; a terminal client for the engine.

## Installing

### Linux: the AppImage

Download `SealedLore-<version>-x86_64.AppImage` from the
[releases page](https://github.com/DigitalArchon/SealedLore/releases), then:

```bash
chmod +x SealedLore-*-x86_64.AppImage
./SealedLore-*-x86_64.AppImage              # the app (takes --mock, --data-dir, --story)
./SealedLore-*-x86_64.AppImage cli list     # the terminal client
```

The AppImage carries its own Python, Qt and the X11 helper libraries that
systems often lack (so no `libxcb-cursor0` install needed). It runs on x86_64
with glibc 2.34 or newer (Ubuntu 22.04, Mint 21, Debian 12, Fedora 35, RHEL 9
and later), the floor set by PySide6 6.10+. Stories and settings live where
they always do (`$XDG_DATA_HOME/sealedlore`, usually
`~/.local/share/sealedlore`), so the
AppImage and an installed copy share them. The sample plot files and their
guides are inside it (Help → Plot format guide and samples opens them),
and so is the tor that phone access runs (see
[Playing from your phone](#playing-from-your-phone)).

If the machine has no FUSE (common in containers, occasionally on minimal
installs), run it with `--appimage-extract-and-run`.

#### Updating the AppImage

Each release carries update information pointing at the latest release on
GitHub, and a `.zsync` file beside the AppImage. An AppImage updater reads
them and downloads only the parts of the new version that changed. Betas and
release candidates are published as pre-releases, which GitHub never counts
as the latest: an updater offers only stable releases, and a beta is
downloaded from the releases page.

- **AppImageUpdate**: `appimageupdatetool SealedLore-<version>-x86_64.AppImage`
  (or open the AppImage in its window).
- **Gear Lever** and **AppImageLauncher**: they offer the update for an AppImage
  they manage.

Or download the new AppImage from the releases page as you did the first. Your
stories stay in the data folder either way. SealedLore itself never checks for
updates or contacts GitHub.

To check a download is what it claims to be, or to build one yourself, see
[Building and checking the AppImage](building.md).

### Linux: from source

You need Python 3.11 to 3.14, git, Python's venv support and, on an X11
desktop, the X11 libraries Qt draws its windows with. Install them first
([System packages](#system-packages) says what each is for):

- **Debian, Ubuntu, Mint:**

  ```bash
  sudo apt install git python3-venv libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 libxcb-keysyms1 libxcb-xkb1
  ```

- **Fedora:** `sudo dnf install git xcb-util-cursor`; on Fedora 45 or later,
  `sudo dnf install git xcb-util-cursor python3.14`
- **Arch, CachyOS, Manjaro:** `sudo pacman -S git python xcb-util-cursor`

A system whose own Python is 3.15 or later (`python3 --version` says; Fedora
45 is one) needs an older one beside it: Qt and ONNX Runtime, at the versions
SealedLore uses, have no build for 3.15 yet. Fedora has `python3.14` as a
package; write `python3.14 -m venv .venv` for the second line below, and the
rest is the same.

Then:

```bash
git clone --branch v3.6.0rc2 https://github.com/DigitalArchon/SealedLore && cd SealedLore
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python tools/install_tinfoil_v3.py
sealedlore-gui
```

That is this release, as the AppImage is (master is where the next one is
made). The fourth line installs Tinfoil's attestation verifier into the data
folder (only Tinfoil's own API needs it; see "Tinfoil's own API"). To update
to a newer release, run `git fetch --tags`, then `git checkout` its tag (the
releases page lists them: `git checkout v3.7.0`, say), and `pip install -e .`
and `python tools/install_tinfoil_v3.py` again in that folder. Your stories are kept in the data
folder, not here, so updating never touches them.

#### System packages

A new Linux Mint or Ubuntu comes without git and without Python's venv
support: `git clone` says *"command not found"*, and `python3 -m venv` says
*"ensurepip is not available"* (delete the half-made `.venv` folder, or run
the same command again, once `python3-venv` is installed).

On an X11 desktop, Qt 6.5+ needs `libxcb-cursor0` and a few other X11
libraries before it will load its `xcb` platform plugin, and PySide6 doesn't
bundle them. Mint has all of them but `libxcb-cursor0`; Ubuntu without them
lacks seven, and `libxcb-cursor0` alone brings only three. Fedora Workstation
and the Arch-based systems come with all of them. A Wayland session (GNOME
and KDE Plasma by default, Hyprland) doesn't load the plugin and needs none.

If one is still missing when you start the app on X11, `sealedlore-gui` stops
before Qt does and says which, with the command that installs them on your
system:

```text
SealedLore can't start: Qt needs these X11 libraries, and they aren't installed:
  libxcb-cursor.so.0
Install them with:
  sudo apt install libxcb-cursor0
The AppImage carries these libraries, if you'd rather not install them.
```

To check which platform plugin is in play, run with `QT_QPA_PLATFORM=xcb` or
`QT_QPA_PLATFORM=wayland`.

Playing videos uses Qt Multimedia, which needs the PulseAudio client library
(`libpulse0` on Debian/Ubuntu/Mint), present on nearly every desktop. Without
it everything else works, and videos show without a preview and can't be
played in place (their ⋯ menu still opens them in your own player).

Playing from your phone runs tor, which the AppImage brings and a source
install doesn't: install the program (`sudo apt-get install -y tor` on
Debian/Ubuntu/Mint). SealedLore starts its own copy only while phone access
is on, with its own settings, and never uses the tor service your system may
run; you can leave that service disabled.

#### Desktop entry (optional)

The app sets its Wayland app ID to `sealedlore` (under X11 its `WM_CLASS`
class is `SealedLore`, which the entry's `StartupWMClass` names), but without
a matching desktop entry the desktop environment has no name or icon to
attach to it, and Qt logs `Could not register app ID` at startup.

`Exec` has to be an absolute path unless `sealedlore-gui` is on the session
`PATH` — which it won't be when running from a venv. GIO silently refuses to
load an entry whose `Exec` program it can't find, so install it with the path
substituted (run this with the venv active):

```bash
sed "s|^Exec=.*|Exec=$(command -v sealedlore-gui)|" sealedlore.desktop \
  > ~/.local/share/applications/sealedlore.desktop
mkdir -p ~/.local/share/icons/hicolor/scalable/apps
cp packaging/sealedlore.svg ~/.local/share/icons/hicolor/scalable/apps/sealedlore.svg
update-desktop-database ~/.local/share/applications 2>/dev/null || true
```

### Windows (from source)

SealedLore runs on Windows 10 and 11 (and Windows Server 2022). There is no
installer yet, so you set it up by pasting a few lines into PowerShell, a
window where you type commands. You don't need to know anything about it:
every step below says exactly what to paste. It takes about ten minutes and
needs about 1 GB of disk space.

Linux is the version SealedLore is built and tested on day to day. What is
different about privacy on Windows is under
[Where your data goes → On Windows](#on-windows).

#### Opening PowerShell

1. Click the **Start** button, type `powershell`, and click **Windows
   PowerShell**. A window with a blinking cursor opens.
2. To run a line from these instructions: copy it, click in the PowerShell
   window, paste it with **Ctrl+V** (or a right-click), and press **Enter**.
   Wait for the blinking cursor to come back before pasting the next line.

#### Step 1: Install Python and Git

SealedLore needs **Python**, the language it is written in. **Git** is
optional, but it makes updating easier later. There are two ways to get them.

**The quick way (winget).** Windows 11 comes with a tool called `winget`
that installs programs for you, and most up-to-date Windows 10 computers
have it too. Paste these two lines into PowerShell, one at a time:

```powershell
winget install -e --id Python.Python.3.12 --source winget --accept-source-agreements --accept-package-agreements
winget install -e --id Git.Git --source winget --accept-source-agreements --accept-package-agreements
```

If Windows asks whether to allow the app to make changes, click **Yes**.
When both have finished, **close PowerShell and open it again** (see above),
so it finds what was just installed. Then go to Step 2, "With Git".

If PowerShell says `winget` is not recognised, or either line fails, use the
manual way instead.

**The manual way.** This needs no winget, no Git and no administrator
rights.

1. Go to <https://www.python.org/downloads/release/python-31210/>, scroll
   down to **Files**, and click **Windows installer (64-bit)**.
2. Open the file you downloaded. On the first screen of the installer:
   - **untick** "Use admin privileges when installing py.exe" (so it
     doesn't ask for an administrator's password);
   - leave "Add python.exe to PATH" as it is;
   - click **Install Now**, and **Close** when it says it was successful.
3. Go to <https://github.com/DigitalArchon/SealedLore/releases/tag/v3.6.0rc2>
   (this release; the releases page lists newer ones) and, under **Assets**,
   click **Source code (zip)**.
4. Open your **Downloads** folder, right-click the ZIP file, choose
   **Extract All**, and click **Extract**.
5. Close PowerShell and open it again (see above). Then go to Step 2,
   "Without Git".

**Not the Microsoft Store's Python.** Both ways above install Python from
python.org. The Python in the Microsoft Store keeps a folder it makes in
AppData inside its own package, so your stories would not be where this
manual says, and uninstalling that Python would delete them. SealedLore
warns at every start when that has happened, and says where they are.

#### Step 2: Install SealedLore

**With Git** (the quick way above). Paste these two lines:

```powershell
git clone --branch v3.6.0rc2 https://github.com/DigitalArchon/SealedLore
cd SealedLore
```

**Without Git** (the manual way above). The folder you extracted has
another folder inside it with the same name; open folders until you see one
with files called `README` and `pyproject` in it. Then in PowerShell, type
`cd` and a space (don't press Enter yet), **drag that folder from File
Explorer onto the PowerShell window**, and press **Enter**.

**Then, either way**, paste these three lines. The second one downloads what
SealedLore needs and takes a few minutes; a lot of text scrolls past, and
it is finished when the blinking cursor comes back. A note that "a new
release of pip is available" is harmless. The third installs Tinfoil's
attestation verifier, which only Tinfoil's own API needs.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\python tools\install_tinfoil_v3.py
```

#### Step 3: Start it, and make a desktop shortcut

Paste this to start SealedLore:

```powershell
.venv\Scripts\pythonw -m sealedlore.gui.app
```

The SealedLore window opens. **The first time can take a minute or two**
with nothing on screen, while Windows' virus scanner checks the files just
installed; leave it, and it comes. After that it opens in a few seconds.
To connect it to a model, see step 1 of
[First five minutes](../README.md#first-five-minutes).

To put a **SealedLore** shortcut on your desktop, paste this line (it is
long: copy all of it) while PowerShell is still in the SealedLore folder:

```powershell
$s = (New-Object -ComObject WScript.Shell).CreateShortcut("$([Environment]::GetFolderPath('Desktop'))\SealedLore.lnk"); $s.TargetPath = "$PWD\.venv\Scripts\pythonw.exe"; $s.Arguments = "-m sealedlore.gui.app"; $s.WorkingDirectory = "$PWD"; $s.Save()
```

From then on, double-click the shortcut to start SealedLore. You don't need
PowerShell again until you update.

#### Updating

Your stories are not kept in the SealedLore folder (they are in
`%LOCALAPPDATA%\SealedLore`), so updating never touches them.

- **With Git:** open PowerShell and paste these lines, with the new
  release's tag (the releases page lists them) in place of `v3.7.0`:

  ```powershell
  cd SealedLore
  git fetch --tags
  git checkout v3.7.0
  .venv\Scripts\python -m pip install -e .
  .venv\Scripts\python tools\install_tinfoil_v3.py
  ```

- **Without Git:** download and extract the new ZIP as in the manual way,
  then do Step 2 ("Without Git") and Step 3 again in the new folder,
  including the shortcut line, which replaces the old shortcut. You can
  then delete the old folder.

#### If something goes wrong

- **"py is not recognized"**: close PowerShell and open it again. If it
  still says so, Python isn't installed: follow the manual way in Step 1.
- **"winget is not recognized"**: your Windows doesn't have winget. Use
  the manual way in Step 1.
- **"The built-in embeddings model can't start"**: the built-in embedding
  model (Settings → Lore → Made by) couldn't find Microsoft's Visual C++
  runtime. Paste
  `winget install -e --id Microsoft.VCRedist.2015+.x64 --source winget`
  into PowerShell (or download "Visual C++ Redistributable for Visual Studio
  2015-2022, x64" from Microsoft), then start SealedLore again.
- **Typing `python` opens the Microsoft Store**: that is Windows offering
  its own Python. Close the Store and use the lines above exactly as
  written: they start with `py` or `.venv\Scripts\python`, which never go
  to the Store. Don't install Python from the Store: that version keeps
  SealedLore's files in a hidden folder of its own, not where Help → About
  SealedLore says they are.
- **The shortcut does nothing**: in PowerShell, go to the SealedLore folder
  (as in Step 2) and paste `.venv\Scripts\python -m sealedlore.gui.app`.
  This is the same as the shortcut, but any error is shown in PowerShell.
  Include it if you report the problem.

#### Removing SealedLore

Delete the SealedLore folder and the desktop shortcut. To delete your
stories and settings too, paste `%LOCALAPPDATA%` into File Explorer's
address bar, press Enter, and delete the **SealedLore** folder there.

For developers: there is no need to activate the venv (PowerShell refuses
`Activate.ps1` by default, and calling `.venv\Scripts\python` avoids it);
`pip install -e ".[dev]"` adds the test tools, and
`.venv\Scripts\sealedlore-gui` starts the app with a console beside it.

## Running the app

```bash
sealedlore-gui            # or: sealedlore-gui --mock  (no endpoint needed)
```

Set the base URL and API key under File → Settings → Endpoints, and the model
under File → Settings → Models. `--data-dir` points at an alternative data
directory, `--story <id>` opens one on start, and `--version` prints the
version (Help → About SealedLore shows it too, with the data folder). Until an
endpoint is set, anything that would call a model says so and does nothing.

**The first run.** Until an endpoint, its key and a story model are set, the
window shows a welcome in place of the start page, offering two services.
**NanoGPT** has hundreds of models in one account, Claude and the other
proprietary ones among them, and the end-to-end encrypted private models for
private scenes and chats; you pay for what you use. **Set up NanoGPT…** opens
Settings on its address, with Claude Sonnet 4.6 as the story model, for your
NanoGPT key. **Kitani** has a free tier for new users (an account with a
verified email, no card) with some open models, 200
requests a day, or 400 when you sign up through SealedLore's referral link,
`https://kitani.ai/signup?ref=sealedlore`. **Set up Kitani…** opens Settings
with Kitani's address (`https://api.kitani.ai/v1`) in NanoGPT's place and its
free models on the Models page (see "Recommended models"), for your Kitani key.
Kitani isn't private: its models run on computers that independent operators
run (Bittensor miners), who can read what they are sent. On the free tier,
including once a paid balance runs out, Kitani also sends each request to
OpenAI for a content check before a miner gets it, even when you ask for zero
data retention; its privacy policy describes this for free requests only, so
paying is more private. The free tier takes at most 32,768 tokens a
request, so give each story played on it a context budget of 28,000 or less
(Settings → Context, with the story open), or its requests are refused once
the story grows; Kitani says only "Free tier limit reached" then, the same as
when the day's requests are used up, and SealedLore says which it may be and
offers to lower the story's budget to 28,000 (leave it if your account is a
paid one). A
turn takes about four requests (the passage, then the scene read, and in a
story with a plot the clock read and often the plot's director), so 400 a day
is about a hundred turns; the free tier also takes at most 20 requests a
minute. If you use neither, set up any other service by hand in Settings →
Endpoints (Add Tinfoil, Add Chutes, or any OpenAI-compatible address, or
Anthropic's own API), and choose its models on the Models page.

One SealedLore at a time uses a data folder, since each would save over the
other's work: a second window on the same folder says SealedLore is already
running and closes, and so does a `sealedlore` command that writes (all but
`list` and the exports) while the window is open. A folder named with
`--data-dir` is a folder of its own. The lock is the file `sealedlore.lock`
in the data folder; the system lets go of it when SealedLore closes, however
it closes.

**Nothing waits for long.** Stop and Cancel give the window back within a
few seconds, whatever the request is waiting for (an answer, or a server that
can't be reached at all), and closing the window ends SealedLore, whatever is
still at work. Closing during a response stops it and closes as soon as it has
stopped; a job that can't take its Stop within three seconds (one waiting on
a disk or a network share that has gone, say) is let go of: the window
closes, nothing that job would still save is saved, and the story stays as
it was last saved. A progress dialog's Stop does the same: after three
seconds of "Stopping…" it goes, and the job is let go of. Only a job that is
saving to the open story (a turn, a chapter, a review) keeps the story until
it ends: held up by a disk that has gone, the status bar says it is still
stopping, and closing SealedLore lets go of it. Files you choose
on a network share (an import, an export, a plot file and its pictures) are
read and written without the window waiting on the share, with a Cancel
while it takes long, and a share that hasn't answered in ten seconds counts
as gone. A card, a story backup, a scenario, a backup of your characters or a
file for a card is read, and its pictures and videos cleaned of their hidden
data, the same way from any disk: Cancel there brings nothing in (of several
cards or files, those read by then are kept). So is a character's card put
together to be exported or deleted. A call made in the background (a chapter,
a merge, condensed cards) is stopped once it has been out ten minutes.

**Settings** (File → Settings…, Ctrl+,) lists its pages down the left in
groups: **Connection** (Endpoints, Models), **Writing** (Generation, Context,
Lore), **Pictures** (Images, Video) and **Privacy** (Private, Phone). Each page says
at its top what it is for. **Save** keeps what you changed and puts it to use
at once, and Settings stays open (add an endpoint, Save, then choose its
models); **Save and Close** does the same and closes it (Enter does this);
**Close** closes it, asking first if anything you changed since the last Save
would be lost. Options most people never change are put away
under a heading that opens them, such as **Sampling (advanced)** under
Generation, **Prompt caching (advanced)** under Endpoints, **Chapters and
recall (advanced)** under Context, and, under Images, the picture endpoint
for pictures drawn somewhere other than the chat endpoint. Prompt caching's
**Cache lifetime** is how long a Claude model keeps the story's cached prompt
between turns: an hour (the default) costs a little more a turn and outlasts
the pauses of real play; after five minutes, a longer pause rewrites the whole
prompt at full price.

![Settings, open on Models: the pages down the left in their groups, and every model by the job it does, with Route… and Choose beside each](screenshots/settings.png)

**Several endpoints.** Settings → Endpoints lists every endpoint you have
set up, each with its own address, protocol (**Speaks**) and API key; **Add**
makes another, **Remove** takes one out (its key with it, when you Save), and
**Make default** chooses the one a model named without an endpoint is sent to.
The fields below the list are the selected endpoint's. To use Anthropic's own
API beside NanoGPT: Add, name it `Anthropic`, give it
`https://api.anthropic.com` and your Anthropic key, Save. **Choose** on the Models
page then lists both endpoints' models together, with a **Provider** column
saying which endpoint each is from, and the search finds an endpoint's name
too; NanoGPT and Anthropic both serve Claude Opus 5.5, and with a key for
each you choose which row. A model chosen from an endpoint that isn't the
default is written as `Anthropic::claude-opus-5-5`: the endpoint's name, two
colons, the model's id as that endpoint knows it, and the field shows the
endpoint's name beside it, as the model button in the status bar does. A
model named without an endpoint (`anthropic/claude-sonnet-4.6`, as every
field read before this) goes to the default endpoint, so nothing you had set
changes meaning. Each role's model can be on a different endpoint: the
storyteller on Anthropic, the scene read on NanoGPT. Route… applies only to
a model on a NanoGPT endpoint; prices and reasoning facts are kept per
reference, so the same id on two endpoints is two entries. Making another
endpoint the default renames the models on the Models page to keep what
they mean; a story's own model named without an endpoint then means the new
default. Renaming an endpoint renames the models on the Models page that name
it; a story's own model is the story's to change (Story → Setup… → Models),
and Settings says when one still names the old name. A model naming an
endpoint you have removed is left as it is and says so when it is sent;
removing the default names the models that went to it after it
(`NanoGPT::z-ai/glm-5.3`), so none goes quietly to the next default, which
may not serve it. The terminal client adds an endpoint with
`sealedlore configure --endpoint-name Anthropic --base-url
https://api.anthropic.com --api-key …`; run again without `--base-url` (a new
key, a model, `--make-default`), an endpoint keeps the address it has.

**The defaults assume NanoGPT.** The base URL, the lore picker's model
(`deepseek/deepseek-v4.1-flash`), the Jev decision model, the image model
(Seedream), and the `TEE/` and `private/` private models, are NanoGPT's. On
OpenRouter or another endpoint the chat model works as it is; set the lore,
scene, plot and image models to ones your endpoint lists (Choose shows them),
or the calls that use them fail and fall back where they can.

**Anthropic's own API.** With an Anthropic key, set an endpoint's base URL
under Settings → Endpoints to `https://api.anthropic.com` (the default one,
or one added beside NanoGPT, above): **Speaks** reads the
protocol from the address, or choose **Anthropic** there outright for a
proxy that speaks Anthropic's Messages API elsewhere. The key is sent as
Anthropic's `x-api-key` header, and the note under the key field says so.
Models are Anthropic's own ids (`claude-sonnet-4-6`, `claude-opus-5-5`;
Choose lists them), so set the story model to one of them: NanoGPT's
default, `anthropic/claude-sonnet-4.6`, isn't a name Anthropic knows.
Prompt caching works as on NanoGPT, and every model field falls back to the
story model as usual. What differs: every call is
**unpriced**, since Anthropic lists no prices, so the story's cost shows
calls rather than dollars; pictures, videos and embeddings are not
Anthropic's to make, so Settings → Images, Video and Lore need endpoints
of their own (with none, lore is matched by keywords alone); and thinking
follows the reasoning levels under Settings → Generation (As low as
possible sends nothing to a model that thinks only when asked, and the
lowest effort to one whose thinking can't be turned off, such as Opus 5.5).
NanoGPT's routes and private models don't apply.

**OpenRouter.** Set an endpoint's base URL to `https://openrouter.ai/api/v1`
with an OpenRouter key; its models are OpenRouter's ids
(`anthropic/claude-sonnet-4.6`, `z-ai/glm-5.3`). Checked live in November
2026: the model list with its prices, streamed replies with the cost
OpenRouter reports, reasoning as above (OpenRouter's list says which models
reason by default, so those are asked for their lowest level from the
start), and Claude's prompt cache with the hour's lifetime, written once and
then read. OpenRouter may send one model to several providers, each with a
cache of its own, so now and then a turn writes the cache again. An
OpenRouter account with zero data retention on (its privacy settings) is
served only by providers that keep nothing: Claude was then served by Google
Vertex, and most picture models and every video model under $0.50 answered
that no provider was available. Pictures work through OpenRouter (Settings →
Images, a picture from words or one changed from a reference); some of its
picture models are priced by the image token or the megapixel, and for
those the picture dialog says the price is unknown until the picture is
made.

**Tinfoil's own API (preliminary).** Tinfoil serves end-to-end encrypted
models of its own: the same router as NanoGPT's `private/` models, reached
with no relay in between. In Settings → Endpoints, **Add Tinfoil** fills in
its address (`https://inference.tinfoil.sh/v1`) and **Speaks** (**Tinfoil,
end-to-end encrypted**, also read from the address); type your Tinfoil key
and Save. Its models are then chosen as `Tinfoil::glm-5-3`, and every one is
end-to-end encrypted (see "Private scenes"). For private scenes alone,
choose **Tinfoil** as the service under Settings → Private instead. First
run with an account in November 2026: every chat model Tinfoil lists, with
every reasoning effort each takes, a story, a private scene, its prompt
cache, and the app's estimate of each reply's cost, which came out equal to
Tinfoil's own figure.

**Chutes (preliminary).** Chutes is an endpoint like NanoGPT: it offers every
model it lists, each at its own level of privacy (see "Private scenes"). In
Settings → Endpoints, **Add Chutes** fills in its OpenAI-compatible address
(`https://llm.chutes.ai/v1`); type your Chutes key and Save. Setting
**Speaks** to **Anthropic** moves it to `https://claude.chutes.ai`, Chutes'
own open-source proxy of Anthropic's Messages API, which hands each request on
to the OpenAI-compatible one (the key goes there as a Bearer token, which is
how the proxy takes it; an error of the proxy's own is said as its, never kept
as the model's words). **Choose** lists every model
Chutes lists, read from its public list without your key, with its price and
how private it is:
- its models whose ids end in `-TEE` (the ones Chutes lists as confidential
  compute) are **always sent end-to-end encrypted** to one attested Chutes
  instance, whatever **Speaks** says, and have **partial** privacy: the
  program inside the instance that holds the key is Chutes' signed one, not
  measured (see "Private scenes");
- its other models are **not private**: Chutes reads their text, as any
  provider of an ordinary model does. (Chutes itself sends a few old ids,
  such as `deepseek-ai/DeepSeek-V3.2`, to their `-TEE` twin, in the clear;
  those aren't on its list.)

Your key goes to the endpoint's own address, and for the `-TEE` models to
`https://api.chutes.ai`, where Chutes' end-to-end encryption is, and nowhere
else. That is the one place a key goes to a second address: all three are
Chutes' own, and it takes one key on each. A key saved for any other address
is never sent to Chutes, and editing the address asks about the key as for
any endpoint. For private scenes alone, choose **Chutes** as the service under
Settings → Private. First run with an account in November 2026: an ordinary
model on both addresses, and the `-TEE` models end to end (below), each
reply's cost as Chutes' list prices it.

**Kitani.** An OpenAI-compatible API with a free tier (see "The first run"
above). In Settings → Endpoints, **Add Kitani** fills in its address
(`https://api.kitani.ai/v1`); type your Kitani key, and **Make default** to play
on it, with one of its free models chosen as the story model (Choose lists
them) and **Use recommended models** on the Models page for the rest. Its
models are **not private**: they run on machines that independent operators run
on Kitani's network, who can read what they serve, and free requests go to
OpenAI for a content check first (see "The first run" above). Its free tier
serves four Qwen models; the rest are paid from a balance with Kitani. The app
doesn't read Kitani's prices, so its calls are unpriced in the story's cost.

An end-to-end encrypted endpoint (anything on `tinfoil.sh`) is reached only by
its own client, and so is one of Chutes' `-TEE` models on any of Chutes'
addresses: an ordinary client would send your text there in the clear, so it
refuses, with a note saying so. Pictures, videos and embeddings never take the
address or key of Tinfoil's endpoint, and never send to one of Chutes' `-TEE`
models: only chat is sent end-to-end encrypted.

**Choosing a model.** Every model field has a **Choose** button. It lists the
models your endpoint offers (where a job has models measured for it,
**Choose** is a menu: **Browse all models…** first, then those), fetched from
the endpoint itself, and the list is
searchable ("sonnet 4.6", "llama 70b") and sortable by context size or price.
The model name in the status bar does the same for the open story, in one
click. You can still type an id by hand. The image model (Settings → Images,
and the picture dialog) has the same list for image models: search by name,
description or size ("seedream", "4k", "edit"), sortable by price, with how
many reference pictures each takes. The Privacy column says which models are
end-to-end encrypted and which are TEE only. Selecting a TEE model that also
comes end-to-end encrypted offers the encrypted version in one click, and
searching "tee" or "private" lists both. A TEE chat's model button lists only
the models it may move to.

**The start page.** With no story open, the window shows every way to begin,
each with a line on what it does: the stories you played last, to pick up
where you left off; **Draft a story from an idea**, **Start from your own
text**, **Write a story from scratch**, **Have a simple chat**, **Import a
file** and **Your characters**;
and the sample stories, each with its picture. **File → New…** (Ctrl+N), and
**New…** under the Stories list, show the same choices. A story saves itself
as you go (Ctrl+S saves at once).

![The start page with no stories yet: the sample stories first, each with its picture and a line on what it is, then the ways to start your own and Your characters](screenshots/start-page.webp)

**The Stories list.** Each row says what kind of story it is (**Story**,
**Story with a plot** or **Simple chat**), how many messages it has, when it
was started and when it was last played, and **own models** when it is on
models other than those in Settings (the tooltip says which). **Sort by** puts
them in order of when they were last played, or by title. A Visual Story from
a version before 2.5 is listed greyed, as one not played here (Visual Stories
moved to a game of their own); it can still be deleted.

**A story saved by a newer SealedLore.** Every story says which version of
SealedLore's layout it is saved in. One saved by a newer version than yours is
listed greyed as **Saved by a newer SealedLore**, and opening it asks first:
opened here, whatever this version doesn't know of would be lost from the story
the first time it saves. Open it in the newer version, or say **Open** knowing
that. A story backup or a backup of Your characters made by a newer version is
refused for the same reason: update SealedLore to put it back. Settings saved by
a newer version are used as far as this one understands them and aren't saved
over: a change you make lasts until you quit, unless you save Settings and say
to save over them.

**When something can't be saved.** If the disk is full, or SealedLore isn't
allowed to write in its folder, a note at the top of the window says what isn't
saved and why, and stays for as long as that is so. You can go on writing: what
you do is kept while SealedLore stays open. It tries again every 20 seconds
(**Try again now** does it at once), and once there is room everything is saved
and the note goes. Quitting, or leaving the story, asks first when something
still isn't saved: **Cancel** goes back to it, **Retry** tries once more, and
**Discard** leaves without it.

**When one of a story's files is damaged.** If a file in a story's folder
can't be read, the message names the file and nothing in the folder is
changed. Two kinds of file are not allowed to keep a story shut. The story's
messages (`nodes.json`) open from their backup, `nodes.json.bak`, whenever
`nodes.json` is missing, damaged, can't be opened, or is empty though the
story has been played; a damaged one is kept beside it as
`nodes.json.broken`. One that couldn't be opened is never saved over: it is
left where it is while the story is only read, and when the story is next
saved it is kept as `nodes.json.unopened`, untouched (it was never read, and
may hold messages newer than the backup's: look at it before you delete it;
if it can't be moved either, the save waits and says so). If both the file and its backup are
unreadable the story is refused, and nothing is changed. The lore's vectors (`embeddings.json`) are a cache: when
that file can't be read the story opens without them, and they are made again
as the lore is used. And if the list of a story's pictures or videos
(`images.json`, `videos.json`) can't be read when a new one has to be
recorded, the damaged list is kept as `images.json.broken` and a new one is
begun with whatever could be read, so that what was paid for is always on
record; the picture files themselves stay in the story's `images` folder.

**When your settings can't be opened.** If the settings file is there but can't
be read as SealedLore starts (it belongs to another account, or another program
holds it), a note says so, and SealedLore runs on its default settings, with no
endpoint set up. Your settings file is left as it is: put right what the note
says and start SealedLore again. Settings you change meanwhile last until you
quit, unless you save Settings and say to replace the old ones, which are then
kept beside the new file, renamed.

**Searching every story.** The box at the top of the list searches everything:
every message on every branch, the chapters, your Questions, the world, the
opening and the cards. A story is listed if it has all the words, with the
words around them under its title. Open one and Find goes to them, when they are
in its messages. What a plot is still keeping back isn't searched, unless you
have chosen to see spoilers.

**Managing stories.** Right-click a story in the Stories list:
- **Open folder** shows the story's files in your file manager (also for a
  story that can't be read). A story's folder copied or renamed there by
  hand is a story of its own: it is saved in its own folder from then on,
  the one it came from left as it was, and says so when it first opens.
- **Duplicate settings only** makes a new, unplayed story with the same world,
  cast, lore, style and opening.
- **Duplicate entire story** copies everything: every branch, summary and
  question, and its cost history.
- **Delete…** moves it to the desktop's Trash, so it can be restored. The Delete
  key does the same.

In the terminal: `sealedlore duplicate <id> [--settings-only]` and
`sealedlore delete <id>`, which deletes permanently after you confirm.

**File → Close story** (Ctrl+W) goes back to the start page. A chat or a
private scene kept in memory only asks first, because closing it loses it.

Anything that runs as a job of its own shows a progress dialog with a
**Stop** button: a settings review, skill suggestions, a character scan,
archiving, rebuilding summaries.

## Getting around

- **Left dock**: the Stories list (right-click for Open folder, Duplicate and
  Delete). It is put away while a story or chat is open, to give the story
  the room; **Stories**, above the transcript, or View → Stories list brings
  it back, and it then stays until you put it away again. With nothing open
  it is always there, once you have a story (before that the start page is
  the way in).
- The docks share the window's width as it changes size, until you drag the
  line between a dock and the story; from then on their widths are yours.
  The window's size and those widths are kept for the next launch.
- **Above the transcript**, a line always says how the open story or chat is
  set up: a story or a simple chat, saved on disk or **in memory only, not
  saved**, its model and how private that is, the endpoint, the route, and a
  private scene when one is open. Hover over it for the whole of it,
  including, for a story, every other call's model and route. It can't be
  changed there; it is only for reference.
- **Above the transcript**: **Find**; **Picture of this place…**, a picture
  of the place the story is at (see "Pictures of places"); and on the right,
  once a story has
  more than one branch, **Branch** names the branch you are reading: its menu
  switches to another, renames or deletes it, and **Branches** shows every
  branch at once.
- **Right dock**, beside the story (away while no story is open), its pages
  as two rows of buttons, its title naming the page shown and what it is for:
  **People** (who is in the story, by their faces; the page a story opens on:
  see "The People page"), **Scene** (who is here and where the story is, to
  correct), **Plot** (the
  clock, facts and events; shown only for a story with a plot), **Lore**,
  **Style**, **Story so far** (the chapter summaries: edit, rebuild, archive
  now; double-click one to go to it in the story) and **Media** (every
  picture and video the story has made, and its background). The
  characters' cards and pictures are on the **cast board**, which takes the
  whole window: **Cast board…** at the top of People, or View → Cast board…
  (see "Perspective and supporting characters").
  **View → Prompt page (advanced)** adds **Prompt**: exactly what the
  storyteller was sent last turn, for checking the model's work; **Copy
  prompt** copies it as readable text, **Copy request JSON** as the request
  in the form most endpoints take (OpenAI's); Anthropic's own API and the
  encrypted services are sent the same messages in a form of their own. The
  one thing it keeps back is the storyteller's notes, shown
  as a line saying how long they are (see "The storyteller's notes" under
  Setting up a story).

  ![The Prompt page: each section of the prompt with its token count and cache breakpoints, and the request as sent](screenshots/prompt-tab.png)

- **Find** (above the transcript, View → Find in story…, or Ctrl+F) searches
  the branch you are reading, older messages included. It starts at the most
  recent match; **Enter** (or ↑ Earlier) goes back through the story,
  Shift+Enter (↓ Later) forward, and Esc closes it.
- **A long story** shows about a hundred messages at a time around where you
  are reading, so going anywhere in it is quick. Scrolling up or down brings
  in the next part as you reach it; the rows at the top and bottom say how
  many messages lie beyond, with **Start of story** and **Latest** to jump to
  either end. Sending a turn always takes you back to the latest. While a
  reply is coming in, you can scroll up to read: the view stays where you
  put it, and follows the reply again once you scroll back to the end.
- **Above the transcript**: *Full story* shows every message; *What the
  storyteller sees* shows the chapter summaries standing in for archived
  prose and marks anything left out for budget (View → What the storyteller
  sees, Ctrl+Shift+V).
- **Each message** has Edit and a ⋯ menu: Regenerate this passage,
  Regenerate with a note…, Continue
  this passage (the latest one), Change this passage…, Take back this turn
  (your turns), Reroll the
  dice, Use as evidence in a review, Illustrate this passage…, New branch
  from here…, and Delete from here….
- **Markdown in a message is shown as it reads**, in stories, simple chats,
  Questions and chapter summaries alike: **bold**, *italics*, headings,
  lists, quotes, code, tables and rules, with each line break kept where it
  was written. HTML in a message is shown as text, a picture by its
  description, and a link as its words with the address after them; nothing
  in a message opens or loads anything. Edit shows the text as written, and
  Find searches the text as you see it. A message far past what anyone
  writes in one go (over 100,000 characters, a table of many hundreds of
  cells, thousands of list items, lists nested dozens deep) is shown as
  written, marks and all: drawn as Markdown it could hold the window up.
- **Text size**: View → Text size → Larger (Ctrl++) and Smaller (Ctrl+-)
  change every piece of text in the window, the story, the panels and the
  menus, from 90% to 200%; the same menu lists the sizes, and Normal
  size (Ctrl+0) goes back. It is kept for next time.
- **Theme and fonts**: View → Theme → Dark is the app's own look, and
  View → Theme → High contrast is white on black, every control outlined,
  yellow for focus and what is current. View → Fonts… picks the font for the
  window, for the story (passages, turns and the boxes you write them in) and
  for the monospace Prompt page; Restore Defaults goes back to the app's own.
  Both are kept for next time.
- **The composer**: *Playing* is the character you write (the storyteller
  never writes them); *Speaking as* is who your text lands as (that
  character, Narration, Direction, or a Question to the model); *Length* is
  how long the passages are. **More ▸** opens the rest: *Model voices* (who
  the storyteller may voice this turn), *Outcome* (and the dice),
  **Suggest…** (ideas for your next turn when you are stuck), **Private
  scene** and **OOC** (an out-of-character note). It stays open or
  closed as you leave it, opens by itself while a private scene, a roll or an
  OOC note is in use, and names an outcome or voices you chose beside it
  while closed. What you have typed and not sent stays with its story or
  chat: open another and its own comes back (for as long as the app runs).
- **Make room to read and write.** Drag the line between the story and the
  composer to make the box you type in taller or shorter; it stays as you
  leave it. Text boxes grow with what you write in them, the columns of
  every table can be dragged wider or narrower, and dialogs open at a size
  that suits your screen.
- **The status bar** says how full the storyteller's context is ("Context 4%
  used"), how much of the last prompt the endpoint's cache reused, and what
  the session and the whole story have cost; hover over any of them for the
  exact numbers. Notices show there for a few seconds as SealedLore works.
  Anything that went wrong (a read after a passage that failed, chapters
  that couldn't be written or used, a lore pick that failed) is also kept
  under the message it is about, marked ⚠, so it is still there once the
  next notice has replaced it. A read after a passage that takes a while
  counts up ("Reading the scene with … 45 s; Stop skips it"): Stop then
  skips the reads, the passage stays, and the scene or the clock stays as
  it was.
- **Shortcuts**: Enter sends, Shift+Enter is a new line, Ctrl+Enter sends
  from anywhere, Ctrl+R regenerates the latest passage (in a chat, the
  latest reply) and Ctrl+Shift+Enter continues it, as Regenerate and
  Continue beside the box do (both are in the Story menu too), Esc stops,
  Ctrl+N new, Ctrl+O import, Ctrl+S save, Ctrl+, settings, Ctrl+Shift+I
  picture, Ctrl+Shift+V the transcript view, Ctrl+Q quit. In a message you
  are editing, Ctrl+Enter saves the edit, Esc cancels it, and Ctrl+R and
  Ctrl+Shift+Enter do nothing.

## Models

Fourteen settings name a model; the text models are together on Settings →
Models, the picture models on Settings → Images. Blank ones fall back as
shown; the defaults marked ★ are NanoGPT model ids, so on another endpoint
set them to one it lists (Choose).

**Profiles.** The **Profile** row at the top of Settings → Models puts a whole set
of models back with one choice, each job's model and its route. Three come with
SealedLore:

- **Default**: what a new setup starts with. Claude Sonnet 4.6 writes, and the
  scene, plot and lore models are the small ones included in a NanoGPT
  subscription.
- **Recommended**: the best measured for each job, whatever it costs. Claude
  Opus 5.5 writes (and so summarises, drafts and writes picture prompts), and
  each other job has the premium choice of its list under **Choose**, or the
  recommended one where nothing measured better. Several times the cost of
  Default.
- **Private**: end-to-end encrypted models for every job, on NanoGPT's Private
  Mode (`private/glm-5-3` writes and reads the scene,
  `private/deepseek-v4-1-flash-1214` directs the plot and picks lore), or the same
  models on Tinfoil's own endpoint
  when that is your default or you have no NanoGPT one. Filling it in says
  what still leaves your computer unencrypted: lore sent for embeddings while
  semantic retrieval is on, Jev if large lorebooks use it, and pictures and
  videos, whose endpoints are their own.

Default and Recommended are NanoGPT's model ids (Claude goes to Anthropic's own
API when you have it as an endpoint); with no NanoGPT endpoint they say so. Mix
and match the fields as you like: the row then says **Your own mix**, and **Save
as…** keeps them under a name of your own, to choose again later. The same name
replaces your earlier one (asked first); **Delete** takes yours away. Profiles,
like the rest of the page, are kept when you press Save. **Story → Setup… →
Models** has **Use a profile**, which fills in every field with a profile's
models, so the story keeps them as its own whatever Settings has later.

**A story's own models.** A story goes with Settings → Models and follows it when
it changes. **Story → Setup… → Models** chooses any of the text models for that
story alone, with its route; **Use the models in Settings** puts it back. The
model button in the status bar chooses the storyteller for the open story alone.
The Stories list says **own models** on a story that differs from Settings. A
story from before this keeps the model it has been played on, unless that is
what Settings has, and then it follows Settings. A simple chat always has its own
model, chosen when it was made; a TEE or encrypted chat's calls all go to it.

| Setting | Where | Used for | Blank means |
|---|---|---|---|
| Story model | Settings → Models | the storyteller, in every story without its own | starts as `anthropic/claude-sonnet-4.6` |
| Summarisation model | Settings → Models | chapters, merges | the story model |
| Scene model | Settings → Models | the scene read after each passage, and a plot's clock and facts | the summarisation model |
| Plot model | Settings → Models | the plot's director (the clock and facts are read by the scene model) | the scene model |
| Authoring model | Settings → Models | drafting from a premise, plots written by the model, settings reviews | the story model |
| Lore model ★ | Settings → Models | picking lore for a large lorebook | the scene model |
| Image prompt writer | Settings → Models, or the Image dialog | writing the picture's prompt | the story model |
| Jev model ★ | `config.json` only | "Jev before each turn" | — |
| Image model ★ | Settings → Images | pictures of the story | starts as Seedream 5.0 Pro |
| Portrait model ★ | Settings → Images | portraits and the cards' pictures | starts as FLUX.3 Klein |
| Video model ★ | Settings → Video | videos | starts as Seedance 2.5 |
| Private model | Settings → Private | private scenes | — |
| Model for looks | Settings → Private | choosing the pictures a private scene's characters are shown with (never in a scene on a `TEE/` model, which uses its own) | the scene's own model |
| Embeddings model | Settings → Lore | lore vectors | `BAAI/bge-m3` (or the built-in bge-m3 on this computer) |

A model's reasoning is kept with its passage for you to read, and is never
sent back: no later request, to any model, carries it.

**How much models reason.** Settings → Generation holds the settings for
every story: temperature, max tokens and the rest for the story model, and
how much to ask models to reason, once for the story model's passages and
questions and once for every other call (the scene and plot reads, chapters,
the review, drafts, the picture prompt writer). Both start at **As low as
possible**, which is also the fastest:

- A model that reasons only when asked (Claude Sonnet 4.6, DeepSeek) is
  asked for nothing. Asking such a model for "low" would switch its
  thinking on.
- On NanoGPT, which says what each model does when it isn't told, a model
  that reasons by default (Kimi K3 and Opus 5.5, for example) is asked for
  its lowest level from the first request, even when that is already its
  default (GLM 5.3: left to itself it once reasoned far past it). The note
  under the story model's setting says what that model does left to itself,
  once SealedLore has read it.
- A model that reasons at length anyway is caught doing it, and asked for
  its lowest level from then on. When that happens a note under the
  passage says so, since that reply may have been slow to start (Kimi K3
  thought for 25 seconds at its own default, and 5 at its lowest), and
  Settings → Generation lists the models caught. The check is repeated a
  week later, in case the model has changed.
- TEE and end-to-end encrypted models start at their lowest level.

**Low**, **Medium**, **High** and **Max** ask for that much, mapped to the
nearest level the model offers; the note under each setting says what the
story model will be sent.

**Keeping the prose fresh.** A storyteller copies its own recent passages,
so a turn of phrase it has used twice becomes the way it writes: by the
middle of a long story nearly every passage may liken someone to "a man
who…" or reach for "the particular…". With **Keep the prose fresh** ticked
in Settings → Generation (it is by default), every turn reminds the
storyteller to write plainly and to let people speak and act, and SealedLore
counts the habits of the last eight passages on your computer (no model is
asked) and, when half of them share one, names it so the next passage does
without. A story with no such habits is told nothing extra. The wording is
yours to change under File → Prompts (advanced)….

**When you wait.** A turn that only waits, watches or says next to nothing
("I nod", "I keep to my berth"), or a Direction that lets time pass ("Three
days pass"), leaves the next move to the storyteller. With **Let the
storyteller make the next move when I wait** ticked in Settings → Generation
(it is by default), such a turn asks the storyteller to have something
happen, or to land a time skip on the next moment that matters, and to end
where your character can answer it; in a story whose passages match your
turn it also gets a little more room than a one-line turn would. Any other
turn is answered as before. It is never done in a story whose world is set
to quiet, nor on a turn where a plot begins an event. The storyteller still
may not decide anything for your character; if a passage does, Regenerate,
or untick the setting.

**Recommended models.** Left blank, the scene and plot models fall back, by way
of the summarisation model, to the story model, the most expensive place to
run a small call on every turn. A new setup on NanoGPT, Tinfoil, Chutes or
Kitani starts with that service's own models for the story and the small
calls (below), and so does an endpoint added with **Add Tinfoil**, **Add
Chutes** or **Add Kitani**, for its story model.
Settings → Models has **Use recommended models** to fill in the small calls'
models on a setup you already have, for the current default endpoint's service
(the line above it names which; with none of the four, NanoGPT's); nothing
changes until you press Save.

| Service | Story and scene | Plot and lore |
|---|---|---|
| NanoGPT | Claude Sonnet 4.6, then `z-ai/glm-5.3` for the scene | `deepseek/deepseek-v4.1-flash` |
| Tinfoil (end-to-end encrypted) | `glm-5-3` | `deepseek-v4-1-flash` |
| Chutes (its TEE models, end-to-end encrypted) | `zai-org/GLM-5.2-TEE` | `deepseek-ai/DeepSeek-V4.1-Flash-1214-TEE` |
| Kitani (free tier) | `qwen/qwen4-35b-a3b-uncensored` | `qwen/qwen4-35b-a3b` |

Tinfoil's are the same models as NanoGPT's private ones. Chutes serves no GLM 5.3
in a TEE, so it gets the nearest it does: GLM 5.2 read scenes and plots about
as well when measured. Kitani's are the best of its four free models
(measured on the same models through NanoGPT, at a 28,000-token budget): as a
storyteller, well behind GLM 5.3, with about twice its faults; for the scene,
like other models that don't reason (about 80 rosters of 94 right, against GLM
5.3's 89); as the plot's director, as sound as DeepSeek V4.1 Flash. **Choose** beside the story,
scene, plot and lore fields lists, under **Browse all models…**, the models
measured for that job, the recommended one first, each with a note on roughly
what it scored and what it costs (for the story, Claude Opus 5.5 as the
premium choice: the better writer on every blind judge, at about 2.4 times
Sonnet's price, and longer passages). Choosing one only fills in the field.

| For | Model | Why |
|---|---|---|
| Scene | `z-ai/glm-5.3` | The read needs a model that reasons: about 89 rosters of 94 right on judged reads, where models that don't reason got 72-78. Included in a NanoGPT subscription |
| Plot | `deepseek/deepseek-v4.1-flash` | As sound a director as any tried (3 wrong answers in 138 to both judges), about 2.5 seconds before a passage, and included in the subscription |
| Lore | `deepseek/deepseek-v4.1-flash` | Picks the lore a turn needs after each passage; with 100 entries it cut contradictions of the lore from about 10 in 32 passages to a few |

They are NanoGPT model ids. On another endpoint the fields stay blank: choose
a model that reasons for the scene and a quick one for the plot (Choose).

**How fast is each one?** Settings → Models has **Test speed…**. It sends every
model named there, and the private model, one short request, all at the same
time, asking each for the reasoning its setting asks for in play, and shows for
each:

- **First word**: the wait before its answer begins, any reasoning included,
  since that is the wait you sit through.
- **Tokens a second**: how fast the answer itself is then written, from its
  first word to its last. A model that thinks for a long time and then writes
  quickly is slow in the first and fast in this one.
- **In all**: the whole request, start to finish.

The notes say how long the answer took and how long the model reasoned. A
model used for several things is tested once, and an end-to-end encrypted
model's enclave is attested before anything is timed. It uses the fields as
they stand, so you can try a model before saving it. Each test costs a few
hundred tokens (more for a model that reasons). Speeds change with the hour
and the endpoint's load, and one short answer is a small sample: run it a few
times before choosing between models that are close.

**Which host serves a model (routes).** On NanoGPT most open models (GLM,
DeepSeek, Kimi and the like) run on several hosts, and NanoGPT picks one; on
the subscription, usually the cheapest at FP8 precision or better. The model
list's **Hosts** column says how many a model has. For a model with two or
more, **Route…** beside its field (or **Choose a route…** in the model list)
picks for you:

- **Subscription routing**: NanoGPT's own choice, as before.
- **Fastest first word**, **Fastest overall** or **Cheapest**.
- **A specific host**, from a table of each host's precision, privacy terms,
  NanoGPT's measured first token and speed, prices and caching. It is a
  preference: if that host is down, another serves the call.

**FP8 or better**, ticked by default, leaves out hosts running the model at
lower precision, or whose precision isn't listed (they are hidden from the
table while it is ticked, and the line under the table says how many and
why). So the table can show fewer hosts than the model list's Hosts column
counts: untick it to see them all, whichever route is chosen.

**Was the route followed?** NanoGPT's replies don't name their host, so each
routed call's bill is the evidence, and the status bar shows it at its
right end once a routed call has come back: **⚡ routes** when they were
followed, **⚠ route not followed** when not. Its tooltip gives each route's
roles, model, last call and why. Nothing billed means NanoGPT served the call
on its own subscription routing instead (it does this without a word when a
chosen host is down); a bill at a clearly different price than the chosen
host's means another host served it. **Any route but the
subscription's is billed pay-as-you-go, even for a model the subscription
includes.** The scene read is where a route pays most: on the fastest first
word at FP8 or better it answered in about a third of the time, as
accurately, for a fraction of a cent a read. Without the precision floor it
was slower and less accurate.

Each role has its own route, so a free storyteller and a fast paid scene read
can be the same model. A simple chat's route is chosen with its model in New
simple chat, and belongs to that chat. The storyteller's route, a story's or
a chat's, can also be changed at the bottom left, beside the model (a host
that keeps failing, say). Routes never apply to `TEE/` or
`private/` models, whose enclave is their host. Test speed… measures each
role on its route, so the same model on two routes shows as two rows. Each
host's privacy terms are its own; on NanoGPT's site your account can require
hosts that keep nothing, which then applies to every route.

## When a model misbehaves

NanoGPT runs most open models on several hosts, and they don't all behave
alike: one may be overloaded, one may have the model think far longer than
it should whatever you ask, and some serve a model at lower precision than
they claim. Hosts come and go, so SealedLore doesn't keep a list of good and
bad ones. Instead, the **Model trouble** menu under Help has two checks you
can run when something seems wrong.

**Help → Model trouble → The model takes too long before it writes…**
Choose which model to check (the story model, or the one behind the scene
read, the plot and so on). It sends the same prompt to your current route and
a few other hosts. Whenever any host keeps nothing it is given, only those are
ticked to begin with: the model maker's own if it is one, then the cheapest at
FP8 or better, since those are what NanoGPT's routing picks. Each gets three
runs, since one reply can mislead. The list shows the ticked hosts first and
sorts by any column you click; tick others as you like, and choose between a
built-in test prompt (nothing of yours) and your story's last prompt. The
results sort the same way, the quickest first. The report says which it is:

- **The host reasons far more than the others**: it has the model think at
  length whatever it's asked. Another host is better.
- **The host is slow but reasons like the others**: it's overloaded.
- **Every host reasons at length**: it's the model. A lower reasoning level
  in Settings → Generation may help.
- **Your route is as quick as the others**: the wait is likely your prompt.
  Run the check again with it.

**Help → Model trouble → The model's writing has got worse…** sends your
story's last prompt to your current route and a few other hosts, once each,
chosen the same way (hosts that keep nothing, ticked first). The replies are
shown side by side with
the hosts hidden (Reply A, B, C…) until you pick the one you like best or
press **Reveal hosts**.

In both, **Use this host** sends that model's calls to the host from now on (a
route, as Route… beside the model sets it), and **Mark as bad…** keeps a
host from ever being offered when you choose one by hand. The route dialog
shows it greyed with your reason, and **Allow again** takes the mark off.
Marking a host bad doesn't stop NanoGPT's own routing from using it: asking
NanoGPT to avoid a host bills the call pay-as-you-go, even on the
subscription.

What each check costs is shown before you run it: every host you pick is
billed pay-as-you-go, even for a model your subscription includes. Your
story's prompt only goes out after a warning saying how much of it there is
and which hosts keep prompts. In a memory-only chat the warning also says that
the hosts are not bound by that: the conversation will then exist on their
servers. A private scene's prompt, or a TEE or encrypted model's, never goes
to another host. Those models usually have one host, so the check offers
their equally private alternatives on the built-in prompt instead, or says
that trying other hosts would mean playing outside private mode.

## Models SealedLore recommends and adjusts for

Where a model is chosen for a use (the story model, a character's own model,
the scene, plot and lore models), **Choose** beside the field lists the models
measured best for that use, each with what was found, and the field shows
**★** and its tag (default, recommended, premium, budget, or *also good* for one
that isn't the first choice) beside one of them. The full
model list that **Browse all models…** opens has a **SealedLore** column saying
the same for every model, and typing *recommended* or *tuned* in its search
finds them. Claude models chosen from those lists are reached on Anthropic's
own API when you have that endpoint.

SealedLore sends every model the same story, but for some models it words a
text of the prompt its own way, or leaves one out, where testing showed it made
that model's writing better, for Claude storytellers it leaves out the lore
from the full entry that goes with other storytellers' turns (see "Always-on
entries and the lore budget"), and for some it shapes the request the way the
model's own service requires (how Claude models are asked to think on
Anthropic's own API, cache markers for Claude, the form NanoGPT's encrypted
models need). A model field shows **· tuned prompts** beside a model whose
prompt is worded for that use, or **· tuned** for the rest, and its tooltip
says what is done; the story model button in the status bar says so too. A
text you edit under File → Prompts (advanced)… stays yours for every model; the
editor says which models get their own wording of a text.

A text is worded for a model only where blind judges preferred what that model
wrote with it. Other wordings of the storyteller's prompt were tried for Claude
Opus 5.5, Claude Sonnet 4.6, GLM 5.3, MiMo V2.6 Pro and DeepSeek V3.2, each aimed
at what that model gets wrong, and none did better than the usual one without
bringing a new fault, so those models are sent it as it is. Of the five as
storytellers, Claude Opus 5.5 ranked first, GLM 5.3 and Claude Sonnet 4.6 next
(GLM 5.3 ahead over many turns, at a fraction of the cost), then MiMo V2.6 Pro
and DeepSeek V3.2.

**Help → Models SealedLore recommends and adjusts for…** lists both: the
recommended models for each use, and every adjustment with why.

## Setting up a story

**Write a story from scratch** (on the start page, or File → New…) walks
through what a story needs to begin, a step at a time: its title and world,
its characters, where it begins and what
happens first, the person, tense and length it is told in, and whether the
model writes it a plot (see
[A plot written by the model](#a-plot-written-by-the-model)).

The story is made, and listed in your Stories, once its first step is done,
so its **Characters** step is the cast board's own list and card: every
field a card has, pictures drawn or chosen from a file (their sheets of
looks and expressions are on the cast board itself), and **You play** to
choose your own character (or nobody, to direct the story). Make as many or as
few as you like, in as much or as little detail: a name is enough to begin.
The more you put on the cards, the more say you have in who they are; anyone
you leave out, the storyteller makes up as the story needs them. For a story
set in a world that already exists, **Fill with lore characters…** writes
cards for its people (see Perspective and supporting characters).

**Create the story** then goes to Start, which asks who you play and offers
portraits for anyone still without one before the opening is written. With a
plot asked for on the last step, the model writes it first.
Everything else keeps its default and is in Setup and on the cast board;
**Advanced setup…** opens Setup instead, characters included.
**Cancel** after the first step asks whether to keep the story made so far
(not begun, in your Stories) or discard it to the Trash.

**Story → Setup…** holds what a story is built on:
- **About**: the story's title and description, how outcomes are decided
  (see [Outcomes and dice](#outcomes-and-dice)), how much the world does on
  its own, whether to offer choices after each passage (see **Suggest…**
  below), and the story's picture style;
- **World**: the setting and its rules, sent with every turn and cached;
- **Storyteller's notes**: the story's secrets, for the storyteller alone
  (see "The storyteller's notes" below);
- **Characters**: the cast board's list and card, with every card's fields,
  portraits and **Fill with lore characters…** (the sheets of pictures stay
  on the cast board). Cards are kept as you make them, as on the cast board,
  so Cancel doesn't take them back; the Starting scene tab
  lists whoever you made here;
- **Style**: length, perspective, person, tense and the rest, the same form as
  the Style page beside the story, so a new story's opening is written the way
  you want it;
- **Opening**: notes the model writes up, or a passage used as written. Write
  it in the person and tense the story is told in: the first passages take
  their voice from it;
- **Starting scene**: where the story begins, who is there, and which
  character to suggest playing. By default the opening decides who is there
  (the people at their posts, whoever the place would have); set someone to
  **Present** or **Not present** to decide it yourself. Anyone not there can
  still come in later;
- **Private scenes**: how the private model is told to write: compact rules
  (the default, for smaller models), the story's full rules, or your own, and
  notes added to them in any mode. Whichever you choose, it is always given
  the story's world, cast, lore, scene and history, and told each turn who
  you play, who is present and how long to write;
- **Models**: the models this story uses in place of those in Settings (see
  [Models](#models)).

**Story → Start story…** asks who you're playing and who is there at the start
(the same choice as Setup's, so a new story can have its cast made first),
where it begins when the story offers a choice (**Begin at**, with each
place's description under it; the places you don't choose are left out of
the story for good),
and which main characters another model plays from the first passage (see
"Characters played by their own model (a trial)"): tick one and name its model,
or press **Choose**. Then it runs the opening, so your first turn is in
character.

The opening and starting scene are where a story *begins*. To change how a
story already under way began (say, the other character is the one stranded),
edit them in Setup and save: it offers to start a new playthrough from them,
and the story so far is kept as it is.

**The storyteller's notes** (Story → Setup… → Storyteller's notes) are the
truth behind what the story has not shown yet: what is really under the
floor, who took the money and why, what the people in it want and what they
hide. Only the storyteller is sent them, with every turn, after the world. It
holds to them: when your character finds something out, by looking, by asking
the right person or by being there, what they find is what the notes say, the
same every time. People act on what they want and hide without the narration
saying so, and nobody gives a secret away before the story has earned it.
Without notes the storyteller makes the answer up when it is asked for, and
may make up another the next time.

Write your own as plain facts, or leave the box empty for a story with no
secrets. What your character already knows belongs in World or Lore; the
notes are for what they would have to find out. Notes a model wrote, or that
came with a plot file you imported, are kept
from you, so the story can surprise you: the tab says only how long they are,
with **Show them** to read and change them and **Clear them** to take them
out unread (it asks first). Read and left as they were, they are out of sight
again the next time you open Setup; change them and they are yours. A change
takes hold from the next passage, costs one cache miss, and needs no new
playthrough.

Nothing that reads the story as you play is sent them: not the scene and plot
reads, the chapters or the lore pick, and a settings review is told only that
there are notes. What does have them is whatever writes from the
storyteller's own prompt: a private scene's model, and a Question, which the
storyteller answers from them (asking it outright what is under the floor is
one way to be told). The writer of a picture's or a video's prompt reads the
story without them: nothing in them is for a picture to show. One other
model is told them: the one that writes or rewrites a plot for the story, so
that the plot is true to them; what it writes is kept from you as they are. The
Prompt page shows a line in their
place as well ("(the storyteller's notes: 120 words, kept from the author)"),
in what it shows and in what it copies, unless **Show plot (spoilers)** is
ticked on the Plot page; a story with no plot has no such switch, and its
notes are read in Setup. They are part of the story's setup: a scenario file,
a restart, Duplicate settings and a story backup carry them, still unread
where a model wrote them. A plot file can hold them too, under
`# Storyteller's notes`, and the plot editor has a page for them (below). A
simple chat has none.

A **scenario** is that setup, plus the cast and supporting characters, lore,
style, plot, outcome mode, world activity, picture style and reference
pictures, in one file with no playthrough in it:
- **Story → Export → Scenario…** writes the current story's setup to a file,
  its characters as the story has them (a model that plays one of them, and the
  tie to their card in Your characters, stay on your computer);
- **File → Import…** starts a new story from one, opening Setup first so you
  can change anything (the style above all) before its opening is written;
  Start follows once you save, and Cancel keeps it unbegun;
- **Story → Restart as new playthrough…** starts over from the current story's
  setup without a file, opening Setup first in the same way.

From the terminal: `sealedlore scenario export <id> <file>`,
`sealedlore scenario import <file>`, then `/begin <name>` in the chat.

A **plot file** is a scenario written as Markdown, with a plot as well: the
facts the story keeps and the events a director brings about
([`SampleStories/PLOT_FORMAT.md`](../SampleStories/PLOT_FORMAT.md);
`Doomsville.md` is a worked example). The Plot page shows the story clock, the
facts as they stand, and, with spoilers on, the events still to come.

![The Plot page with spoilers shown: the clock, events to come, facts, and characters held back until an event brings them in](screenshots/plot-tab.png)

**File → Import…** takes a plot file too. The sample stories that come with
SealedLore (every plot file in `SampleStories/` but the two guides) are
on the start page and in **File → New…**, in the AppImage as well, each with
its picture and its line: Doomsville there is the same as importing
`Doomsville.md`. The Ashen Reach, The Silverwood, Brasshaven and The Ninth
Furnace show other kinds of world (grimdark science fiction, traditional
fantasy, steampunk and a hellscape), each with a plot, a background picture,
and a picture of every card and every place. Rather than
write the format by hand, **File → Plot file editor…** writes it for you: the
world, opening, characters, places, lore, storyteller's notes, facts and
events each get a form,
conditions and what an event brings or sets are picked from what the file
already has, and the problems list at the bottom is exactly what the importer
would say, each against the item to fix. Characters, places and lore entries
can be given reference pictures there (**Add…** under Pictures): they are
kept in a `pictures` folder beside the plot file, so share the folder with
the file, and are put on the cards when the file is imported. It needs no
story open; the editor's own **Start a story from this file** (its File menu)
saves and imports in one go.

**Add from…**, under the list on the left, brings in what you already have:
characters from Your characters (every version), entries from a lorebook in
Lorebooks, and the cast, places and lore of any other story. Tick what you
want; each comes as a copy, its pictures (with their labels) copied into the
`pictures` folder, so the plot file holds everything and can be shared on its
own, and nothing you change in the plot reaches where it came from. A
character's personality goes after their description, as the storyteller is
told it, and a character from a SillyTavern card can bring their own lorebook
as lore entries (**Bring their own lorebooks too**). Nothing is brought whose
name the plot already has: the dialog says which were left out. A plot file
not saved yet is saved first for the pictures (asked); otherwise they come
without them.

A character players may swap for their own (**Players may swap in a
character of their own** on their page) can have the plot speak of them in
placeholders, so whoever plays the part gets their own name and pronouns:
`{Elena}` for a name, `{Elena:they}`, `{Elena:them}`, `{Elena:their}`,
`{Elena:theirs}` and `{Elena:themselves}` for a pronoun (see the format
guide). Give them a **Gender**, write the plot as you would, then press
**Convert to placeholders…**: it lists every sentence that names them or has
a "she" or "he" that may mean them, with what it says now and, in a box, how
it would read with its placeholders made. Change anything in the box (a
pronoun that is someone else's back to "she", `{Elena:them}` for
`{Elena:their}`), then tick it. A sentence where everything found is sure is
ticked already; one with a pronoun that may mean someone else (a sentence
that also names someone of the same gender, or someone whose gender isn't
said) is left for you to check. **Convert the ticked** puts each ticked
sentence in as its box reads; a placeholder mistyped there is pointed out
under it, and the importer notes one in a file too. Giving the other
characters a gender lets it tell more of them apart.

Any words can be linked by hand too: select them in a long text box (a
place's description, an event's text, the world) and right-click **Link to a
character…**. It guesses whom and how from what you selected ("your" is that
part's "his or her", "you" their name) and shows the sentence as it will read
for someone else in the part, as a man and as a woman. Linking "you" needs the
verb changed with it ("you have" reads "Sam has"), which it points out. Links
show underlined in the accent colour, and one that names nobody is wavy, in
the error colour. Right-click a link for **Unlink**. A part named as a
description ("The survivor", "Your partner") is only ever renamed whole when
someone takes it, never its "The" or "Your".

A plot file can carry the story's secrets as well: a `# Storyteller's notes`
section, the truth behind what the story has not shown yet and what its
people want and hide, sent to the storyteller alone. In the editor they are
the **Storyteller's notes** row, after Lore, and are shown there plainly: the
editor is for whoever writes the file. Whoever imports the file has not read
them, so in the new story they are unread under Story → Setup… →
Storyteller's notes until **Show them** is pressed, as a draft's are. The
importer notes it when they name a character, place or lore entry the file
keeps hidden, since the storyteller would then know of them before the
event that brings them in. **Story → Plot → Add a plot from a file…** takes a file's
facts and events only, never its notes.

How a plot is worded matters as much as what is in it: a trigger the
director can't judge from a passage waits for good, a watched fact with a
loose meaning flips on the first stranger, an aftermath that fits one outcome
is told as fact after the other. **Help → Writing a plot that plays well**
(also in the plot file editor's Help menu, beside the format guide) opens
[`SampleStories/WRITING_PLOTS.md`](../SampleStories/WRITING_PLOTS.md): what
each part of a plot is read by, and how to word it, with good and bad
examples in the style of the samples.

### A plot written by the model

A story can have a plot without anyone writing one by hand. **Story → Plot → Write a
plot with the model…** gives the open story one, the last step of **Write a
story from scratch** offers one, and so does **Draft a story from an idea**.
Choose:
- **A plot the model makes up from the story's world and characters**: it
  reads the story's world, opening, cast and lore, and builds the plot from
  them;
- **A plot from what I describe**: your own words (what should happen, to
  whom, the twists you want), and, if you like, how many events (a few,
  several or many), how often in the story's own days and weeks (close
  together, now and then, far apart), how big (small and personal, some of
  each, or world-changing), how disruptive (gentle, steady or upending), the
  kinds of event you want most (danger and fights, mysteries and secrets, new
  people arriving, bonds and rivalries, power and betrayal, exploration and
  discovery, disasters, hard choices), how many **Newcomers** it may bring
  in (people, places and lore the story doesn't have yet: none, a few,
  several or many) and how much it writes **About each** of them (briefly, or
  in depth). Anything you leave alone, the model decides.

A plot asked for in **Draft a story from an idea** writes its newcomers as
fully as the story's own characters were drafted (briefly or in depth, the
draft's **About each**), unless the plot's own **About each** says
otherwise.

The authoring model writes it (see [Models](#models)), in a minute or a few:
a plot's facts, its events on the timeline and off it, and the people, places
and lore its events bring in, kept hidden until they do. The call counts
toward the story's cost (Plot writing, in Story → Usage and cost…). What
comes back is checked as a plot file is: anything the importer can't read, a
newcomer whose name another character's answers to, or someone hidden named
before an event brings them in goes back to the model once to be put right,
and whatever still can't be used is left out. The story's own world, opening
and cards are never changed, though one of its lore entries may become one of
the plot's places. A story with a plot has it replaced.

When the plot rests on a truth about something the story already has (what
a thing really is, what someone is hiding and why), the model may write it as
storyteller's notes, so the storyteller plays true to it from the first
passage. That happens only for a story with no notes of its own: notes the
story has always stand, the model is shown them, and its plot is true to
them. Notes a plot wrote are kept from you like any a model writes. The
dialog says only that there are some and how long they are ("The plot also
wrote notes for the storyteller (120 words)…"), **Show me the plot** does
not show them, and Story → Setup… → Storyteller's notes shows or clears
them.

From the guide, the plot is written when you create the story, before Start;
from an idea, once you have looked the drafted story over in Setup. A story
already under way can have one too: the model is shown where the story stands
(the scene, the chapters so far and the latest messages, never a private
scene), and the plot starts from there.

Once it is written it stays hidden, as a plot file's does: the storyteller
learns of each event only as it begins, and so do you. **Show me the plot
(spoilers)** shows it whole, with anything that had to be left out of it;
**Edit in the plot editor…** opens it there to read and change. For a story
you are setting up, saving in the editor changes that story until it begins;
for one you already had, it makes a new story (below). Otherwise, keep it a
surprise: if the Plot page shows spoilers, that is turned off too.

**Ask for changes…** lets you say what you'd like different in your own words
("more danger in the first week", "no betrayal"), without reading it if you'd
rather not: the plot is written again with that change, checked as before,
and still hidden, and the dialog says only that it was done unless you look.
Ask again as often as you like; **Undo the last change** puts the plot back
as it was before the last request. **Story → Plot → Change the plot with the
model…** does the same for any story with a plot. Notes the plot itself wrote
for the storyteller may be written again with it, for as long as you have
not changed them (the dialog then says "The storyteller's notes were
rewritten." once you have looked at the plot, never what they say, and undo
puts them back); notes of your own, or that you have changed, are never
touched.

### The plot editor on a story

**Story → Plot → Open in the plot editor…** opens the plot editor on the open
story with everything a plot file can hold of it filled in: its title and
settings, world, opening, characters, places, lore, their pictures and its
plot. **Open a story…** in the editor's File menu does the same for any of
your stories. The editor's tree is in two halves: **The story**, what every
story has (its title and settings, world, opening, characters, places, lore
and storyteller's notes), and **The plot**, what a plot adds (its clock,
facts, timeline and optional events). Every page says which half it is in.

Anything there can be changed: write the plot, rewrite a character, add or
remove people, places and lore, hide someone until an event brings them in,
make one of the story's lore entries a place the plot keeps track of your
character at (tick **Plot place…** on the entry).

On the Opening page, **The player chooses where they begin, from these
places** offers the ticked places at Start, the first being the default.
Under them, each start says what beginning there leaves out: the events that
happen at, or need a visit to, a place not chosen, the events that need those
to have happened, the ways an event can no longer go, the facts nothing left
can set, and the hidden people and places nobody brings in any more; click
one to open its page (an event, the way it can go, the person or place). An
opening or world that names one of the starts is pointed out too, since it
holds only when the story begins there. The same notes come with the file
when it is imported.

Saving never changes the story you opened. **Save as a new story…** asks for
a title and makes a new story: the same setup, unplayed, with your changes,
as Duplicate settings would make it plus what you changed. Everything the
editor doesn't show comes with it as it was: skills, looks, the models, a
card's SillyTavern fields, its link to Your characters. The editor then goes
on with the new story, and saving again changes it, until it begins; once it
has, saving makes another. **Start a new story from this** (or **Start the
story**, on the new one) saves and starts it in the main window. **Save a
copy as a plot file…** writes it all as a plot file, its pictures beside it,
to keep or share. The editor shows the whole plot, so it is a spoiler of its
own: the story's **Storyteller's notes** are on their row there in full,
unread or not. Looking changes nothing. Notes you change in the editor are
saved as read; left as they are, notes a model wrote are still unread in the
new story's Setup.

### Playing a story with your own characters (a trial)

A story can be played with characters of your own in its parts: your wizard
as the survival story's lead, your favourite character as its best friend.
The Start dialog lists, under **Play it with your own characters (a trial)**, every
part you may swap: the characters you can play, unless the story says not,
and anyone else the story marks (a plot file's `swap: yes`), each with what
they are to your character ("your closest friend"). A character the plot
keeps hidden until an event brings them in is shown by that part alone, not
by name (Doomsville's town doctor is one, to try it with). **Swap…** chooses
who plays the part: one of Your characters, a
card brought in on the spot with **Import a card file…** or **From a
link…** (kept in Your characters, as any import is), or someone you write
there and then with **Describe them yourself…**: a name, whether they are a
man or a woman, and a few lines on who they are. Someone described is this
story's alone unless you tick **Keep them in Your characters too**: until you
press Start they can be chosen again for any part, and you are asked before
what you wrote of them is dropped. Where the plot speaks of
the part in placeholders (see the plot editor), the chooser also asks whether
your character is **A man** or **A woman** ("In this story they are"), guessed
from their card, so the story's "he" and "she" for the part are theirs; their
card in Your characters stays as it is. **As written** takes the swap back.
**Play as** then names your character in the part.

Some stories leave a part for you to fill (a plot file's `swap: ask`): the
character you play, or a partner the story has you meet. Its row says **the
story makes someone up** and its button is **Choose…**. Fill it as any part,
or leave it: when you press Start, the AI makes someone up for it from the
part, the world and the opening, with your own character in mind. Before
the story begins you see whom it made up: change their name, whether they
are a man or a woman, the line on who they are or their description, or
press **Make up another**; **Go on** puts them in their parts as the boxes
hold them, so a name you change is the one the story uses. A part the story
keeps hidden is made up without being shown, unless you show the plot's
spoilers. **Leave to the story** takes back a choice.

Pressing **Start** puts your character in the part's place: their name,
description, voice, pictures and looks, as a linked copy (see "Into a story"
under Your characters), so whatever the story changes of them can go back to
their card later, and their card stays as it is meanwhile. Everything the
story has in store for the part is theirs now: the events that bring them in
or happen to them, whether the plot keeps them hidden until then, and where
they are at the start. What the plot wrote in placeholders is filled for
them exactly, name and pronouns; every other mention of the original in the
story's words is renamed: the world, the opening, the storyteller's notes,
the other characters' cards, the lore, and the plot's events and facts. A
first name becomes your character's first name and a family name their family
name; a name that isn't one of each ("The Wanderer") is said whole. Several
characters swapped at one start come out the same in any order, and what you
wrote of your own is never renamed. A place's or
lore entry's own title stays as it is, since the plot finds its places by
them, and so does the place's name in the story's words. Restart and Duplicate settings keep the story as you swapped it; a part
can be swapped again at the new Start.

Then **Your characters in their parts** asks how each came to be here: a
backstory for this story, how they came to be in this world and in the part
as the story begins (the town's doctor, who came south after their war band
broke). Type it, or press **Write one with AI** for the authoring model to
draft one from the part as the story was written for it, the world, the
opening and your character's card. It never reads the plot, so the draft
gives nothing away of what's coming; for a part the story keeps hidden, it
may tell you who they are to the story, and says so. Change the draft as you
like, or write another. **Start the story** adds each backstory to your
character's card in this story as "In this story: …" (their card in Your
characters stays as it is); a box left blank adds nothing, and **Start
without them** adds none. The storyteller knows your character only by
their card, so a backstory is how it learns their place in the story.

## Your characters

Characters you keep for any story or chat, outside every story: File → Your
characters…, or **Your characters** on the start page. The page takes the
whole window, as the cast board does; **Back to the story** (or Esc) brings
the story back as it was, its job still running if one was. A line at the
top of the page says so. A story gets its own copy of each character it
takes, on its cast board, and what the story changes of them comes back here
only when you save it here (see "Into a story" below).

On the left is every character, with a search over what their card says of
them (names, descriptions, personality, scenario, greetings and examples, its
prompts, its lorebook, maker, notes and tags), a tag to list them by, and an
order (by name, changed last, added last);
**Everyone** shows all their portraits together. Choose several in the list with
Ctrl or Shift to do the same to them all, each with their versions: add them to
the open story, export their cards into a folder (CHARX, PNG or JSON), add or
take off a tag, or delete them (the Delete key too).

![Your characters: thirty characters from the five sample stories, each with their portrait and the story they came from, and down the left a search, tags and the list of them, with New character, Import and Backup](screenshots/your-characters.webp)

A character's card has six tabs, and everything on it can be changed, added
to or taken off:

- **Card**: the character as a story has them: name, aliases, summary,
  description, personality, voice, competence and skills, with their portrait
  and other pictures. Write `{{char}}` for their name and `{{user}}` for
  whoever they talk to, as SillyTavern cards do: a story keeps them as
  written and puts the names in whenever it sends anything (see
  "`{{user}}` and `{{char}}`").
- **Pictures**: their pictures as the cast board's sheet of looks and
  expressions, with the gaps ready to draw, pictures from your computer
  dropped on a place, and Restyle.
- **For chats**: what a SillyTavern card has for a one-to-one chat: the
  scenario, the first message and the other greetings, the greetings for
  SillyTavern's group chats, example messages, the card's own system prompt
  and what comes after the chat (SillyTavern's post-history instructions). A
  story never sends these.
- **Lorebook**: the card's own lore, offered to a story's lore when they join
  one. **Add an entry**, **Copy** or **Remove** one, or move the one chosen
  with **Move up** and **Move down** (or Alt+Up and Alt+Down in the list; not
  while a search hides some entries). Their order is the one SillyTavern lists
  them in and a story takes them in. The one chosen shows its name, keywords,
  text, whether it is on or always sent, its order, SillyTavern's second
  keywords and how its keywords match. Everything else
  on an entry (its place in the prompt, its chance, groups and timing, other
  apps' settings) is under **Everything else on this entry (JSON)**, and the
  book's own settings likewise. A story uses an entry's keywords, its text and
  its switches; the rest goes out with the card for SillyTavern and other
  apps. **Import a lorebook…** puts another in its place, and **Export…** saves
  it as a SillyTavern lorebook file, both converting exactly as SillyTavern
  itself does between a card's lorebook and its lorebook files. As there, a
  lorebook file has no place for a few of a card's settings (the book's
  description, scan depth, budget and recursion, and an entry's priority), so
  a book exported and imported again loses those. Import also takes the
  lorebooks SillyTavern takes from other apps (NovelAI's, Agnai's and
  RisuAI's, below), converted as SillyTavern converts them before they go on
  the card. **Remove the lorebook** takes it off. As in SillyTavern, a
  keyword written `/like this/` is a
  regular expression and any other is matched as written, whatever the
  entry's **Keywords are regular expressions** says; a story uses the plain
  ones. An entry whose text begins with SillyTavern's `@@activate` is always
  sent in a story, one with `@@dont_activate` never, and those lines are
  left out of what the storyteller reads.
- **Files**: every other file on the card (below).
- **About**: who made the card, its version, its tags, its maker's notes, its
  sources, and where it came from; and, each under a heading that opens it,
  the maker's notes in other languages and other apps' settings on the card
  (as JSON).

![A character's card in Your characters, on the first of its six tabs: Professor Adelaide Quill from Brasshaven, her portrait with the buttons that draw or change it, her name, aliases, summary, description and voice, and above them Chat with them…, Draft a story with them…, Add to the story, Export and More](screenshots/your-characters-card.webp)

**Writing their profile with AI.** **Write with AI** above the card has two
choices, both on the authoring model (Settings → Models):

- **Expand character profile…** fills in what the card is missing from what
  it says, and keeps what is written.
- **Generate character profile…** writes the whole profile anew, taking the
  card as a starting point where it fits.

Each first asks how: say it in your own words, or start from **Ideas**
("make them tougher", "shy and quiet", "a criminal version of themselves") and
change it; Expand changes what is written only as far as you ask. Tick **They
come from an existing world** and name it (Shakespeare's Hamlet, the Arthurian
legends) to have them filled in from that world's lore, as **Fill with lore
characters…** does for a story: make a character called Hamlet, name the
play, and Generate writes him as it has him. What comes back is shown
field by field (name, aliases, where they come from, summary, description,
personality, voice, what they can do, and for chats a scenario, a greeting,
example messages and tags), each with what it was, to untick or change
first: nothing goes on the card until **Put on the card**.

Every field of a SillyTavern V3 card is kept, so a card imported and exported
again comes back as it was. (The note SillyTavern puts at a depth in a chat
becomes the end of the description.)

**Every file on the card is kept too.** Besides the portrait and expression
pictures, a card can carry a background, pictures its greetings show (RisuAI
cards often have dozens), a second icon, sounds and fonts. They are kept with
the character, listed on the **Files** tab (a picture as a thumbnail;
double-click it, or press Enter, to see it full size), and go out with them in
a CHARX export. Each
character's files are in a folder of their own, under the names the card
gave them. **Add files…** puts files from your computer on the card and
**Add a link…** a file it only points to (an `https://` address, never
fetched); **Remove** takes one off; **Replace…** puts another file's content in
the chosen one's place, keeping its name, kind and place on the card, so a
greeting that shows it still does. The one chosen can be renamed (a
greeting names its pictures so) and given another kind (a background, an
expression, RisuAI's own, or any you type). **Save as…** saves one where you
choose; **Add to their pictures** makes a copy of a picture one of the
character's own, for portraits, looks and expressions.
What SealedLore does with them:

- the card's **background** goes behind a chat with them, or a story made
  from their card;
- the **pictures a greeting shows** (RisuAI's `{{img::name}}` and the like,
  or a picture whose address is a file of the card's) appear under that
  greeting, in a chat or as a story's opening, taken out of the text the
  model reads;
- sounds, videos and music a greeting plays stay with the card: SealedLore
  doesn't play them in a chat.

A picture in a form whose hidden data can't be removed (a GIF, say) is
redrawn as it comes in, as any picture brought in is; anything else is kept
as it came.

**New character** starts one from a blank card. **Import** takes cards from
files (several at once), a card by link, and a SillyTavern expression pack
(a zip of pictures) for the character shown. **Export** saves a character as
a PNG card with their portrait, a CHARX card with every picture and every
file the card came with (under its own type, name and place), or a JSON
card (a PNG or JSON card keeps only the files that are links: the spec asks
for a card's files to go in a CHARX). A card goes out as you have changed
it, dated by its last change. To change a copy and keep the original as it
is, use **More**: **New version of this character…** makes a whole copy kept
with them (chosen above the card), and **Duplicate as a new character** a
whole copy of their own; either has its own pictures, files and lorebook.
More also renames a version, or deletes one: their card goes to the Trash as
a CHARX file you can import again. **A story from their
card's own scenario…** (also under More) makes a new story from the card as a
SillyTavern card does (below).

Pictures drawn here are paid for as a story's are, and what they have cost so
far is said under the character's name. While a story's private scene is open
they wait, as the story's cards' pictures do.

**Backing them all up.** **Backup → Back up all your characters…** (beside
Import) puts every character in one file: their versions, every picture and
file on their cards, the pictures drawn for them and what those cost. Unlike a
card file each, it keeps their versions and the ids stories link them by, so a
story backup and this one, put back on another computer, are still linked.
**Backup → Restore from a backup…**, or **File → Import…** of the file, puts
it back: characters you don't have come back as they were, and if some are
here already you choose whether to keep yours (the default) or put the
backup's in their place. No file of a character you have is written over: a
picture in the backup with the name of one of yours is kept beside it. A
backup is put back whole or not at all: one that can't be written (a full
disk), or that claims to hold far more than a file of its size can, is refused
with your characters as they were. Like a story backup, it holds the prompts
their pictures were drawn from, so keep it as you keep your stories.

**Chat with them…** starts a simple chat (see "Simple chat") from their card.
Before it starts you see, and can change, everything it is made of:

- who you are (the card's `{{user}}`) and, if you like, a few words about you,
  offered again the next time (unless the chat is kept in memory only);
- the **system prompt**: the card's own if it has one (where it writes
  `{{original}}`, the plain one goes), else a plain one telling the model to
  write only their replies;
- the **tail**: the card's post-history instructions; **Saved prompts**,
  under it, puts one of your saved system prompts and its tail in place of
  both;
- the **first message**: their card (description, personality, scenario, how
  they talk, and who you are), kept in full however long the chat grows;
- **their greeting**, the first reply, as the card wrote it (any of its
  greetings, changed if you like), or none, and then the first message is
  sent and the model answers it (on a TEE or encrypted model still being
  checked, it waits in the box to type in instead, to send once it is).

They are one of the chat's people, with every picture of theirs (see "Simple
chat"), so a picture of the chat draws them as they are shown there. The
card's background goes behind the
chat, and the pictures their greeting shows appear under it (see "Every file
on the card is kept too" above).

**Draft a story with them…** opens the premise dialog (see "Drafting a story,
and reviewing its settings") with them in it: say what kind of story, in what
world, and whom you play. The model drafts the world, the other characters,
the lore and the opening around them, and their card stands as it is: what
the story changes of them (their role in this world, what has happened to
them) is added to their description as a change of this story's, which their
card can take or not (below). A story drafted around them is made from their
card, so their own lorebook comes whole: the model reads every entry before
it writes, however long the lorebook, so the world and the opening agree with
it and its own lore covers only what the lorebook doesn't, and every entry
goes into the story's lore as it is. The premise dialog says so before
anything is sent. Entries that are disabled stay out of what the model reads,
as they stay out of play. When the premise puts them somewhere their
lorebook doesn't fit (a river-pilot of an invented world running a ferry in
present-day Maine), the model may find entries that don't hold in this story:
those come in disabled, kept on the Lore page for you to tick Enabled on, and
never sent to the storyteller meanwhile. If the draft writes an entry under
the same title as one of theirs, or copies one, theirs is kept and the notes
after the draft say so. **Choose…** beside them builds the story around others
too, and **Draft a story from an idea** offers the same once you keep any
characters.

**Into a story.** On the cast board, **From Your characters…** (also in the
new story guide's characters step and Setup's Characters tab) puts any of
your characters into the open story, on the cast or as supporting
characters, with their pictures. **Add to the story** on their page does the
same for the one shown. Their own lorebook stays out: a lorebook is usually
about the character's own world, and the storyteller takes everything in a
story's lore as true of that story, so in a story with a world of its own
(Doomsville, say) it would clash with it. The dialog says which lorebooks
stay out and why, and **Bring their lorebook too** brings one in anyway, for
a lorebook that is about the character alone. Ticked, it first shows you the
lorebook's entries, every one ticked: untick what doesn't belong in this
story (unticking the lorebook's own line unticks it all, and a search finds
entries in a long one), choose an entry to change its title, keywords or
words, then **Bring in** the ones still ticked, or Cancel to add nobody.
What you leave out or change there is this story's alone: their card keeps
its lorebook as it is, and what came in can still be changed on the Lore
page. The message afterwards says how many entries came and how many you
left out. Their lorebook stays on their card either way. Only a
story made from their card (its own scenario, or a draft built around them)
takes the lorebook without asking. Their card's `{{char}}` and `{{user}}`,
and their lorebook's, stay as written in the story and mean them and the
story's player (see "`{{user}}` and `{{char}}`").

A character from Your characters says so on their Card tab on the cast
board, with what has changed since they joined: in this story (a new
picture, a changed description), on their card, or both. **Changes…** shows
each change side by side, ticked, and offers:

- **Save the ticked to the card**: their card takes them, `{{char}}` and
  `{{user}}` where the card writes them, so every story they join from now
  on has them;
- **Save as a new version…**: the character as this story has them becomes a
  new version of their card, kept beside it, and this story's character is
  that version from now on;
- **Keep them in this story only**: the card stays as it is, and the cast
  board says so quietly until there are other changes;
- **Take the ticked into this story**: changes made to their card since.

**Out of a story.** Any character a story made, or brought in some other
way, can be kept in Your characters, to join other stories. **Save to Your
characters…** at the top of the cast board lists the
story's characters, the one shown ticked: tick any of them, or **All**, and
each goes into Your characters with their pictures, linked to the story's as
if they had come from there, so what either side changes later can go to the
other (Changes…, above). The same is in the new story guide's characters
step and Setup's Characters tab, and in Your
characters' own **Import → Characters from the open story…**. A character
already there is listed but can't be ticked again: Changes… is how their card
takes what this story changed. Their Card tab says which a character is: "Only
in this story, not in Your characters." with **Save them to Your characters**
for that one alone, or where their card is. **Their card…** opens Your
characters on a character whose story copy is in step with their card.

## Lorebooks

Lorebooks you keep for any story, outside every story: File → Lorebooks…, or
**Lorebooks** on the start page. A lorebook here is a world's lore on its
own, not a character's: start any number of stories in it, with whoever you
like from Your characters, and change, export or bring it into a story's lore
whenever you want. The page takes the whole window, as Your characters does;
**Back to the story** (or Esc) brings the story back as it was.

On the left is every lorebook you keep, with a search over its name and its
entries' titles, and an order (by name, changed last, added last).
**New lorebook** starts an empty one; **Import → Lorebooks from files…** takes
SillyTavern's lorebook files and the ones SillyTavern imports from NovelAI,
Agnai and RisuAI (see "SillyTavern cards and lorebooks"), or the lorebook on a
character card; **Import → A lorebook from a link…** fetches one from Chub or
a link to its file. Files dropped on the page are imported too. A lorebook is
kept exactly as it came, every setting SillyTavern reads included, so
**Export…** gives back a SillyTavern lorebook file with everything it had and
anything you changed.

On the right are its name, its size (entries, words, how many always sent)
and where it came from, and every entry to read, change, add, copy, move or
remove, as a character's own Lorebook tab has them. Titles are read as words:
the marks some lorebooks dress them in ("[👤] John Hale",
"═══[World]═══") are left off when a story takes them. **More** duplicates or
deletes it (a copy goes to the Trash as a SillyTavern lorebook file; stories
made from it keep their own lore).

**New story from this lorebook…** makes a story set in its world. It asks
the story's title, who you play (a name, and a line about them; blank, and you
choose someone from the cast when it begins), whether to **Bring in
characters from Your characters** next, and whether to **Find the people its
lore describes, to make them characters** (below), and which rules its lore
**fires by**: **SillyTavern's rules** (the default, since the lorebook was
written for them: every entry's own second keywords, chance, timing, groups
and order work as they did there) or **SealedLore's rules** (see "Lore fired
exactly as SillyTavern fires it"); it says which of SillyTavern's settings
the lorebook's entries use. The story takes a copy of every entry as its
lore, always-sent ones still always sent, so what you change here afterwards
reaches only stories made after; Setup opens next, then Start. A story made
from a character card's own scenario asks the same when the card has a
lorebook.

What the import says it couldn't bring follows the rules chosen. Under either
rules it says what is really lost: where in the prompt an entry went (at a
depth in the chat or by the Author's Note: SealedLore places lore itself) and
entries with no text. An entry with a 0% chance, which SillyTavern never
sends, comes in switched off (tick Enabled on the Lore page to send it).
Under SealedLore's rules it also names the settings those rules don't use,
such as second keywords (the first keywords alone decide); each entry keeps
them, so switching the story to SillyTavern's rules later puts them to work.
An entry kept out of recursion needs no note: SealedLore's rules never fire
an entry from another entry's text. A story already open can take a kept
lorebook's entries too: **Add to
the open story…** here, or **From Lorebooks…** in the Lore page's
SillyTavern lorebook menu, lists them all to untick or change for that story
alone. **Keep in Lorebooks…** in the same menu keeps the story's lore as a
lorebook of its own, and Your characters' **More → Keep their lorebook in
Lorebooks** keeps a character's own.

File → Import… of a lorebook asks what to do with it: **Keep in Lorebooks**,
**Start a new story** (kept too), or, with a story open, **Add to this
story**.

### The people a lorebook describes

Many lorebooks carry a world's characters as entries of their own (a
profile each: name, appearance, personality), or several in one (a ship's
crew, a family), and instructions for the storyteller beside the lore (a
writing style, rules for dialogue or combat). **Find the people…** reads them
with the authoring model: on the Lore page for the story's lore, and on a
kept lorebook's page. It is shown each entry's title, keywords, opening words
and headings, a few dozen entries a call, and an entry about several people
on its own; it only names and points, and each person's card is their part of
the entry exactly as written, so nothing in the lorebook is lost and nothing
is made up. A long lorebook takes a few calls (about seven for 300 entries).
Someone with only a line in a list ("- Ben Ortiz: the mayor") stays in the
lore, and the list of what was found says so.

In a story you then say where each person goes: **Cast** (their whole card is
sent every turn, and you can play them), **Supporting** (sent when the story
names them; everyone starts here) or **Leave in the lore**. Someone the story
already has a card for is offered **Has a card: take the entry out**. Their
entries come out of the lore once they have a card, since the card has their
words now; an entry that held several people keeps what was nobody's. Tick
**Your characters** beside anyone to keep them there too, linked to the
story's card. Entries of instructions are listed below the people, each with
**Move into the style notes** to tick: unticked they stay lore, sent like any
other entry; ticked they go into Style → Other notes (a hand-edited style
block takes them in its own text), sent every turn. SealedLore's own rules
stand either way.

On a kept lorebook's page, the people you tick are kept in Your characters,
each with their profile from the lorebook as their description and the
lorebook's name as a tag, so any of them can join a story set in any world;
the lorebook itself stays as it is. Its instructions are pointed out, to move
when a story is made from it.

## SillyTavern cards and lorebooks

SealedLore reads and writes the character cards and lorebooks SillyTavern
uses, which is also how Chub, JanitorAI and most card sites share them.

**A card into Your characters.** File → Import… takes a card: a PNG with the
card inside it, a JSON file, or a CHARX. File → Import from a link… takes its
link instead (below). The card's character is kept in Your characters
(above), with every field, picture and file the card has, and its page
opens; the message after it says what the card's files are.
**A story from their card's own scenario…** (under More) there makes a new
story from it, and asks:

- whether the card is **one character** the storyteller plays, or **a world,
  or a narrator for several people** (its description then becomes the
  story's world, with no card of its own; **Fill with lore characters…** on
  the cast board can write cards for the people in it);
- **who you play**: SealedLore needs a character for you where SillyTavern
  has your persona. Every `{{user}}` on the card means them, and every
  `{{char}}` the card's character (see "`{{user}}` and `{{char}}`");
- which **greeting** opens the story, or none, and you write the first turn.

The card's description and personality become the character's card, its
example messages their voice, its scenario the story's world, its whole
lorebook the story's lore (the dialog says so: a story made from a card is
set in the card's own world), and its picture their portrait (a world's picture goes
behind the story). Cards from card sites are often long; if the cast's cards
no longer fit their room in the prompt, the largest are sent condensed (see
"When the cast's cards don't fit"). The card's own background goes behind the
story, and the pictures the opening greeting shows appear under the opening
once the story begins. The story's character is linked to their card in Your
characters, as **Add to the story** links one, so **Changes…** on their Card
tab works for them; expression pictures you chose to leave out of the story
count as kept here, not as a change. Setup opens next, to set the style before
the story begins. What the card holds that SealedLore has no place for is
listed: its own system prompt (SealedLore's storyteller rules stand, though a
tick adds it to Style → Other notes), its tags, macros other than `{{char}}` and
`{{user}}`, the other greetings, and lorebook settings (below).

**A card into a story.** On the cast board, **SillyTavern cards → Import a
character card…** adds the card's character to the open story, on the cast
or as a supporting character. As with From Your characters…, its lorebook
stays out unless you tick **Bring their lorebook too**, and the question
says why; ticked, you choose its entries for this story first, the same way.
Its `{{char}}` means them and its `{{user}}` the story's player. A card with
files of its own (a background, pictures its greetings show) is also kept
whole in Your characters, and the story's character linked to it, as From Your
characters… would; during a private scene that waits until the scene ends.
Once in, the lore a card brought is the story's own: removing the character
later leaves it, and the question asking whether to remove them says how
many entries came from their lorebook. Where those entries write `{{char}}`,
their name is written in as they go, so the lore goes on meaning them.
Remove what the story no longer needs on the Lore page.

**Where lore came from.** Whichever way a lorebook comes in (a story made
from a card, a story drafted around them, a character joining with Bring
their lorebook too, a lorebook file), the message
afterwards says how many entries went into the story's lore, and on the Lore
page each one says where it came from: "(from Elena Ruiz's lorebook)" beside
its title in the list, and over the entry. Lore you write yourself, or that a
draft wrote, has no such mark. **Show the story as it is now**, after a draft,
marks them the same way.

**A character out.** **SillyTavern cards → Export this character as a card…**
(or Story → Export → SillyTavern card…) saves a character as a card: a PNG
with their portrait when they have one, else JSON, with the story's lore as
its lorebook if you say so. A character with more than one picture can be
saved as a CHARX card with every picture in it: the portrait is its icon and
the rest are expression pictures named by their expressions, as SillyTavern
and RisuAI read them. (A story's character holds none of the card's other
files: those stay with the card in Your characters, whose Export puts them
back in.) The card's description carries the character's card,
voice and skills; SealedLore's own fields ride along inside it (a picture's
look as well as its expression, and their sheet on the cast board), so a
card exported from SealedLore comes back whole.

**Lorebooks.** On the Lore page, **SillyTavern lorebook → Import a lorebook…**
adds a lorebook's entries to the story's lore (a card's own lorebook can be
imported the same way), and **SillyTavern lorebook → Export the lore as a
lorebook…** (or Story → Export → SillyTavern lorebook…) saves the story's
lore as one. File → Import… of a lorebook keeps it in Lorebooks, starts a
story with it, or adds it to the story that is open, as you choose (see
"Lorebooks").
An entry's keywords, content, whether it is constant (always on) and whether
it is on come across. What SealedLore's lore has nothing like is left out
and listed: second keywords and their logic, keywords written as regular
expressions, a chance below 100%, sticky, cooldown and delay, inclusion
groups, a place in the prompt such as the Author's Note or a depth,
recursion settings and character filters. Characters and lore the plot
hasn't brought in yet are exported only with spoilers shown.

Besides SillyTavern's own lorebook files, the Lore page, File → Import… and a
character's Lorebook tab in Your characters take the ones SillyTavern itself
imports from other apps (and so does a link to one's JSON file, below):
**NovelAI**'s (a `.lorebook` file, or a picture with the lorebook inside it),
**Agnai**'s memory books and **RisuAI**'s lorebook exports. Each is converted
exactly as SillyTavern converts it, and what that conversion has no place for
is lost as it is in SillyTavern: a NovelAI entry keeps its keys, text, name,
whether it is on and its budget priority (as its order), and loses the rest,
its Always On among them (which is listed, as a story could have kept it); an
Agnai entry keeps all but its priority; a RisuAI entry keeps its keys and
second keys, whether it is always active or selective, its order and its
chance of being sent, and loses its folder and its own case and
regular-expression switches. A file SillyTavern couldn't convert either is
refused, saying why. A character's own lorebook in Your characters can also
be put in order there, entry by entry (**Move up**, **Move down**).

**By link.** Instead of downloading a card first, paste its link: File →
Import from a link… (or Import on Your characters' page) to keep it in Your
characters, **SillyTavern cards → Import a card from
a link…** on the cast board for the open story, and **SillyTavern lorebook →
Import a lorebook from a link…** on the Lore page. It takes:

- a character's or a lorebook's page on **Chub** (chub.ai or characterhub.org):
  the card is put together from Chub's own fields, as SillyTavern does, with
  its picture;
- a character's page on **RisuRealm**, fetched as its own Download button
  gives it: an older card as a PNG card, a newer one only as a CHARX, which
  carries every picture the card has for RisuAI (a set of expressions can
  run to tens of megabytes), all of them kept in Your characters;
- a link straight to a card's file (PNG, JSON or CHARX) or a lorebook's
  (JSON), wherever it is kept.

A card's file over 20 MB is asked about before it is downloaded, with its
size: a card is usually its text and a picture, a few megabytes at most, and
the rest is files for other apps, such as a set of expression pictures, which
Your characters keeps with the card. It goes on as for a file.
SealedLore downloads it from that site, which sees
your address as a browser would; nothing else of yours is sent, and only over
https. A link the site turns down says why in the site's own words (some
cards on RisuRealm can't be downloaded, at their creator's choice).
**JanitorAI** lets no program download its characters (SillyTavern goes
through a copy on JannyAI, which turns programs away), and a site that answers
with a bot check is the same: download the card in a browser and import the
file.

### `{{user}}` and `{{char}}`

Cards and lorebooks write `{{user}}` for the person their character talks to,
and `{{char}}` for their character (and the older `<USER>` and `<BOT>`).
SealedLore keeps them as written, wherever they are (a card, a lorebook, the
world, the opening, the storyteller's notes), and puts the names in whenever
anything is sent to a model: a passage, a Question, the reads after it, the
pictures' prompts. Keywords are matched with the names in too, so a keyword
`{{user}}'s debt` finds a turn about Rowan's debt. A simple chat is sent as
written.

- **`{{user}}`** is the story's player, set on **Story → Setup… → About →
  {{user}} is**: the character you play in a story made from a card or a
  lorebook, else whoever you play when the story begins (begun with nobody,
  the first character you take up; a story from an older version, whoever
  you were playing when it was next opened). It stays them when
  you switch to play someone else: a card's "`{{char}}` owes `{{user}}`" goes
  on meaning the one they owe, not whoever you are playing now.
- **`{{char}}`** is the text's own character. A character's own card means
  them, and so does a lorebook entry that came with their card, whatever
  story they are in, beside whoever else. Anything else (the world, a
  lorebook file, the opening) means the story's own character, set on
  **Story → Setup… → About → {{char}} is**: the card a story was made from,
  or, for a world or narrator card, its name.

Saving a character back to their card keeps the placeholders where the card
had them.

## Starting from your own text

**Start from your own text** (on the start page, or File → New…) is the
quickest way into a story when you already know what you want: paste your
scenario as you would give it to a chat, with the world and its rules, who you
play, who else is there, and your first turn ("I move through the snow…").

1. **Sort it** sends the text, cut into paragraphs, to the authoring model
   (the **Sorted by** field; blank uses your story model). The model only says
   where each paragraph belongs. Your words are never rewritten.
2. The next page shows where each paragraph went: **The world**, a person's
   own card, **Your opening turn**, **Notes for the storyteller** (how to
   write: length, style), or **Left out** (a heading such as "THE RULES:").
   Change any that are wrong. A person's own history belongs on their card,
   where the others in the story don't simply know it: put in the world, it
   is known to everyone, and characters start quoting what nobody told them.
   **You play** chooses your character, **Add a person…** adds one the model
   missed, and the ticks say who is there when the story begins.
3. **Start** makes the story, told to you in the second person and the present
   tense, and opens it with your character held and your opening turn waiting
   in the box. Nothing is sent until you send it, and Story → Setup… changes
   anything first. The turn is kept until the story has been answered once: also
   when you close SealedLore, and in a copy or a backup of the story.

If the model can't sort the text, everything starts in the world for you to
place by hand. The call is counted in the story's cost under *Sorting a pasted
story*. Someone the text names who has nothing of their own and isn't there at
the start becomes one of the story's people (Cast board), not its cast.

## Drafting a story, and reviewing its settings

**Draft a story from an idea** (on the start page, or File → New…).
Describe the story you want: the setting,
who you'll play, the tone, and choose the **Person** and **Tense** it is told
in (or leave them to the premise), so the opening is written that way.

Choose how much it sets up with **World**, **People** and **About each**.
Each list says what it asks the model for:
- **World**: basic (a short world of 100 to 300 words, and at most four lore
  entries), standard (300 to 900 words, and 3 to 10 entries), or detailed
  (900 to 1,600 words, and 10 to 20 entries on the setting's places, peoples,
  organisations, history and customs);
- **People**: a handful (two or three main characters, and at most three
  others with a card), standard (two to six main characters, and a few
  others), or lots (five to eight main characters, and 10 to 20 others: the
  regulars, rivals, family and officials the story's places would have);
- **About each**: briefly (30 to 80 words about each character), standard (a
  fuller sheet), or in depth (250 to 500 words about each main character and
  120 to 250 about each of the others: how they look, their history, what
  they want and fear, their secrets and habits, how they stand with the
  others, and how they speak, with a line or two they might say).

Standard is the draft as it has always been. More takes longer to draft, and
every main character's card is sent with every turn: a large cast of long
cards may be sent condensed (see
[When the cast's cards don't fit](#when-the-casts-cards-dont-fit)).

The model drafts everything in one go:
- the world, and how much happens in it that you didn't start (its world
  activity: quiet, normal or eventful);
- a cast with sheets and skills, plus supporting cards (canon characters
  get a one-liner, since the model already knows them);
- lore entries;
- the opening and the starting scene: who is there as it begins, supporting
  characters included (anyone else, the opening places as it is written);
- the storyteller's notes: the truth behind whatever the draft sets up and
  leaves open, and what its central people want and hide, so a mystery has
  one answer however you come at it. They are written for the storyteller
  and kept from you (see "The storyteller's notes" under Setting up a story);
- the style, and the picture style when the premise says how the story
  should look;
- a plot, if you ask for one under **A plot** (see
  [A plot written by the model](#a-plot-written-by-the-model)).

**Asking for changes.** Once it is drafted, a dialog shows where each of
your own characters went (their card, pictures, and how many entries of their
lorebook are now the story's lore), notes on anything the draft left out or
changed, says whether it wrote notes for the
storyteller (never what they say), and lets you say what you'd like different
in your own words: "I like the world, but I'd prefer the characters were more
badass", or "I like the characters, but the world isn't hostile enough".
**Show the story as it is now** puts it beside your request. The model changes
just what you ask, and whatever must change with it for the story to hold
together (a harsher world can change the lore and the opening too); the rest
stays as it is, word for word, and the dialog says what it changed. It can
rewrite, add or take out characters and lore entries, change the world, the
opening and who is there at the start, the style, the title, how lively the
world is and the picture style. It is shown the storyteller's notes, and
writes them again when a change makes them untrue (someone they name is gone,
say); the dialog then says "The storyteller's notes were rewritten." and no
more. Ask again as often as you like: each request
builds on the last, and **Undo the last change** puts the story back as it
was before it (if you changed the story some other way meanwhile, it asks
first, since that goes too). The same dialog is **Story → Change the story with
the model…**, and **Ask for changes…** under a story that hasn't begun, for any
story until its first message; once it has begun, Review settings (below)
changes it instead.

**Go on to Setup…** opens it in Setup for you to read and change, the style
included, and Start asks who you're playing once you save; a plot asked for is
written between the two. Cancel keeps the draft without beginning it (Story →
Start story… when it's ready). Anything the draft got wrong that couldn't be
used (a made-up skill tier, a scene naming someone it has no card for) is
listed rather than guessed at, and a name any number of people could answer to
("the captain") is left off a character's other names.

**Story → Review settings with the model…** Say what isn't working, for
example "too much action, not enough dialogue". The model reviews the story's
settings (world, style, cast and supporting characters, lore, outcome mode,
world activity, the models and the budget, with your generation settings) and
the instructions the storyteller actually receives, all but the storyteller's
notes: it is told only that there are some, and can't change them. On a
character it can change anything their
card holds: a SillyTavern card's personality too, and **Always send the whole
card** when a condensed card has lost what the story needs of them (see
[When the cast's cards don't fit](#when-the-casts-cards-dont-fit)), and who
plays them: a main character's own model, and what that model is told. It
knows how the lore fires (SealedLore's rules or SillyTavern's), where each
entry came from and its own SillyTavern settings (second keywords, chance,
sticky, cooldown, delay, group, order), and may change any of them, the
story's SillyTavern settings, when characters on their own model answer, and
each job's own model for this story. It reads the public record those
characters are told, what the scene card says is still open, and the
suggestions the story has made that you haven't looked at, and names the
Settings that would help when they are off (Keep the prose fresh, Let the
storyteller make the next move when I wait). Asking for changes before the
story begins can change the lore's rules and settings too. When the
cause is the plot itself, it says so, and where it is changed: Story → Plot → Open in
the plot editor…, or Story → Plot → Write a plot with the model…. You choose
how many exchanges from the story it sees as examples, from none to all of
them: each is your turn and the reply to it. By default it sees the last
three. The dialog shows about how many tokens that is, and a review too big
for the model is refused before
anything is sent. It then proposes changes one setting at a time, each with
what it replaces and why. You tick the ones to apply; the story so far is never
touched. Anything settings can't fix is listed separately. That includes
requests that would break the two rules SealedLore never bends: the model never
writes your character, and nobody gets into a scene by a shortcut.

It may also propose changes to SealedLore's own texts for this story (see
"Changing the prompts" below): the storyteller's rules, its per-turn
instructions and the final reminder. These are about 5,000 tokens more on
each review. Tick **Let it change the side calls' prompts too** to offer it
the rest (the scene read, the plot, chapters and so on), about 10,000 more.
It may reword the texts that carry the two rules, never weaken them. A
proposal that leaves out a placeholder, or drops much of the text, starts
unticked with a warning.

Tick **Send the whole prompt the storyteller receives** to give the reviewer
everything the storyteller gets on its next turn, not just the system prompt.
That includes the chapter summaries, the recent story, and the per-turn
instructions at the end. What it finds wrong with SealedLore beyond this story
(a default that works against any story, behaviour no text controls) comes
back as **Findings about SealedLore itself**. **Copy
review** puts the whole review, findings included, on the clipboard as
Markdown, ready to report. **Story → Last review…** shows it again, and
**Undo review changes** puts the settings back.

The review also sees the storyteller's model and the Generation settings. It
gets the model's context size, output limit and price from your endpoint, so
it can suggest "temperature 1.8 is why replies wander; try 1.0", or a different
model when the complaint is about what the model can manage. Generation
settings are yours for every story, so those are shown as suggestions with no
box to tick: change them in Settings → Generation if you agree. A suggested model
has to be one your endpoint actually lists. A custom length is always proposed
as its wording, which selects Custom by itself. Changes that a hand-written
style block would ignore aren't offered.

Both work before the first turn too, but the quickest way to refine a draft
is to ask for changes (above): they are made at once, and can be undone. A
review proposes changes for you to tick, and is the one for a story under way.

Both use the **authoring model** (Settings → Models), which defaults to your
chat model, and so does a plot written by the model. These are occasional
calls the whole story rests on, so a stronger
model can be worth it here, such as Opus 5.5 (`anthropic/claude-opus-5.5`);
you can also change it in each dialog. The story is still played with your
chat model. Both calls count toward the story's cost. The Style page's
**Other notes** field is where plain-words style requests go ("let the
narration show what other characters are thinking").

In the terminal: `sealedlore generate "<premise>" [--model M]`, and `/review
<complaint>` in the chat, which prints the proposals; apply them in the app.

## Changing the prompts (advanced)

**File → Prompts (advanced)…** shows every instruction SealedLore sends to a
model and lets you change any of them: the storyteller's rules, what it is
told each turn (the scene's roster, the directives, the final REMEMBER line),
and every call made around it (the scene read, the plot's director and clock,
chapters and the ledger, lore choice, private scenes, simple chats, picture
prompts, drafting and the settings review). They are grouped, and the search
finds a text by its name, what it does, or its words.

- **For this story, or for every story.** An edit for one story is kept with
  it (and travels in its scenario file, Restart and Duplicate settings); an
  edit for every story is kept in your settings. A story's own edit wins.
  **Copy from another story…** takes another story's edits.
- **Placeholders** such as `{held}` are filled in by SealedLore: the text
  says what each stands for. Leaving one out is allowed, and the editor says
  what won't reach the model without it.
- **Reset to default** puts one text back, **Reset all…** every text edited
  in the scope you are looking at. The Default tab shows the original.
- **Export…** saves the edits in force for the scope you are looking at as a
  prompt set (a `.sealedlore-prompts.json` file), to share or to keep a way of
  playing beside another; for one story that is its own edits and those for
  every story it uses. **Import…** takes a set in, added to the edits there or
  in place of them, and nothing is kept until Save. **File → Import…** takes a
  prompt set too, and opens it here. A set from another version of SealedLore
  says how many of its texts this version doesn't have (kept, never sent) and
  marks ⚠ those whose default has changed since it was written.
- When a later version of SealedLore improves a default you have edited, your
  edit stays and is marked ⚠ so you can compare.

This can break a story. The rules stop the storyteller writing your
character, and the reads and the director depend on replies in the shape the
program reads; change those with care, and reset when something goes wrong.
A change to the rules sent at the top of every turn makes the next turn
re-read the whole prompt at full price, once.

## Perspective and supporting characters

**Style → Perspective** chooses how much the model shows. *Follow the whole
story* lets it cut away to other places and people, though nobody elsewhere
can perceive your scene except through a channel the story has set up. *Stay
with my character* shows only what your character perceives.

A story's characters are on its **cast board**, which takes the whole
window as Your characters does: **Cast board…** at the top of the People
page opens it (so does View → Cast board…), a click on someone's face there
opens it on their card, and **Back to the story** (or Esc) brings the story
back as it was. A line at its top says what it is: this story's characters,
their cards and pictures as this story has them. What you change there
stays in this story; **Save to Your characters…** beside it keeps any of
them in Your characters, for other stories and chats (see "Your
characters").

Down the left is **Everyone**, then the **main characters** and, below them,
the **supporting characters**, marked ✦ when the model drafted the card.
The two kinds differ in what the storyteller gets:

- A **main character**'s whole card goes to the storyteller on every turn,
  and the scene always says where they are. You can play a main character.
- A **supporting character**'s card goes to the storyteller only on turns
  that name them, or that find them in the scene, so that someone the story
  introduced keeps their name and manner once the prose about them is
  summarised. The storyteller always writes them, and you can't play them.

Every card says which kind it is in a box at its top, with **Make them a
supporting character** or **Make them a main character** to switch. Making
someone a main character changes what the storyteller's cached prompt holds,
so the next turn costs one cache miss. Choose one and the right side has two tabs:
**Card**, everything the storyteller is told of them (below), and
**Pictures**, their pictures as a sheet of looks and expressions (see "The
cast board" under The People page). **Everyone** shows each character's
pictures in a row; click one for their sheet. **Add** and **Remove** under
the list make a card and take one off. A character the plot brings in or
names can't be removed until the plot no longer does (change it with Story → Plot →
Open in the plot editor… first), nor the one you are playing while a private
scene is open. When turns are archived, or when you
press **Scan recent story** (under the list too), the model suggests named
characters who aren't on file yet:
- **Add as supporting** keeps them as supporting characters;
- **Add as main** makes them main characters;
- **Dismiss** stops the name being suggested again.

One scan suggests at most 50, and none is made while 500 suggestions are
waiting: add or dismiss some first.

**Fill with lore characters…** is for a story set in a world that already
exists: a book or series, a film, a game, a myth, a period of history. Name
the world and, if you like, the characters you want for sure, in plain words,
and the authoring model (Settings → Models) writes a card for each of them
and for the world's other main and recurring characters, fitted to the
story's World where it changes the original. The central figures become main
characters, everyone else supporting characters, all marked ✦. Change, move
or remove any of them like your own cards. Ask again to add people it missed:
it is told who is on file already, and never adds a name twice. Without
cards, a story in a known world tends to bring in its first few famous
characters and seldom the rest.

On the **Card** tab, a character's **portrait** is shown large at the left,
with their other pictures small under it and the card's fields to the
right. The portrait is simply their first picture: **Make portrait** under the
others puts another first. Under the portrait, **Draw a new portrait…** (from
words) and **Change this picture…** (sends this picture) have an image model
draw one; **More** holds the rest, grouped the same way: **Same prompt
again…** (from words), **In a scene…** and **A set of expressions…** (send
this picture), then **Labels…**, **Choose a file…** (one from your computer)
and **Remove** (see Pictures → Pictures for the cards). Click the portrait to
see it whole. Each
name in the list has its portrait beside it, small. A lore entry's first
picture is shown the same way on the Lore page.

![A character's card: the list of characters, each with a small portrait, and the selected character's portrait at the left with the buttons that draw or change it, and the fields of their card at the right](screenshots/cast-page.webp)

**Played by**, at the top of a main character's card in the box that says
they are a main character, decides who writes them:

- **You or the storyteller** (the default) — you can play them, and the
  storyteller writes them on the turns you play someone else.
- **Only you** — yours on every turn, not only while you play them: the
  storyteller is told never to write their words, thoughts or choices. For a
  group of characters you switch between.
- **Only the storyteller** — they are the storyteller's: it writes their
  speech, thoughts and choices in full, and they leave the *Speaking as* list.
  Use this when you hand a character over, including one you have been
  writing yourself: the roster tells the storyteller that it now writes them.
- **Their own model (a trial)** — another model plays them, as another
  player. Name it in the field under the choice, or press **Choose**: any
  model your endpoints offer, including a local or fine-tuned one on an
  endpoint of its own (`Endpoint::model`). They leave the *Playing* list while
  their model plays them. On NanoGPT, the route button beside the field (or
  **Choose**, which picks a model and its route together) chooses which host
  serves their model, as for any other model. A new story offers the same in
  its Start dialog, under **Played by their own model (a trial)**, so they
  play from the opening on; the guide's characters step and Setup's
  Characters tab show the card's Played by too.

A supporting character is always the storyteller's, so their card has no
**Played by**. Your characters' cards have it too, for the stories they join
as main characters, without the trial's choice: which model plays someone is
up to each story. A character saved to Your characters, joining another
story, or shared in a scenario file goes without the model that played them
(and its route and your notes for it); Restart, Duplicate and a story backup
keep it.

#### Characters played by their own model (a trial)

This is an experiment, and how well it plays isn't known yet. You send your
turn as usual. Then every character in the scene who is played by their own
model answers it, in their own words: what they say, and what they mean to do
next. Each has seen your turn, though not the others' answers, as another
player at the table would. The storyteller then gets your turn and every
character's answer, and writes what happens when all of it meets: an answer is
what that character means to do, not something that has happened, so the
storyteller decides how it turns out.

That is the default, and it plays better, but each turn waits a few seconds
for their answers before the storyteller starts. A story can have them answer
at the same time as you instead, with **They answer** under Story → Setup… →
About, shown once a character is played by their own model (the Start dialog
offers it too). Each of them then answers the passage
while you write your turn, without seeing it, so nobody waits; but their
answers run a step behind your turn, and the storyteller sometimes works in
one your turn has already answered or moved past (a question you just
answered, say).

They answer the turns you send in character. After a Direction or a
Narration, and for the story's opening, nobody is asked and nothing waits: a
Direction is to the storyteller alone and they never see it, and what you
narrate has already happened, so there is no moment before it for them to act
in. The storyteller writes that passage by itself, and they answer your next
turn in character, having read it. (Answering at the same time as you, they
answer every passage, the one a Direction or a Narration gets included.)

**Which model plays them.** Choose beside their model under Played by lists
the models measured best at it. Claude Opus 5.5 plays a character best, and is
the one model tried that doesn't make up what it said or did when a question
takes it for granted ("what did you tell her?" when nothing was said); passages
written from its answers came out best too. Kimi K3 comes next, GLM 5.3 close
behind it and quicker, and DeepSeek V4.1 Flash nearly as well as those at a
small part of the cost, and quickest of all. GLM 5.3 is told, at the end of
what it is asked, to go by the story alone when someone asks what it said or
did, which halved what it made up; the other models are asked as usual, since
the same sentence made some of them worse.

The storyteller is also
asked to put their words into the passage as dialogue, rather than report
them; with Claude Opus 5.5, which never needed it and wrote a little worse for
it, that request is left out (see "Models SealedLore recommends and adjusts for").

Each character's model is given their card (summary, description,
personality, voice and skills) and the story's setting. It also gets the
story as they saw it: the scenes they were in, the storyteller's passages,
and your turns without their out-of-character notes. Not their own earlier
answers: an answer is only what they meant to do, and the passages say what
came of it, so nothing they meant to do and never did, or made up, stays with
them as if it had happened. The most recent of it goes whole. What they saw
before that, they are given as their own memory of it: a few notes in their
own words for each older stretch, written by the summarisation model the first
time it is needed, and again for a stretch you edit or a branch that goes
another way. Notes of your own on how to play them go to their model too,
after their card. They are also told to say so when something comes up that
they don't remember, rather than make it up. A character's model never sees a
Direction, except the one the story opens with if they are there when it
starts, nor another character's answer or the storyteller's notes. A
character who isn't in the scene isn't asked. Nothing runs in a private
scene or a simple chat.

A passage that moves while they are in it (from the street into an office
they don't follow into, or one they walk into halfway, or a cutaway to
somewhere else) is read once by the scene model, which marks the paragraphs
each of them was there to see or hear; they are given only those. Where it
can't tell, or the read fails, they get the whole passage, as before; edit
the passage and it is read again.

**The public record.** A character who was away still hears the news. After
every passage a cheap model keeps a short record of what everyone where the
story is set knows by now: announcements, what a crowd saw, what the papers
printed, events too big to stay quiet, kept to how things stand now. Each
character played by their own model is given it before the story as they saw
it, so one who comes back after a week knows what the whole station heard
meanwhile. What was said in a room among a few people, or in confidence,
stays out of it: the keeper keeps notes of those for itself, so it knows to
leave them out when they come up again, and no character ever sees the
notes. It runs only while the story has a character played by their own
model, on the **Public record model** (Settings → Models; blank, the scene
model), and **Keep a public record for characters on their own models**
there turns it off. What their
model is sent… shows it as their model gets it.

**What their model is sent…**, under Played by on their card, shows their
model's next request as it stands, section by section. It also has your
**Notes for their model** (how to play them, beyond what the card says; the
storyteller never sees them) and **What they remember**, each memory note
yours to change. The rest is changed where it lives: their card on the Card
tab, the wording under File → Prompts (advanced)…, the story by editing it.

Their answers show under your turn, each with **Edit**: edit one and the
passage after it is written again from your version, as a new take, with the
one there now kept (‹ ›). Beside it, **Regenerate** asks that character's
model for the answer again, sent what it would be sent there (the story as
they saw it up to that point, your notes for their model, what they
remember); nobody else is asked, and the others' answers stay as they are. A
passage edited since they answered is read again first, as their round would
read it, for who saw which part of it and for the public record. Once the new
answer is in, you are asked whether to have the passage after it written again
from it (**Write it again**, a new take beside the one there now) or **Keep
the passage**. Stop, or a model that fails or gives no answer, leaves their
answer as it was, and the failure says why. On the People page their card is
marked MAIN · OWN MODEL. Their calls show under *Own-model characters* (and
their memories under *Own-model characters' memories*) in Story → Usage and
cost….

**Stop** while their answers are waited for skips them. Your turn stays sent:
the storyteller writes the passage without their answers (a second Stop stops
the passage, as ever), and **Regenerate** asks them again, so a model that
hangs can be got past. When they answer at the same time as you, Stop while
they answer keeps the passage, and any answer that had already come.

When they answer at the same time as you, the answers to the latest passage
are hidden under it until you send your turn, so you answer it as they did.
**Show** beside that line, or **View → Show the characters' answers**, shows
them anyway; **Hide** over them puts them away again. Once you've sent, they
show under their passage, each with
**Edit** and **Regenerate**. Edit an answer to the latest passage and the
storyteller gets your version with your next turn; edit an older one and the
passage that followed it is written again from your version. Regenerate one
the same way: the latest passage's new answer goes with your next turn, and
for an older one you are offered the passage that followed it written again
from the new answer. If you have since changed the story to have them answer
after your turn, and the turn that followed was answered that way, its
passage was written from those answers: an edit to the older answer is saved,
a regenerated one kept, and nothing is written again. The same when the turn
after an answer began a private scene: the scene's passage isn't written again
from here.

Take up one of them to play yourself and their answers stay under their
passages, but your turns are what they do now: the answer they gave the
latest passage isn't sent with your turn, and their model isn't asked for
their answer again while you play them.

### When the cast's cards don't fit

Every cast card is sent to the storyteller on every turn, so the cast has a
room of its own in the prompt: **Cast cards may take** (Settings → Context),
15% of the story's context budget by default (9,000 tokens of a 60,000
budget), or a fixed number of tokens if you choose. A card you write by hand
is usually a few hundred tokens; a character card imported from SillyTavern
or a card site is often a thousand or more, and its example messages count
too, so a few imported characters can fill the room.

While the cards fit, they all go whole. When they don't, the largest are sent
**condensed**: the authoring model (Settings → Models) writes the card again
in fewer words, keeping who they are, how they look, act and talk, their
history, the people in their life, what they can do, want and fear, and
their secrets, and leaving out instructions meant for another app. Only as
many cards are condensed as it takes, the largest first, and the cards of
characters the storyteller voices outright are kept whole longest. The
condensed cards are written in the background, a moment after the cast last
changed; until one is ready, its card is sent whole.

The cast board says when the cast is over its room, and which cards are
sent condensed. A character's card shows its **Condensed** text under its
other fields: edit it, and your words are sent instead (words you write there
while the model is still writing one are kept, and the model's are dropped;
words you write for a card whose condensed text couldn't be written take its
place, and the card stops saying so); **Write it again** has the
model write it afresh from the card as it is now. **Condense this card** writes
one for a card that has none, even while the cast fits, so you can read it or
edit it before it is needed. Change a card, and its old
condensed text is no longer sent until it is written again (or you edit it).
Tick **Always send the whole card** for a main character the storyteller
should always have in full: the others are condensed first, and the card has
no Condense button. If even condensed
the cast doesn't fit, the last cards go as their name, summary and voice
alone, and the board says so: give the cast more room, or move some of them to
supporting characters, whose cards are sent only when the story names them.

A supporting character's card goes with its description on the turns that
name them or find them present: whole when it is short (up to 150 words),
condensed to about 150 words when it is longer. Their **Condensed** text is
on their card as a cast member's is.

In a private scene the cast's room is its share of the private model's budget,
and nothing is condensed while the scene is open: cards are condensed for it
beforehand, as long as a private model is set up.

## The People page

A story opens on **People**, beside the story: who is in it,
by their faces. **Here now** has whoever the story has in the scene, large,
the character you play first (marked **You**); **Not here** and **Also in the
story** have the rest of the cast and the supporting characters, smaller,
with where they are when the story has said. Each card is a portrait, a name
and the first line of their summary. Click a card to open their card on
the cast board (see "Perspective and supporting characters"); right-click it
to draw a portrait, choose a picture of your own, play as that character,
or show them in another look (below). A card
with no portrait has **Draw a portrait…** and **Choose a picture…** on it.
**Cast board…** at the top of the page opens the cast board on everyone.

![The People page in The Silverwood: Cast board… at the top, where the story is and what is happening, then the ranger, the sellsword and the herbwife under Here now, by their portraits, and three villagers the story named under Also here, with no card yet](screenshots/people-page.webp)

Until the story has them, a panel at the top offers **Draw portraits…** for
everyone who has none (you see and can change every prompt first, as in
Story → Pictures and video → Draw pictures for the cards…) and a background
behind the story (**Draw a background…**, or **Choose a background…** from
your computer). Pictures need an image model: without one, **Set up pictures…**
opens Settings → Images. **Not now** puts the panel away
until you next open the story. Characters the plot hasn't brought in yet stay
off the page, as they do on the cast board until you tick **Show spoilers**
there.

Who is here is the scene's (below), so the faces show at a glance who the
storyteller thinks is in the room; **Correct the scene…** goes to the Scene
page to put it right.

**Looks.** A character can have several pictures: in normal clothes and in
armour, angry, laughing, in a fighting stance. Label each on their card on
the cast board (**More** → **Labels…** under the portrait, or **Labels…** on
one of the pictures below it) with its
**Look**, which lasts until the story changes it (normal clothes, combat
armour, injured), and its **Expression or pose**, which is the moment's
(angry, talking, in a fighting stance). Then right-click their card here,
**Show as**, and choose the one that fits: the card shows them that way from
that point in the story on. It follows the story as the scene does: a passage
you have written again keeps the look you chose at it, another branch or take
goes on with its own, and **Their portrait** puts the portrait back. In a private scene a look is chosen once the scene
has a message of its own, and counts only until the scene ends.

**Chosen as the story goes.** After each passage, the scene model chooses
which picture each character in it is shown with: their look lasts until the
story changes it (they put armour on, are hurt), and their expression or pose
follows the moment. It runs only for characters with more than one picture,
so a story that doesn't use looks makes no extra call; Settings → Models →
**Choose characters' looks after every passage** turns it off. The status bar
says when someone's look changed, and **Show as** puts anyone back as you
like. When none of their pictures fits well, it shows the nearest, and their
card's menu offers to draw the look that would ("Draw them as combat armour ·
grinning…"). In a private scene
the choice is made by the private model, or by Settings → Private → **Model
for looks** (a small one is quicker) when the scene could move to it. A
scene on a `TEE/` model always chooses with its own model, whatever is set
there: it is the one whose enclave was attested and whose replies are
checked.

**Drawing new looks.** **Change this picture…** on a character's picture
starts from its Look and Expression or pose: change either, and the new
picture is drawn from this one with that change (so it is the same face) and
labelled with them; **What else to change** adds anything more. **A set of
expressions…** (under the portrait) draws them with each expression you tick
(neutral, happy, sad, angry and so on, or your own), each from the same
picture, showing every prompt and the price of the whole set before anything
is sent. On the People page, right-click a character for **Draw another
look…** or **A set of expressions…** from the picture they are shown with
now. A picture of the story (Draw a picture…) is given each character's
current look first, so it draws them as they look now unless you ask
otherwise.

**As a visual novel.** Two switches under View, off unless you turn them on:
**Characters above the box you type in** shows who is in the scene now, large,
in the look each is shown with, between the story and the box you type in;
**Characters on each passage** puts small pictures over every passage of who
was there and how they looked then, so scrolling back shows it too. Both
take room (the second slows scrolling a little on a long story), and both
show on a paired phone as well.

To see it working, play Doomsville with both turned on: John and Jane come
happy, sad, angry and afraid, in combat armour and in indoor clothes, and the
people they meet have a few looks of their own.

**The cast board.** Beside each character's card on the cast board (see
"Perspective and supporting characters"), their **Pictures** tab keeps every
picture of them: **All their pictures, on the cast board** on a card's menu
here opens it on theirs. **Everyone**, first in the board's list, shows each
character with all their pictures; click one for their
sheet: their looks down the side, expressions across, each picture in its
place, the one the story shows now marked. In a story with a plot, **Show
spoilers** shows the characters it hasn't brought in yet too (it is the Plot
page's Show plot); their pictures can be drawn as well, and no model in the
story hears of them early.

![The cast board in Doomsville: the story's characters down the left, and John's Pictures tab, his winter coat, combat armour and indoor clothes down the side and expressions across, each empty place showing the words it would be drawn with, two gaps chosen in the armour row and, beside them, one the story asked for](screenshots/cast-board.webp)

An empty place shows a **+** and the words it would be drawn with. Every
picture on the sheet is drawn from one of theirs, so someone with no picture
yet has **Draw their portrait…** where the button to fill the gaps is. Choose the
ones you want (drag across them, Ctrl-click them, or click a row's or column's
heading) and draw them, or fill every gap at once: you see every prompt and the
price first, and each is drawn from the nearest picture of them, so the face
and clothes stay and only what differs changes. **Add a look…** adds a row
(combat armour, formal clothes, injured): choose its places and its first
picture is drawn at once, the rest from that picture once it is in, so they
all wear the same thing. **Add an expression…** adds a column, for one
character or for everyone.

Each row and column has a **heading**, which names it and labels its
pictures, and the **words it is drawn with**, which are what the image model
is asked for: "happy" is drawn as "a happy expression with a bright smile"
until you write your own, and one character's "happy" can be "happy but
reserved, a small smile and bright eyes". Hover over a heading to see its
words. Right-click a heading to fill its row or column, change its
**Heading and wording…** (a new heading relabels every picture in it), move
it, or remove it. Removing one that holds pictures asks first, then sets its
pictures aside (below): none is deleted. Pictures with an expression but no
look sit in a row **No look named**, and those with a look but no expression
in a column **No expression named**: right-click it and **Name this row…** or
**Name this column…** gives them one (a name the sheet has already puts them
in that row or column). A character whose pictures are all set aside has a
row **Their first look**: name it to start their first look. Rows and
columns stay where they are
whatever happens to their pictures; drag a heading, or use **Move up** and
**Move down** (**Move left** and **Move right** for a column), to put them in
another order.

Drag a picture to another place to relabel it. Under the sheet, the pictures
**set aside** have no labels: drag a picture there to take it off the sheet
while you decide where it goes, and drag one from there to a place to label
it. Drop pictures from your computer on a place to add them there, or on the
pictures set aside to add them unlabelled. Enter sees a picture whole (on a
gap, draws the ones chosen), Delete removes a picture, F2 changes its labels.
A look the story asked for is marked on its place ("Asked
for ×2"); one that fits no place is listed above the sheet, to draw as the
story put it or to add to the sheet. Right-click a picture to see it whole,
show them like that in the story, make it their portrait, change its labels,
change it or draw it again, or give it to someone else: **Copy to another
character…** puts the same picture, labels and all, on another character's
card too, and **Move to another character…** puts it there and takes it off
this one's (versions of one character can share the pictures that still fit
them; in Your characters a version is listed with its own name). **Back to
the story** (or Esc) puts the window back as it was.

**Keeping them for new stories.** Every picture, label and sheet goes with a
story wherever it goes: a scenario file (Story → Export → Scenario…), Restart,
Duplicate settings and a backup. For a story started from a sample or a plot
file, **Keep pictures for new stories…** on the board keeps everyone's
pictures for that template too, without changing it: the next time you start
it, the Start dialog offers to put them on its own characters of the same
names (ticked; untick it for the template as it comes). Keep them again to
replace them, or forget them from the same button. It keeps pictures only:
to keep the characters themselves, for any story, **Save to Your
characters…** beside it keeps the one shown, or everyone (see "Your
characters").

Pictures of other expressions can come with a character: a CHARX card's
expression pictures (kept with them in Your characters when the card is
imported; More → A story from their card's own scenario… asks whether the
story keeps them, and gives their size), or a SillyTavern expression pack, a
zip of pictures named by expression ("joy.png", "anger-2.png"), added with
**SillyTavern cards → Add expression pictures from a zip…** on the cast board.
Each is labelled by its name.

Someone the story has here who has no card (named in the opening or by a
passage, never given one) is listed under **Also here, with no card yet**,
with **Make a card**: as a supporting character, or in the cast so you can
play them. The card is written from what the story says of them (a short
call to the summarisation model; with nothing to go on it has their name
alone, for you to fill in) and opens on their card on the cast board, where
you can draw their portrait.

![The People page in Doomsville: Cast board… at the top, the player's character under Here now, and March, whom the story brought in, under Also here, with no card yet, with Make a card beside her name](screenshots/people-no-card.png)

## The scene, and who can walk into it

The **Scene** tab holds where the story is — location, time, what's going on —
and who is in it. Presence is an arrival rule, not a fence: someone not in the
scene **can** come into it, and the model is told to show them arriving, with a
reason and a way in. What it may not do is have them already be there, overhear
or answer the scene from outside it (no listening in on the comms), or act on
something they had no way of learning.

Afterwards, what happened is part of the world. Public things spread on their
own — a fight in a bar, a ship coming in, a death on the promenade reaches
people who would care, as fast as that world carries news. Private things stay
private until someone tells, someone who was there passes it on, or the
aftermath makes it plain.

**The scene keeps itself.** After each passage a small, cheap model reads what
it changed: who came in and how, who left, whether the scene moved, and
whether it is private. The Scene page follows, and says what changed — "Changed
by the story at passage 213: +Hollis (came in from the constable's office),
−Ruiz (left for the clinic)" — with an **Undo**. Anything you change yourself
wins, and the next read starts from your version. It stands at that passage
from then on: have the passage written again and the new take isn't read over
your correction; press **Continue** and only the new part is read. The roster covers everyone
with a name, not just your cast: your cast first (the one you are playing is
marked "you"), then the supporting characters, each ticked when they are
here, then **Also here** for the story's own people who have no card. The
read gets things wrong at times, which is why the People page beside the
story shows who is here by their faces: a glance after each passage shows
who the storyteller thinks is in the room, and a tick on the Scene page fixes
it.

The read also keeps what is **still open**: what someone in the story is
counting on beyond the moment, such as a promise made, an appointment set or
something owed ("Elena will look at John's arm in the morning"). The Scene
page lists it under **Still open**, one to a line, at most four. It stays
from scene to scene, where the situation is written afresh, until a passage
settles it or makes it moot, and the storyteller is shown it each turn, so a
promise is still there to be kept, or broken, when the story next has room.
Change or remove a line whenever the read has it wrong.

The same read catches the shortcuts. If a passage has someone simply already
there, listening in from outside, or acting on something they couldn't know,
the status bar names it once, quoting the sentence, and the sentence stays
with the passage as evidence for a settings review.

Choose the model for this in **Settings → Models → Scene model**; it is one
extra call per passage, on your story model if nothing smaller is set. It is
one short call per passage, so a small fast model is right; blank uses the
summarisation model. Untick **Keep the scene up to date after every passage**
to keep the roster by hand instead, as before.

The scene is saved with each passage, so switching to another take or branch,
taking a turn back, or deleting messages puts the roster back to what it was
at that point. If the character you are playing isn't in the scene there
(on another branch the story left them elsewhere), a banner above the story
says so, and nothing changes on its own: **Put … back in the scene** moves
the scene to them, as choosing them under *Playing* does (choosing the one
already shown counts too), and **Leave it** keeps the scene as it stands.
The one you are playing can't be unticked on the Scene page: the scene is
wherever they are. Choose someone else under *Playing* first.

The scene's **Time** is your starting time: it goes into the opening, and from
then on the story's own prose says what time it is. In a story with a plot the
plot's clock keeps the time instead, and each chapter summary is headed with
the story days it covers ("Chapter 4 · days 12–15"; Settings → Context can
turn that off). The field is shown only where it is used.

**Who knows what.** Each scene records who can know what happens in it:
everyone, in time, or only those present. When a scene ends,
where it was, who was there, and what it amounted to go into **Recent scenes**,
which the model sees, so a private conversation stays with the people who were
in the room. Taking up a character who is somewhere else moves the scene to
them rather than pulling them into the current one.

**Update from the story** still reads the recent passages afresh and proposes
all the fields for you to approve, for when the card has drifted.

**Story → Setup… → About → World** sets how much happens that you didn't start:

| | |
|---|---|
| Quiet | the world answers you but rarely intrudes |
| Normal (default) | people pursue their own aims, anyone with a stake acts on it, earlier choices catch up |
| Eventful | most passages bring something: an arrival, news, a complication |

## Branches, takes and export

![The Branches diagram: Main running down the page, and the branch called The barn leaving it at message 5, each with its length and the opening words of its first message](screenshots/story-map.png)

Every Regenerate keeps the old take: `‹ 2 / 3 ›` on a passage switches
between takes, in place. A take is another version of that one passage, so the
story after it stays where it is, whichever take is showing (if a chapter
summary covers it, the summary is marked out of date). The **⋯** menu on a
message offers **Regenerate this passage** (any passage, not just the latest).

**⋯ → Regenerate with a note…** is Regenerate with a few words from you on
what the new take should do differently: "she should refuse this time", "less
description, more of what he says". It opens a small box to write them in.
The note goes to the storyteller with that one take, as an instruction no
character hears, after your turn as you sent it; the take being replaced is
not shown to it. The note is kept with the take it made, shown under it, and
is never sent again: a plain Regenerate afterwards goes without it, and so
does every later turn. (An OOC note on the turn itself is different: it stays
with the turn and is part of the story from then on.) Length and Outcome apply
as for Regenerate. A simple chat's replies have it too, and in a
private scene the note goes to the scene's own model and nowhere else.

**⋯ → Change this passage…** is for a passage that is nearly right. Say what
should change ("it was raining", "she calls him by his first name", "cut the
last paragraph") and the storyteller writes the passage again with that
changed, keeping the rest in the same words wherever it can. Where Regenerate
with a note asks for a fresh take, this one starts from the passage you have.
The result is a new take in the passage's place, exactly as Regenerate makes
one: the passage as it was is kept (`‹ ›` goes back to it), on an older
passage the story after it stays, and on the latest one the scene and the
plot are read again. Under the new take is the change you asked for, which is
never sent again. It is offered on any passage written in answer to a turn
of yours (**Edit** is the way to correct anything else by hand), and in a
simple chat as **⋯ → Change this reply…**. A change you stop partway, or one
that comes back empty, keeps nothing: the passage stays as it was and the
status bar says so. In a private scene only the scene's own passages can be
changed, by the scene's own model.

**Continue**, beside Regenerate in the bottom bar (and **⋯ → Continue this
passage** on the latest passage), writes more of the latest passage into it,
carried on from where it stops: the way on when a passage ends too soon, or
was cut off at the length limit mid-sentence. The **Length** control says how
much is added, and nothing else about the turn changes, so Regenerate still
gives another take of the turn as you sent it. The storyteller is shown
where the passage stops and asked to pick up exactly there; if it writes the
passage out again before going on, the repeat is left out and the status bar
says so. After a passage that came to its end, the new text starts a new
paragraph; after one stopped or cut off mid-sentence, it goes on in the same
line. Continued again, only the part added last time is new to the model:
the rest of the passage is read from the cache, on an endpoint that caches
prompts. Once the new text is in, the scene and the plot are read again over
the whole passage (the scene over the new part alone where you had corrected
it yourself, so your correction stays). In a simple chat it is **⋯ → Continue this reply**. In a
private scene only the scene's own passages can be continued, and only by
the scene's own model: one written before it is the story model's, and a
scene kept on disk, reopened with no private model set up, can't be
continued until one is (Settings → Private). A paired phone has Continue too.

**Suggest…**, under **More** in the bottom bar, is for when you don't know
what your character should do next. It asks the storyteller for three things
they might do or say, different in kind (one that speaks, one that acts, one
that holds back or changes the subject), each a sentence or two in the voice
of your own recent turns and using only what your character knows. They come
up in a menu at the button: pick one and its words go into the box you write
in, for you to change and send as your own turn; press Esc and none is taken.
Nothing is ever sent for you, and nothing of what was offered enters the
story or is shown to the storyteller again. If the box already holds
something you wrote, you are asked before it is replaced. The storyteller
still never writes your character inside the story: these are offers made to
you, outside it. It needs a character under **Playing**, costs one call (the
story's own model, counted under Story → Usage and cost… as Turn
suggestions), and Stop ends it. A simple chat has it too, for what you might
write next. In a private scene the scene's own model is asked.

**Offer choices after each passage** (Story → Setup… → About, off unless
you tick it) does the same every turn, by itself: once a passage is in, three
things your character might do next appear over the box, each a line to
click. A click puts it in the box, as a suggestion from **Suggest…** does, for
you to change and send; clicking another replaces it. They are fetched in the
background, so you can start typing at once (a turn sent before they come
waits a moment for them), and they go when you send, and when a private
scene ends (what its model offered goes with the scene). It is one more short
call a turn on the story's model, counted as Turn suggestions; if it fails,
the status bar says so and nothing else changes. Made for players who write a
word or two a turn: about half of the scenario players in the published chat
logs we looked at asked the model to give them options.

A **branch** is a line of the story you split off on purpose. **Edit** on a
message corrects it in place (a typo, a name); on a turn of yours the editor
carries its OOC note under the text, to change or clear; **⋯ → New branch
from here…**, on any message, opens the same editor with a name field beside
**Save as a new branch**: saving starts a new branch from that message,
rewritten or as it is, note and all. A turn of yours is answered at once on
the new branch; a passage is your own prose and waits for your next turn. The
branch goes on from the scene and the plot as they stood at that passage, and
if you changed its words it is read just before that turn is answered. The
story as it was is kept, under its own name: the first line is **Main**, and a
new branch is called what you type, or "Branch 2", "Branch 3"… if you leave
the name blank (a name another branch already has gets a number). Rename any
of them later. The **Branch** button above the
transcript always says which branch you are reading, and its menu lists them
all (where each starts and how long it is; hover one for how it begins),
switches between them, and
renames or deletes the one you are on (Main can't be deleted; pictures are
kept). The first message of a branch says "Branch … starts here". Regenerating
never makes a branch.

**Branches**, beside the Branch button, shows every branch of the story on one
diagram in place of the transcript, running top to bottom: a lane per branch
down the message numbers, each leaving the lane it split from where it split,
with its name, length and the opening words of the message it began with.
Summarised chapters are shaded, and a dot marks where you are. Hovering shows
a card with the branch, how it begins and ends, and the message under the
pointer; it stays while you read it. Click a lane or its name to move to that
branch (the diagram stays, with it highlighted); double-click to open the story
there; right-click to rename or delete it. Scroll or drag to move; **−**,
**+** and **Fit** (or the - and + keys, or Ctrl+wheel) zoom along the
timeline. Esc or **Back to the story** returns.

On your own turns the ⋯ menu also offers **Take back this turn**, which
returns the text and its settings to the composer and removes the turn and
everything after it — for when you want to reword what you wrote, or change a
setting, and send it again. Taken back, the first turn of a branch leaves the
branch's name for the turn you send in its place (the branch bar says so).
Double-clicking a chapter in **Story so far** jumps to it.

**Story → Export → Story backup…** writes everything (every branch, summaries,
questions, reviews, pictures and the API log) to one file; **File → Import…**
restores it. In the app one import takes every kind of file and does the
right thing with it: a scenario or plot file always becomes a new story ready
to start, and a backup comes back exactly as it was exported, messages and
all. **Story → Export → Markdown (this branch)…** and **Story → Export →
Current chapter as Markdown…** write the prose, without directions, OOC notes
or reasoning. In the terminal: `sealedlore export <id> <file> [--markdown]`,
`sealedlore import <backup>` and `sealedlore scenario import <scenario.json>`
(the terminal keeps the two apart, and has no plot-file import). The
terminal's two imports leave out any picture whose hidden data they can't
remove (a GIF, BMP or TIFF, say), or that has more than 32 million pixels,
naming each: import the file in the app to keep such a picture, which draws
it again, smaller or without the hidden data, where it can. In the app, a picture nothing can clean is left out too, and the import
says how many were.

**Notices.** A notice in the status bar covers the controls on its left
(the model, its route, the budget) for a few seconds. Click it to dismiss it
at once.

**Costs.** Each passage shows its tokens, cache use and cost; the status bar
shows the session and whole-story spend; click it, or choose **Story → Usage
and cost…**, for the breakdown. Where the endpoint doesn't report a call's
cost (NanoGPT often doesn't), it's estimated from the model's listed prices
and marked `~`.

## Outcomes and dice

**Story → Setup… → About → Outcomes** sets how the result of your character's
actions is decided; **Outcome**, under **More** in the bottom bar, sets it for
your turns from then on, until you change it again.

| Mode | What happens |
|---|---|
| Fiat | What you attempt succeeds exactly as written, with no added catch |
| Plausible | An implausible result may be scaled down, never to failure |
| Contested | The model judges, weighing your character's competence |
| Dice | The app rolls d100; the model narrates the result it's given |

In Dice mode, **Roll** picks which of your character's skills applies and how
hard the attempt is. Skills and tiers (none → legendary) are set in the Cast
tab, or drafted from the character's description with **Suggest skills**. The
roll shows in the passage header (🎲 38 / 45 · success);
View → Show dice rolls hides it. Regenerate keeps the roll; **Reroll the dice**
in the passage's ⋯ menu rolls again. Only your character acting is rolled,
never Direction or Narration.

In the terminal: `/mode dice`, `/dice <skill|general> <difficulty>`, `/reroll`.

## Response length and style

The **Style** tab sets the story's default response length and the rest of
the style block (person, tense, prose density, pacing, content limits, phrases
to avoid), with a live preview you can hand-edit. **Person and tense are fixed
once the story has begun**: a switch would leave the story so far in the old
voice, so they are shown greyed for reference, and Story → Restart as new
playthrough… or Duplicate settings tells the story another way. One not set
when the story began can be set once. The rest can change at any time. Person
and tense are also restated on the last line the storyteller reads, which is
what makes it keep them.

**A new story is told to you, as it happens**: the second person and the
present tense ("you step inside, and everyone turns"). That is what a story
starts with when you write it from scratch, draft it from an idea, or make it
from a sample or another plot file, a character card or a lorebook. Any other
choice is yours before the story begins, on Setup's Style tab: the first or
third person, the past tense, or *not set*, which leaves it to the storyteller
(most models then write a novel in the third person, seen from the other
characters' side). A restart, a copy and an imported scenario keep what the
story they come from had.

**Tone** sets how dark the story may go, in a section of its own that the
storyteller reads with its rules:

- *Model default* (a new story's own, and every story made before Tone
  existed): nothing is said, and the story goes as dark as the storyteller's
  model takes it.
- *Gritty and realistic*: nothing is shied away from; people are hurt, sicken
  and die as they would in the story's world.
- *Light-hearted*: real stakes, but defeats are setbacks rather than
  tragedies, injuries mend, and there is room for humour and warmth.

Both of the last two ask the storyteller never to moralize about the story's
themes. Tone is offered in the guide's last step too, can change at any time,
and a plot file can name it (`tone: gritty` or `light`; leave it out for the
model default). **Content rating**, below it, stays your own words.

The **Length** control in
the bottom bar overrides it from here on: your choice stays until you change it
back, and the story's own setting is the first entry, marked *(story default)*.
**Outcome** works the same way. Regenerate uses whatever the two are set to
now, so you can ask for a longer passage and press **Regenerate** to get one,
or press **Continue** to add that much to the passage you have.

| Preset | Target |
|---|---|
| Match my turn | scales with what you write; a simple action gets under ~60 words, never more than ~250 |
| Brief | 1–3 sentences, ~20–60 words |
| Standard | about a paragraph, ~60–150 words |
| Two paragraphs (a new story's own) | an answer and something new each time, ~120–180 words |
| Descriptive | 2–4 paragraphs, ~150–300 words |
| Literary | several paragraphs, ~300–600 words |
| Custom | your own wording |

A story made before Two paragraphs was the default keeps the length it had.
Each passage's header shows its word count, so you can see whether a preset
is doing what you want.

In the bottom bar, **Speaking as** chooses where your text lands: a character
(their words and actions), *Narration* (story prose in the fiction, not tied
to anyone), or *Direction* (instructions to the model, outside the fiction).
**OOC** attaches a direction to an otherwise in-character turn. Enter sends;
Shift+Enter starts a new line.

*Question* asks the model something out of character ("why did nobody
react?") and gets a plain answer rather than more story. It appears in the
transcript as a question and is never sent as part of the story. Ask about
something long past ("what did Marcus promise Elena?") and the chapters that a
merged part stands for are searched too, so detail the merge condensed away
can still be answered (see [Parts](#the-context-budget-and-archiving)). In a
story with a plot, a Question is told the plot's events your character knows
of, as a turn is, and never one they don't.

Every message's ⋯ menu has **Delete from here…**, which removes it and
everything after it, after confirming. Deleting a reply leaves your turn in
place, so Regenerate can take another run at it. Deleting the first message of
a branch deletes the branch, and the story goes to the end of the line it
split from.

## Lore retrieval

A small lorebook (up to a tenth of the context budget) is sent whole with
every turn, cached, and nothing is selected. Past that size, entries marked
**Always include** stay and the rest are chosen per turn. **Settings → Lore
→ Large lorebooks** picks how: **Model picks after each passage** (default)
has the lore model choose, plus whatever your own turn names; **Jev before
each turn** asks NanoGPT's decision model just before the turn;
**Similarity and keywords** uses embeddings and keywords alone.

Embeddings are off by default. Turn them on under Settings → Lore
(**Retrieve lore semantically**) and choose what makes them with **Made by**:

- **This computer (built in)**: bge-m3, the model lore and recall are tuned
  on, run on your own computer. **Download…** fetches it once (586 MB, from
  Hugging Face, checked against its known checksum before it is kept);
  **Remove** takes it off again. Nothing you write is sent anywhere to embed
  it. The first use loads it (about 0.6 GB of memory); a turn then takes a
  few hundredths of a second, and a lorebook of 100 entries about 15 seconds
  the first time (each entry is embedded once). In our tests it retrieved
  lore as well as NanoGPT's bge-m3. Until it is downloaded, lore is matched
  by keywords.
- **An embeddings endpoint**: any OpenAI-compatible `/embeddings`. Leave the
  base URL and key blank to reuse the chat endpoint's (the chat key is only
  reused for the chat endpoint's own host, never sent to a different
  server). The default model is `BAAI/bge-m3` (1024 dimensions, 8k context,
  no prefixes needed). For a server on your own computer (Ollama, LM Studio,
  llama.cpp, LocalAI, Text Embeddings Inference or vLLM), **Find a server on
  this computer** asks each at its usual address for its models and fills in
  the first that embeds (`ollama pull bge-m3` gets bge-m3 for Ollama).

Vectors are kept per model, so changing what makes them embeds each entry
again, once.

Each turn, the entries are ranked by how well they match what you just
wrote: how close each is in meaning (with embeddings on), and which of your
words appear anywhere in its title, keywords or text, endings aside, so
"without chanting" finds an entry about chantless casting though it names no
keyword. The five best go (**Entries per turn**, under Retrieval (advanced)
in Settings → Lore), along with any entry whose keyword your turn names. A
turn of a word or two ("I nod.") is matched together with the message before
it. The Lore page lists the matches sent, in order, and the next few, which a
higher number would send too.

Similarity scores are not comparable between models, so the threshold needs
tuning: the Lore page shows the score on every hit and on the near-misses that
fell just under it. An entry below the threshold can still match by its
words. With embeddings off or the endpoint failing, the ranking goes by the
words alone and the status bar says so.

The lore chosen for a turn has room for a tenth of the story's context budget
(6,000 tokens of a 60,000 budget) by default; **Chosen lore may take**, under
Retrieval (advanced) in Settings → Lore, sets another share, or a fixed number
of tokens. The best-chosen entries go first, each whole while it fits and takes
no more than half the room; an entry too long for what is left goes in part:
its opening, and the parts of it that the turn and the story just before it
are about, with "[…]" where the rest was left out. The Lore page says which
went in part, and how much of each. Only an entry with too little room left
to say anything useful is left out, and it is listed there too.

Keywords are matched against your own turn. When your turn names no entry,
the last exchange (your previous turn and the passage that answered it) is
searched too, then the last two, then the last three; the Lore page says how
far back they reached. Your turn is the better guide: the story's own prose
names its everyday people and places on every turn, and matching it all
brought in far more than the scene needed.

### Lore fired exactly as SillyTavern fires it

A lorebook made for SillyTavern is tuned to SillyTavern's own rules: which
entries fire on which messages, for how long, and how many at once. On the
**Lore** page, **Lore fires by** chooses how this story's entries are sent
each turn: **SealedLore's rules** (the default for a story you write; as
Settings → Lore says) or **SillyTavern's rules** (the default for a story
made from a lorebook or a card with one). Under SealedLore's rules, a line
under it says how many entries carry SillyTavern settings those rules leave
unused; its tooltip says what the rules chosen do. Fired SillyTavern's way,
each turn's entries come from SillyTavern 1.19's own rules and each entry's
own settings, as the lorebook brought them:

- keys and secondary keys (with their logic: and any, not all, not any, and
  all), keys written /like this/ as patterns, case and whole words;
- the scan depth (how many of the latest messages are searched, each as
  "name: text"), an entry's own scan depth, and minimum activations reaching
  further back;
- constant entries, @@activate and @@dont_activate;
- recursion (an entry's text firing others), with its exclude, prevent and
  delay-until-recursion settings, and the most recursion steps;
- inclusion groups (a sticky member first; the best match with group
  scoring; one marked to win; else a weighted roll);
- probability, sticky, cooldown and delay, counted in messages as
  SillyTavern counts them;
- triggers (a Regenerate counts as a swipe and a regenerate, Continue as a
  continue), and a character filter, read against who is in the scene;
- the budget: a share of the story's context, with its cap.

**SillyTavern settings…** beside it sets SillyTavern's World Info settings
for this story (scan depth, budget, recursion, minimum activations, case,
whole words, group scoring, names): a lorebook doesn't carry them, so they
start at SillyTavern's defaults. Set them as you have them in SillyTavern.

A lorebook's patterns are someone else's, and a careless or hostile one can
take minutes on the wrong text, so each is read before it is run. A pattern
that repeats something which itself repeats or has alternatives (`/(\w+\s?)+/`,
`/(dragon|wyrm)+/`), with more than three open-ended repeats, or written in
JavaScript's own syntax that Python has no word for (`\p{L}`), is never run.
Every other pattern reads only the newest part of what is scanned: as much
as one search could get through in about a second on text made to be slow
for it. For a plain pattern (`/wol(f|ves)/`) and one whose repeat ends it
(`/drag\w*/`) that is the newest 500,000 characters, more than a story
scans. One with an open-ended repeat that has something after it
(`/dragon.*fire/`) reads at most 8,000 characters, 750 with two such
repeats, 150 with three, and a repeat inside a look-ahead counts as one with
something after it. The more a pattern can try at each place, the less it
reads: many alternatives, a long stretch after an open-ended repeat, or
counts inside counts that come to thousands (`/(?:\w{1,10} ){0,2}farmhouse/`
still reads more than a story scans; `/(?:(?:\w{16}){16}){16}!/` reads
19,000 characters). One that could read fewer than a hundred characters is
never run. The Lore page says so beside any entry this kept from firing.

Where the entries go is SealedLore's, so caching keeps working: a constant
entry nothing can stop (no chance, timing, group, trigger or filter) is sent
with the world, cached; every other entry that fires goes with the turn, in
SillyTavern's order. A constant entry still counts in the firing as it does
in SillyTavern: what it says can fire other entries, and it counts toward
minimum activations. It stands outside the budget, the one way these rules
differ from SillyTavern's own: SillyTavern leaves out a constant its budget
can't hold, SealedLore sends every one, so the budget is for the entries that
fire. In a private scene the budget is a share of the private model's context.
Positions, depths and outlets aren't used. The Lore page
shows why each entry fired and why each other didn't ("on cooldown", "its
40% chance didn't come up", "its group “x”: y won", "over the lore budget").
Timed effects follow the story's branches: each of your turns keeps what
fired then, so a branch, a take or a turn taken back has its own. Entries
written here fire by their keywords, as a new SillyTavern entry would.
Changing the choice changes what is cached with the world, so the next turn
writes the cache afresh. Entries brought in before this version keep only
their keywords: bring the lorebook in again to fire it with all its settings.

### Always-on entries and the lore budget

Always-on entries are sent with every turn, cached with the world. A
lorebook made for SillyTavern can carry a great many of them (a character
card's can run to tens of thousands of tokens), and they then take a large
part of every prompt before the story says a word. The lore budget they are
held to is the story's own: SillyTavern's budget under SillyTavern's rules, the
room for chosen lore (Settings → Lore) under SealedLore's, and in a private
scene a share of the private model's context.

When the always-on entries are more than that, the **Lore** page says so above
the list, and the status bar says it once when the story opens.
**Always-on entries…** beside the rules lists every always-on entry with its
size, and what it would come to:

- Untick an entry to make it optional: it is then sent when its keywords come
  up, as any other entry is, whether SillyTavern's constant setting or an
  `@@activate` line made it always on. One with no keywords would never be
  sent, and the list says so (under SillyTavern's rules an entry's patterns
  count: one keyed only by them is sent when one matches).
- **Write condensed versions…** has the authoring model write a shorter
  version of each long always-on entry still ticked, one call an entry. A
  condensed version is kept beside its entry and never changes it.
- With **Use the condensed versions when the always-on entries are more than
  the lore budget** ticked (the default), the condensed versions of as few
  entries as are needed go in their entries' place, the least important
  first: the lowest order under SillyTavern's rules, the lowest priority
  under SealedLore's, and among equals the lowest in the list. The rest are
  sent whole. Within the budget, every entry is sent whole.

What a condensed version leaves out isn't lost. Each turn, the full text of
every entry sent condensed is ranked against what you wrote, part by part (its
paragraphs), with the rest of the lore, and the parts among the turn's three
best matches go with that turn, under the entry's title marked "(from the full
entry)", while the condensed version stays with the world. The Lore page's
report lists them as **from the full entry**, with how many parts came and
where they ranked. Claude storytellers aren't sent them: in blind comparisons
Claude wrote no better with them (and on Sonnet each turn cost about a third
more), where GLM 5.3 wrote clearly better, so every other storyteller is. With
embeddings (Settings → Lore) the parts are ranked by meaning as well as words;
their vectors are made ahead, in the background, after a story opens, after
its always-on entries change and after each passage, so no turn waits for
them. A turn that comes before they are made ranks the parts by words alone,
and the report says "ranked by words: the parts' vectors are being made"; the
lore the turn chooses is chosen by keywords alone while its own vectors are
being made. A text the embeddings endpoint refuses (one longer than it takes)
is ranked by words alone and the report names it; it is asked for again once
its text or the embeddings model changes. The full text of an entry sent
condensed isn't embedded: its parts are ranked instead.
Nothing is made for a private scene or a chat.

An entry's own page shows its condensed version under **Condensed**, to read
or change in your own words, with **Write a condensed version** (or **Write
it again**). Once the entry's text changes, its condensed version is out of
date and never sent until it is written again. Nothing condensed is ever
written for an entry no model may see: one the plot hides, or one held back
until you mention it. A lorebook small enough to be sent whole is never
condensed.

A lorebook kept in Lorebooks can be condensed too: **More**, **Condense the
always-on entries…**. Its condensed versions are kept beside the lorebook,
never in it, so it is exported exactly as it came. A story made from it has
both and starts with the whole texts, using the condensed versions only when
its always-on entries are too much. A story's lore kept in Lorebooks takes
its condensed versions along.

### Lore that hasn't happened yet

The storyteller takes every entry it is sent as already true. An entry about
something still to come (an arrival planned for later, a secret that comes
out near the end, an event you have in mind) tends to happen early. Leave
such things out of the lorebook, write them as the plan they are ("Planned:
…"), or tick **Hold back until I mention it** on the entry. A held-back entry
reaches no model until one of your own turns or Directions names it, by its
title or one of its keywords; from then on it is ordinary lore. The Lore page
marks it "held back" or "mentioned".

- It is decided per branch: on a branch that starts before your mention, the
  entry is held back again.
- The storyteller naming it doesn't count, and neither does a message in a
  private scene.
- Revealing a small lorebook's entry changes the part of the prompt that is
  cached, so that one turn costs a fresh cache write.
- A story made from a premise may hold back entries of its own, and the
  settings review can suggest holding one back when a passage brings it in
  too early.

### Suggestions from the story

As the story is archived into chapters, the summarisation model also reads
each stretch for what the lore and the cards should take in before that prose
is gone:

- **a new lore entry**, for a place, thing, group, custom or fact the story
  has made part of its world;
- **a change to an entry** the story has made untrue (a place destroyed, a
  leader replaced), with the entry's whole new text;
- **an addition to a character's card**, for a lasting change (an injury
  that stays, a new allegiance, something gained or lost).

Nothing changes on its own. **Story → Suggestions from the story…** (with
how many are waiting) lists them, each with what in the story it rests on.
Change anything before you apply it; **Not this** turns one down for good. A
change to an entry shows the entry as it stands beside the new text, and
says so when the new text keeps less than half of it. **Look over the recent
story** asks for suggestions from the passages still in the window, without
waiting for an archive. It is one more call to the summarisation model each
time the story archives; turn it off with **Settings → Lore → Suggest lore and
card changes from the story**. It never reads a private scene or a chat, and
is never shown a character or entry the plot keeps hidden, nor lore held back
until you mention it. In our tests about three suggestions in four were worth
applying as they stood; the rest are easy to turn down.

## Pictures

![The picture dialog: a direction, the picture's style, the prompt the story's model wrote from it, the herbwife's and the ranger's portraits as the reference pictures, numbered, and the model, size and price, with Generate](screenshots/picture-dialog.png)

**Story → Pictures and video → Draw a picture…** (Ctrl+Shift+I), the
**Picture…** button beside the
composer, or **Illustrate this passage…** in a passage's ⋯ menu asks the
story's model to write an image prompt from where the story is, choosing
among the reference pictures on cast sheets and lore entries. **Add…** under
the pictures also takes any picture from disk (a place, an object, a pose that
belongs to no card); it is copied into the story, its hidden data removed,
and offered from then on. **Prompt written
by** in the dialog picks another model for that (blank is the story model;
your choice is kept, and is the same setting as Settings → Models → Image
prompt writer, or the story's own writer if it has one). The story model reads
the story from its cache; another model
reads it at full price. The dialog shows the
whole request — model, size, count, listed price, the pictures in order, and
the prompt, which you can edit — and nothing is sent until you press
Generate. The picture is drawn in the background while you play on and lands
after its passage and in the **Media** tab. If the service answers with more
pictures than were asked for, all of them are kept, since they are paid for;
only past 32 in one reply are the rest left out, and the status bar says how
many. Some models take minutes; the app
waits up to 20 minutes, and **Stop** beside it stops waiting at any time. A
picture that fails or doesn't come back in time is marked where it would have
appeared, with **Retry** (the same request again, on the picture endpoint
Settings has now: change the endpoint there first if you like), **Edit…**
(the picture dialog with the request filled in, to change the prompt, model or
pictures) and **Dismiss**. A picture that timed out may still have been made
and charged for by the service, so look in your account there before you
retry. One the service had made, but whose download failed for two minutes,
says so: **Retry** then fetches that one, and nothing is drawn or charged
again (for a card's picture or a background, the app asks). A picture can be
set as the transcript's background (from its ⋯ menu, or any picture file with
View → Background picture…). Pictures are kept even when their passage is
deleted; only their own Delete removes them, since they cost money. The Media
page shows every picture and video in the story in one place: **Cast** (every picture on every character's card),
**Lore** (the same for lore entries, the pictures of places among them) and
**Story** (the background first, then the story's own pictures and videos,
newest first). A picture drawn for a card shows under its
card; right-click one to see it whole, go to its card, save it, **Same
prompt again…** or **Change this picture…**, as on its card. Right-click the
background to see it whole, save it, **Draw a new background…** (the picture
dialog, with a direction for a picture to stand behind the story's text),
**Change this picture…** to change it, choose
a file instead or clear it; a background drawn or edited goes behind the
story when it is done, and the old one stays in Media when it was drawn here.
A story picture's menu (here, or its ⋯ in the story) has **Change this
picture…** too: the changed copy goes after the same passage. **Save all…**
copies everything there into a folder you choose, the cards' pictures named by
card; each picture's ⋯ menu saves one. A file is saved under the extension of
what it is, whatever the story calls it; one that is neither a picture nor a
video (a story backup from someone else can put any file among a story's
pictures) is not saved or opened, and you are told.

![The Media page of The Silverwood: the cast's portraits, the lore's pictures and the background behind the story](screenshots/media-page.webp)

Pictures go to the chat endpoint unless **Settings → Images** names another:
an address, a key, and the service it is (NanoGPT, OpenRouter, WaveSpeed, or
any OpenAI-compatible `/images/generations`; worked out from the address
unless you choose). Left blank, the address is the chat endpoint's, and its
key is used only when the address is the chat endpoint's own host. Pictures
can also be drawn by a server of your own (next section).

### Drawing on your own computer: ComfyUI and AUTOMATIC1111 / Forge

If you run ComfyUI, or AUTOMATIC1111 or one of its forks (Forge, reForge,
SD.Next), SealedLore can draw every picture with it: nothing is charged, and
the prompt and pictures never leave your computer (or your own network, for
a server on another machine there). Open **Settings → Images**, open
**Picture endpoint**, and choose **ComfyUI (your own)** or **AUTOMATIC1111 /
Forge (your own)** as the **Service**. Leave the address blank for where the
program starts by default (`http://127.0.0.1:8188` for ComfyUI,
`http://127.0.0.1:7860` for AUTOMATIC1111); a server on another machine of
your network may be plain `http://`, anything further away must be
`https://`. AUTOMATIC1111 must be started with `--api` (and `--listen` to be
reached from another machine); if it runs with `--api-auth`, put
`user:password` in the API key field.

**Check the server** asks it for its checkpoints, which are its models, and
puts the first in the Image model and Portrait model fields if those named
models of another service. Once saved, **Choose** beside each model field
lists them. The sizes offered follow the checkpoint: SDXL and what came after
it (Pony, Illustrious, FLUX…) around a megapixel, Stable Diffusion 1.5 at
512. Every picture dialog says **No charge** for them.

A picture sent with the prompt (a card's picture changed, an expression, a
character in a scene) goes as image-to-image: **A picture may change** says
how far (low keeps more of it; about 0.5-0.65 for a new expression or
clothes). An ordinary checkpoint takes one picture and redraws it rather
than following an instruction, so **Change this picture…** works best with an
edit model through a ComfyUI workflow of your own (below). **Extra
settings** takes JSON put into each request: for AUTOMATIC1111 its own
fields (`{"steps": 30, "cfg_scale": 5, "sampler_name": "DPM++ 2M"}`; a FLUX
checkpoint on Forge wants `{"cfg_scale": 1, "distilled_cfg_scale": 3.5}`),
for ComfyUI's built-in workflow `steps`, `cfg`, `sampler_name`, `scheduler`
and `negative_prompt`.

ComfyUI draws with a built-in workflow for any ordinary checkpoint, one from
words and one from a picture. For anything else (FLUX, Qwen Image, an edit
model, your LoRAs) give it a workflow of your own: in ComfyUI use **Workflow →
Export (API)** and paste the file into **Workflow, from words** or
**Workflow, from a picture**, or **Load a file…**. Put placeholders where
SealedLore's values go: `{{prompt}}`, `{{negative_prompt}}`, `{{width}}`,
`{{height}}`, `{{seed}}`, `{{model}}` (then the models offered are the ones
that node takes), `{{steps}}`, `{{cfg}}`, `{{sampler_name}}`, `{{scheduler}}`,
`{{strength}}`, `{{batch}}`, and `{{image}}`, `{{image2}}`… for pictures sent
with the prompt. The line under the box says what it found. A workflow with
no `{{model}}` draws with the model it names, offered as "Your workflow".
Where `{{model}}` sits in an input ComfyUI has no list of choices for (free
text, such as a Diffusers loader's repository id), there are no models to
offer: type the model's name in the model field, and it is sent as typed
(**Check the server** says so). The
built-in workflows only preview their pictures, so nothing collects in
ComfyUI's output folder; a picture sent with the prompt is uploaded to its
input folder, as anything uploaded to ComfyUI is. **Stop** also stops the
server: AUTOMATIC1111's current picture, or SealedLore's own job in
ComfyUI's queue (never someone else's). What the server writes into its
pictures (the prompt and every setting) is removed before they are kept.

### Pictures of your own

Every picture you bring in from disk opens **Crop the picture** first: a
card's picture or portrait, **Add a picture from disk…** in the picture and
video dialogs, the background, or a picture in the plot file editor. Drag the
frame to move it, a corner to resize it,
or across the picture to draw a new one. **Shape** leaves it free, to take
any part you like, or holds it to the exact shape the app uses:

- a portrait, or a place or lore picture, as your portrait model draws them;
- the background, as the story area is in the window now;
- a square, or the picture's own shape.

Each place opens it on the shape it calls for. **Use the whole picture**
keeps it as it is.

Whatever comes in has its hidden data removed before it is kept: where and
when a photo was taken, the camera, any thumbnail, comments, editing history
and anything after the image. Pictures in a scenario file or a story backup
are cleaned the same way as they are imported. Only JPEG, PNG, WebP, GIF,
BMP and TIFF are read as pictures; a file of any other kind named as one (an
SVG, say, which could draw in files from your computer) is never read as one.
A picture in an imported backup, scenario or card with more than 32 million
pixels (twice what an image model draws at its largest) is made smaller as
it comes in, and one over 64 million is left out; a picture file over 256 MB
isn't read.

### Pictures for the cards

**Story → Pictures and video → Draw pictures for the cards…**,
**Draw a portrait…** on a character's card, **Draw a picture…** on a lore
entry, or the box in the Start dialog
gives each character a portrait and each lore entry a picture, drawn from
what their cards say. The Start dialog counts the characters and lore entries
with no picture yet (a plot file or a premise often brings none) and offers
them all at once; the opening then runs while they are drawn. The prompt
writer (Settings → Models → Image prompt writer, blank for the story model)
writes a prompt for each, describing only what a camera would see, never a
name. A lore entry with nothing to see (a rule, a history) is left unticked.
The dialog shows every prompt: change any you like, untick anything you don't
want drawn, choose the model and see the price, then **Draw**. Nothing is
drawn before that. Each picture goes first among its card's pictures, shown
large on their card on the cast board or on the Lore page, and is kept in
Media with its prompt and cost.
Characters the plot hasn't brought in yet, and lore held back until you
mention it, are never offered: their picture would tell a model about them
early.

Under a card's large picture, what draws one is grouped by what goes to the
image model with the prompt: **Draw a new portrait…** and **Change this
picture…** are buttons, the others are in **More** under them, under the same
two captions. Every dialog says it again on a line of its own (**Sent with the
prompt:**):

- **From words:** **Draw a new portrait…** (a new picture from the card's
  description) and **Same prompt again…** (another take from the picture's own
  prompt, or one written from the card for a picture added from a file). The
  picture itself isn't sent; a picture that was itself drawn from others (a
  changed copy, a picture in a scene) is drawn again from those same pictures.
- **Sends this picture:** **Change this picture…** makes a changed copy: say
  what to change (a scar, other clothes, another background, years older) and
  the picture goes with that, so the face and everything else stay. **In a
  scene…** (a character) pictures them alone as they are at this moment of the
  story, where they are, what they wear and are doing, with their pictures sent
  so it is the same face; the story's own prompt writer, which has read the
  story, writes it, in the usual picture dialog.

The small pictures under the large one offer **Same prompt again…** and
**Change this picture…** too.

Many image models come in two versions, one drawing from words and one
changing a picture (FLUX.3 Klein, Seedream 5.0 Pro, Nano Banana Pro…). You
only ever choose the model: **Choose** lists each model once, its
**Pictures** column saying how many pictures it can be given ("none" for a
model that draws from words alone, "needs one" for one that only changes a
picture), and beside every image model field a few words say the same
(**takes pictures**, **words only**, **edits a picture only**; the tooltip
says more). When a picture goes with the prompt its edit version is sent,
with none its text version (an edit version given no picture fails), and the
dialog names the version it sends.

A new picture is added to the card's pictures; the original stays. **Make
portrait** (**Show first** on a lore entry) puts the one you like first, and
**Remove** takes off the one you don't.

The portrait model is Settings → Images → **Portrait model**; **Choose**
beside it lists, under **Browse all models…**, the models measured for
portraits, with what each is good at:

- **FLUX.3 Klein** (the default, about $0.009, a few seconds): ahead of FLUX.2
  klein on five of six characters for two blind judges, and its edit version
  changes a picture best of those tried while keeping the face. Its portraits
  are square.
- **Seedream 5.0 Pro** (best, about $0.09, or $0.045 at 1k): the best pictures
  of those offered, tall portraits, up to ten pictures.
- **FLUX.2 klein 9B** (the earlier default, about $0.01): tall portraits, but
  last on five of six characters against FLUX.3 Klein.
- **Z Image Turbo** (about $0.012) and **Recraft V4.1 Flash** (about $0.008):
  as good or better for a single portrait, Recraft's the most striking, but
  neither can be given reference pictures, so they can't keep a character the
  same from one picture to the next.
- **Seedream 5.0 Flash** (about $0.027): very finished, with up to ten
  reference pictures, between FLUX.3 Klein and Seedream 5.0 Pro in price.

### A story's picture style, and how much a portrait shows

Every picture of a story is drawn in one style: its portraits, its lore and
places, and pictures and videos of the story. Choose it in **Story → Setup… →
About → Picture style**, on the first step of **Write a story from scratch**,
or at the top of the portraits dialog, where a style you choose becomes the
story's once you press **Draw**:

- **Realistic (the default)**: every picture realistic, like a photograph.
- **Gritty and realistic**, **Clean and polished sci-fi**, **Glamorous**,
  **Anime**, **Painted fantasy**, **Comic book**, **Storybook watercolour** or
  **3D animated**: each style's words go first in every picture's prompt
  (hover over a style to read them). You can change them under **File →
  Prompts (advanced)…**, with each style's name in the list.
- **Your own words…**: describe the look yourself ("painterly science-fiction
  concept art"). **From a picture…** beside it takes the style of a picture
  you choose: the image prompt writer, which must be a model that can see
  pictures (Claude Sonnet 4.6, Kimi K3 or GLM 5.3 Flash, for instance),
  describes it in words, which you can read and change before you save. You
  are asked before the picture is sent. The picture is kept with the words:
  with **With its picture** ticked, it goes with each new picture drawn in
  that style (portraits, pictures of the story, pictures redrawn in it) as a
  reference for its look, which follows it more closely than the words alone,
  on models that can be given a picture. Each dialog's **Sent with the
  prompt** line says so. It goes only with the story's own style: choose
  another, or untick the box, and it is left at home.

Doomsville is gritty and realistic. A plot file names its style on a
`picture style:` line (see the plot format guide).

A picture or a video of the story can be in another style than the story's:
the **Style** row in the picture and video dialogs starts with the story's,
and a change there is for that one alone (a glamorous or an anime picture of
a scene). A prompt already written is written again in the new style, or, if
you have changed it yourself, only its opening style line is swapped. A simple
chat has no style of its own: its pictures are in whatever style suits what
you ask for, unless you choose one.

The portraits dialog also asks how much of each character to show
(**Framing**): **Head and shoulders** (the default), **Upper body** (from the
waist up, with their hands and what they hold) or **Full body** (the whole
figure, head to feet). A full-length portrait is drawn tall where the model can
draw tall pictures, else as a larger square, so the face keeps its detail
(FLUX.3 Klein draws squares). Changing the style or the framing writes the
prompts again, except any you have changed yourself.

### Pictures in another style, or showing more of someone

**Change this picture…** has a **Style** row (Keep its style, or any style)
and, for a character, a **Framing** row: redraw the picture in the story's
style or another, keeping what it shows (the same person, pose, clothes and
framing), or show them from the waist up or as a whole figure. The new picture
keeps the old one's labels and is labelled with its framing.

**Story → Pictures and video → Restyle pictures…**, or **Restyle…** on the
cast board (everyone's with **Everyone** chosen), redraws many pictures at
once: pictures you imported from a character card, say, to suit the story's
style. Every picture is listed with its prompt, ticked to begin with if it
isn't in the style chosen, and nothing is drawn until **Draw**. Each redrawn
picture takes the old one's place on its card, with its labels; the old one
stays at the end of the card's
pictures, unlabelled (set aside under the cast board's sheet), for you to keep
or remove.

### Pictures of places

A story can keep a picture of each place it goes to: the place itself, as it
is at that moment, with nobody in it. **Picture of this place…** above the
story (and under Story) opens the picture dialog for the place the scene is
at: the storyteller's prompt writer describes the place from the story so
far, you check or change the prompt, and the picture is drawn by the portrait
model (FLUX.3 Klein by default, about a cent). It goes on the place's lore
entry, named for the place the scene card gives; when no entry names the
place one is made for it, under the name in the dialog's **Place** field,
with the scene card's words as its text, for you to fill in. While the story
is at that place, the picture stands behind the story's text in place of the
story's own background, and the story's own comes back wherever the place
has none. The pictures the samples come with on their places work the same
way, so Hellsville's main street is behind the story once the story reaches
Hellsville.

Once a place has a picture the button reads **New picture of this place…**:
the last picture goes with the prompt as a reference, and the direction asks
for the same place as it is now, so a bar first pictured quiet comes back
wrecked after the fight, the same bar. Every picture stays on the entry
(newest last, and the newest is the one shown) and on the Media page under
Lore. A place is found by its entry's title or keywords in the scene's
location, the nearer place first ("the kitchen of the farmhouse" is the
farmhouse's), so an entry called "The diner" with a keyword "diner" catches
"the diner's back room". **Settings → Images → Place pictures** turns the
background off; the pictures stay on their entries.

### A picture kept as a card's own

When a picture of the scene gets a character or a place just right, keep it:
right-click any picture (in the story, in Media, a card's picture there, the
background, a picture added from disk, or a video's last frame) and choose
**Use as a character's picture…** or **Use as a place's picture…**. The
dialog lists the cards (the character you play, or the place the scene is
at, first; a place no entry names gets a new lore entry, as **Picture of this
place…** makes one) and shows the picture with a frame over it: drag it round
the one person for a portrait, or round the place without the people in it,
in the shape portraits or place pictures are drawn in or any shape at all, or
**Use the whole picture**. Then say what it becomes: the card's picture from
now on (a character's portrait, shown first on their card; a place's current
picture, shown behind the story while the story is there), one more picture
among the card's, or a reference that a new picture is drawn from at once.
That last choice opens the picture dialog with the part you framed as image 1
and a direction you can change: for a character, a portrait of the person
shown in it; for a place, the same place with nobody in it. The picture drawn
becomes the portrait, or the place's current picture, and the part you kept
stays among the card's pictures.

## Videos

**Story → Pictures and video → Generate video…**, **Video…** on the Media page,
or **Video of this passage…** in a passage's ⋯ menu makes a few seconds of
video of the story.

**Video costs far more than pictures**: a picture is a few cents, a video tens
of cents to over $10 for a few seconds, and it is charged when it is sent,
even if you stop waiting or delete it afterwards. So:

- **Video is off until it has an API key of its own**, in **Settings →
  Video**. The app never uses the chat key for it. Make a key for video alone
  at the service and set a daily spending limit on it there (on NanoGPT, when
  you create or edit the key): that limit is the one that holds whatever
  happens in the app. When the limit is reached the service refuses, and the
  app says so rather than trying again. You may type in a key you use for
  something else instead (a chat endpoint's, the pictures', the embeddings' or
  the private model's); then every video warns you and asks again before it
  is sent.
- **The dialog says first what this video will cost**, in dollars and in
  pictures' worth, worked out from the model's own price list, and **Generate
  video** stays off until you tick that you accept that price. Changing a
  setting that changes the price clears the tick. When the price can't be
  worked out (some models list theirs in ways that proved wrong, and the app
  won't guess), you tick that you accept an unknown price instead. If the
  service charges more than the dialog showed, the app tells you.

The dialog shows the model's own settings (resolution, length, aspect ratio,
sound and so on, from the service's list; **Choose…** finds another model),
and only values that list offers are sent. A number setting shows — where the
list gives no default it can use; nothing is sent for that setting then, and
the model's own default goes. **Starts on** and **Ends on** take
any picture of the story: a reference picture from a card, a picture it made,
one from disk, or the last frame of an earlier video, which carries a scene
on. Models that can't take them say so. **Write prompt** asks the prompt
writer (the same one as pictures) for a prompt written for video: one
continuous shot of that length, what moves, what the camera does, and what is
heard if the video has sound, starting from the picture chosen. Change the
length, sound or pictures afterwards and write it again. The prompt is sent
exactly as it stands in the box.

The video is made in the background, which takes a few minutes; its place after
the passage says so, with **Stop waiting**. It is already paid for, so it is
never lost: stopped, or with the app closed, it is fetched when you press
**Check again** or next open the story. (In a chat kept in memory only it is
lost with the chat, and closing the chat says so.) When it arrives, its hidden
data is removed without re-encoding: only the parts a player needs are kept, and
in them the encoder's name and settings, creation times, handler names and
padding are blanked in place. So is everything among the pictures and the sound
that is neither: subtitles, a timecode track, a camera's or phone's location
data, and the copies of the movie header an iPhone leaves there as it records,
with the place, the time and the phone in them. So is whatever follows the movie
in its file (an action camera's log), what an AVCHD camera writes among its
pictures, whatever each frame of a motion JPEG or a PNG sequence holds besides
the picture (its photo data, comments, a signature of where it came from; but
not which way up it goes), a QuickTime alias to the file a clip was made from,
and the buyer's name in a song from iTunes. (An encoder's name or version stays
where players need it to read the pictures rightly, and the buyer's name in a
copy-protected song: see below.)
It shows as its first frame: click to play it in place, with sound and a
position bar. Its ⋯ menu opens it in your default player, saves it, shows its
prompt, makes the next video from its last frame, or uses that frame as a
reference picture. Videos are listed on the Media page and saved by **Save
all…**. A story backup of a story with videos asks whether to put them in
(they are megabytes each) or leave them out.

A clip of your own added on a card's Files tab, an MP4 or a QuickTime movie (an
iPhone's Live Photo too), is cleaned the same way. One whose hidden data can't
be removed (any WebM, a movie whose pictures are in another file, one cut short)
is kept as it came, and the app says so. One in which what is neither pictures
nor sound can't be told from them for certain (a clip in fragments with
something among them that nothing plays, or with tables that can be read more
than one way) has everything else removed, and the app says that this stayed. So
it does for a DV tape's clip, which says in every frame when it was recorded,
for a GoPro's CineForm, and for one whose frames are each a JPEG 2000, a TIFF, a
GIF or the like. A copy-protected song or film (iTunes' songs from before 2009,
its films, an Apple Music download) keeps the name or account of who bought it,
and the app says so: its key is worked out from that name, so it wouldn't play
without it. A 360° clip whose view is described in the old way plays flat
afterwards, since that description is hidden data too.

The default is Seedance 2.5 at 480p for 5 seconds with sound, on NanoGPT
($0.90 when this was written). **Settings → Video** also takes another
service's address: OpenRouter's video API (`https://openrouter.ai/api/v1`) and
WaveSpeed (`https://api.wavespeed.ai/api/v3`, which quotes each request
itself). Both are preliminary. OpenRouter's list and its quotes were checked
live in November 2026, but no video has been made through it yet (the account
tried had zero data retention on, which no video provider there met).
WaveSpeed, for pictures and video alike, is built from its documentation and
has not yet been tried with an account.

## Private scenes

**How private each model is (preliminary for Tinfoil and Chutes).**
SealedLore names three levels of privacy: highest, end-to-end encrypted to an
attested enclave whose software is measured (NanoGPT's private/ models, and
Tinfoil's); partial, attested but with a gap in what is proved (NanoGPT's TEE/
models, whose text passes NanoGPT's gateway in the clear, and Chutes' -TEE
models, encrypted all the way to a key that rests on software Chutes signs);
and not private, every other model, whose provider can read your text.

| Level | Models | What is proved, and what isn't |
|---|---|---|
| **Highest** | NanoGPT's `private/` models; Tinfoil's own API | Sealed on your computer to a key only an attested enclave holds, its software measured; the service relays ciphertext. |
| **Partial** | NanoGPT's `TEE/` models; Chutes' `-TEE` models | A `TEE/` model's enclave is attested and its replies signed, but the text passes NanoGPT's gateway in the clear. A Chutes `-TEE` model's text is encrypted all the way to one attested instance, but that only the model can read it rests on software Chutes signs: the program holding the key is a closed library Chutes admits by its signature, not measured, and the list of measured images is Chutes' own. |
| **Not private** | Every other model, Chutes' others included | The model's provider reads the text. |

A chat on a private model, and a private scene, keep to their level: each
moves only to a model at its own level or higher, on any service (a `private/`
or Tinfoil chat to `private/` or Tinfoil models; a `TEE/` or Chutes `-TEE`
chat to any of those four), the move noted under its latest message, and the
refusal says both levels. Wherever a model is chosen or shown, its level comes
first: the model button's tooltip, a model field's label, the model list's
Privacy column and the note under the list (one of Chutes' ordinary models
says there that Chutes reads it), and Test attestation's details, each ending
with the sentence above.

The **Private scene** button beside the composer plays a span of the story on a
separate model that nothing else ever hears about: a local server (Ollama, LM
Studio, llama.cpp), or a NanoGPT `TEE/` model. For a TEE model the app
attests the enclave when the scene begins, before anything is sent, and again
before the next message once that attestation is 15 minutes old (time the
computer spends asleep counts):
- the Intel TDX quote, read from its own signed bytes, must bind the enclave's
  signing key to a fresh nonce of ours;
- the quote must verify up to Intel's root, be signed by Intel's own quoting
  enclave, not be revoked or a debug enclave, and Intel rates the machine's
  firmware;
- NVIDIA's signed verdict on the GPUs must be for our nonce and pass. If
  NVIDIA's signing keys can't be fetched, the verdict is still held to our
  nonce, its time and every GPU's results, and only its signature goes
  unchecked.

Providers that run several instances (such as `TEE/kimi-k3`) have every
instance checked the same way. Anything forged, revoked, for another nonce,
keys past the time the gateway holds them until, or a model that offers no
attestation is **refused**, and nothing is sent to it, and so is evidence the
app can't read, or an attestation not done within three minutes. Refused when
it is attested again, nothing more is sent until you choose **Try again**, and
the message that found it so comes back to the box you type in. What couldn't
be checked (no GPU evidence offered, GPUs the quote doesn't commit to, Intel's
or NVIDIA's service out of reach, NVIDIA's signing keys out of reach, a
rating below up to date, receipt keys the quote doesn't bind, receipt keys
that name no time they hold until, the model's own enclave when what is
attested is RedPill's gateway, the gateway itself when NanoGPT couldn't give
its report just now) is shown as **⚠ partial**, with the reasons on the model
button and what each one means in its tooltip. Sending still goes ahead.

**What is attested** is said on the model button and in Test attestation,
with what it leaves to someone's word:
- For every model RedPill serves (most of NanoGPT's `TEE/` models), the
  attested machine is **RedPill's TEE gateway**, and the button says "TEE
  gateway attested". The gateway passes each request on to the machine that
  runs the model (in November 2026 Phala's, Fortanix's, NEAR AI's, 0G's,
  Tinfoil's router or Chutes'). That machine isn't attested by the app: that
  it is a verified TEE is the gateway's word, in each reply's signed receipt.
  So such a model is never attested in full: the button says "⚠ partial: the
  model's own enclave unchecked".
  The GPU evidence NanoGPT's report carries is made for our nonce, but the
  gateway's quote doesn't commit to it, so the button says "GPUs not tied to
  the quote": they may be another machine's.
- For a model Chutes serves itself, **each instance** Chutes lists, each with
  its own GPUs. Chutes signs no replies, so nothing shows which machine
  answered: NanoGPT routes each request, and a model may be served elsewhere
  when its provider is busy.

**Name the provider behind each TEE reply** (Settings → Private, off by
default) says who ran the model, beside the reply's mark: "TEE verified ·
run by Phala", say. Each receipt names the gateway's session with the
machine that answered, and RedPill publishes that session's record, saying
which provider it is (Phala, Fortanix, NEAR AI, 0G, Tinfoil's router and
others; the same model can be run by different ones from one reply to the
next). With the option on, the app fetches that record after each reply
whose receipt holds, and believes it only if it is exactly the record the
receipt names. This connects to `api.redpill.ai` directly, not through
NanoGPT, so RedPill sees your computer's internet address and that one of
its models was used around then; only the session's id is sent, never your
messages or your key. A session's record is read once (a session serves a
provider for about an hour) and is a few kilobytes to a few hundred. It is
never fetched for a model Chutes serves: each Chutes instance has a session
of its own, about 3.4 MB for `TEE/deepseek-v3.2`, and replies are spread
across them, so it would be megabytes nearly every message. What the record
says is RedPill's word: the app doesn't check the machine it names. A
Question's answer is named as a passage is.

After each reply the app fetches the record NanoGPT keeps for it, signed by
the attested key. The record holds a hash of the reply as the enclave's
gateway sent it, which for most models is the exact text the app received.
Each reply is marked with what its check showed:

- **TEE verified**: the record is for the exact text the app received, and
  the signed receipt that comes with it (NanoGPT's TEE models served through
  RedPill have one) holds: for the same reply, served after this request was
  sent (so not an earlier reply handed back), and saying the machine it came
  from was verified. That last part is the gateway's word.
  The receipt's time is held to this computer's clock, give or take five
  minutes, so a clock that is far out makes replies fail their check.
  Since December 2026 NanoGPT takes one thing out of these replies on their
  way: what RedPill charged for them, a number at the reply's end, never
  shown. The app works that number out and puts it back before it compares;
  a reply that matches then was changed in nothing else.
- **TEE signed, text not compared**: the record was signed by the attested
  key and its receipt holds, but the text can't be compared with it, because
  NanoGPT rebuilds this model's replies.
- **TEE ⚠ reply not verified**: no record of the reply could be read (the
  provider keeps none for this model, as Chutes doesn't, or the check
  couldn't be reached), or the record came with no receipt the app could
  check, or NanoGPT says it changed the reply and the app couldn't work out,
  in a few seconds, whether only the price was taken out. So nothing shows
  that the attested enclave answered this request with this text.
  Until 3.6.0 a reply whose record came without a receipt could be marked
  verified; marks in older stories stay as they were given.
  A reply's receipt is waited for up to 20 seconds after it ends; Stop ends
  the wait, and the reply is then marked this way.
- **TEE ⚠ check failed**: the reply doesn't match its record.

Your own messages are marked with what their replies showed: **received by
the attested TEE** when a reply's record, signed by the attested key, and its
receipt name the exchange; **TEE ⚠ not shown to reach the attested enclave** when no
reply's record does (Chutes signs none, or the check couldn't be made); or
"end-to-end encrypted" on a `private/` model. Messages in stories from
before November 11 2026 read "sent to the attested TEE" whatever their
replies showed; they are now marked by the reply shown with them.

Every reply of the attested model is checked this way, not only the
passages: a Question's answer carries its mark beside it, as a passage does.
A reply with no place for a mark (a TEE chat's chapters, a private scene's
condensed part, a picture's or a video's prompt) is checked all the same and
recorded in the story's log, and if it doesn't match its record the status
bar says so. A reply that fails its check, of any kind, has the model
attested again before anything more is sent to it.

**The receipt keys are in the quote** for every model RedPill's gateway
serves (since November 10 2026). The app also asks NanoGPT for the gateway's
own report, whose quote binds the gateway's whole keyset, receipt key
included, to a fresh nonce of ours. Where NanoGPT has no such report for a
model, the model button says "receipt keys not in the quote": the receipt's
word that the model was verified then rests on NanoGPT's relay. A model whose
own attestation is relayed for a nonce that isn't ours, or times out twice,
but which the gateway answers, is attested through the gateway: the model
button says "no GPU evidence" and "the model's own enclave unchecked", since
its own enclave is then the gateway's word in each receipt. Any other
failure (a rate limit, an outage) refuses the model as before, so that a
model Chutes answers first is never sent to instances that weren't attested
this time. Models Chutes answers (several Kimi, GLM and
Gemma ones) attest every instance for our nonce; Chutes signs no replies, so
theirs show as not verified, unless RedPill's gateway answered instead. Where
NanoGPT also has the gateway's report for such a model, a request may go
through the gateway, so it is partial as any the gateway answers is ("the
model's own enclave unchecked"); where the report couldn't be had for any
reason but that the gateway doesn't serve the model (a rate limit, an
outage), the button says "RedPill's gateway unchecked". The
Tinfoil-hosted `TEE/` models are refused: NanoGPT can't attest them for a
fresh nonce of ours. Several have an end-to-end encrypted `private/` version,
which is attested its own way (below).

**Check TEE models** (Settings → Private, on by default) is that whole check
for `TEE/` models. Switched off, a `TEE/` model is used like any other: no
attestation, no signature checks, no marks on the messages, and the model
button says "⚠ not checked" for as long as the scene or chat lasts, so you
can't turn it off and forget. A `private/` model is always attested, whatever
the switch says: its key is what everything is sealed to.

**Test attestation** (beside the model in Settings → Private and New simple
chat, and under the model list when a TEE or encrypted model is selected)
runs that same check before you choose the model. It reports whether the
model attests in full, partially (and why), or is refused, so you know it
works before a scene or chat depends on it. The details are in its tooltip.

What it doesn't prove: which software the enclave runs, or what was sent
(the record hashes the request as NanoGPT forwarded it, which the app can't
reproduce). And the text still passes NanoGPT's gateway in the clear; for
that, use a `private/` model (below). Everything else the
app does with the story is paused while the scene is open, including the
scene and plot reads, so the scene card and the plot are frozen until it ends.
Ending the scene asks the private model for a summary; you approve, edit or
discard it, and the approved summary is all the story's model will ever know
of the scene. If the summary is stopped or fails, you can ask again, end the
scene without a summary, or keep playing. While a scene is open, Settings,
switching stories or branches, the review and Restart are paused (the app
says so when the scene begins); end the scene to use them again. Once it
ends, the scene's messages stay on the page where they were played, for you
to read back; they are kept from every model but the private one, and the
story's model goes on from the summary. Delete the summary (⋯ → Delete from
here…) and the story stands on the scene's last message, the story's model
knowing nothing of the scene at all. **Kept in memory**, beside the button,
keeps the scene's messages off the disk altogether (they show until the story
or the app is closed, which loses them); **Kept on disk** saves them with the
story. A scene kept on disk stays on the server it began on: if the story is
opened again after Settings → Private was pointed at another server, nothing
of the scene is sent there until you say so. The question names both servers
and is asked once (**Keep it open** is the default); you can also end the
scene without a summary, which sends nothing, or close the story, set
Settings → Private back, and open it again. Another model named in Settings →
Private on the same server changes nothing: the scene goes on with its own.
A scene that outgrows the private model's context is
condensed by the private model itself, never by the story's. Set the model
under Settings → Private, where
**Detect** asks a local server how much context the model is running with. The
endpoint there starts as NanoGPT's, and with its key left blank it uses the
main endpoint's key; only the model is left to choose, and private scenes stay
off until one is.

**End-to-end encrypted models (`private/…`).** NanoGPT's Private Mode
models (`private/glm-5-3`, `private/kimi-k3-1-pro`, `private/gemma4-31b`
and the rest; Choose lists them as "end-to-end encrypted") close the gap
above: the prompt is sealed on your machine to a key only the model's
enclave holds, and the reply comes back sealed the same way, so NanoGPT
relays ciphertext.
Before anything is sent the app attests the enclave with Tinfoil's own
verifier:
- the hardware's signed report must match the router code Tinfoil
  published, as recorded by Sigstore;
- that report must bind the key the message is sealed to;
- the release must be the latest one on Tinfoil's GitHub, or the model
  button says "⚠ older release".

Replies are marked "end-to-end encrypted" in a private scene and a chat, and
in a story only while everything the story sends goes end-to-end encrypted, as
the Private profile sets it: the storyteller, every other job's model, any
character's own model, and no lore sent for embeddings or to Jev. With one
ordinary model among them the story's passages carry no mark, since that
model reads them in the clear (**View → AI calls this session…** shows how
each call travelled either way). The attestation is redone
every five minutes (time the computer spends asleep counts). Tinfoil's
verifier, and the Sigstore library it checks the release with (Sigstore's
public trust root included), follow no redirect off https, nor one from the
internet into your own network, nor one to an address SealedLore wouldn't use
itself, and Sigstore's trust root at most five: one they may not follow fails
the attestation, says where it pointed, and nothing is sent. What the
verifier fetches asks for gzip or deflate only, and is read to 32 MB at most
(an error's or a redirect's text to 64 KB). Should a
version of that software not let the app hold its fetches to this, the
attestation is refused, saying why, rather than made without it. A model
written with a capital or a stray space
(`Private/glm-5-3`) is still end-to-end encrypted, never sent the plain way.
What NanoGPT's relay writes in an error is shown as its own ("NanoGPT's relay
said (unauthenticated)"), on one line and without characters you can't see.
A `private/` model goes only through NanoGPT (`https://nano-gpt.com/…`): on
any other endpoint it is refused before anything is sent. The sealed
requests go through the proxy your environment sets, as everything else does.
Wherever you choose a model, the model list's Privacy
column and the label beside the model field say which kind a model is: "🔐
Encrypted" in the list and "🔐 E2EE" beside the field, or "TEE" (and, for a
TEE model with an encrypted version, "TEE · 🔐 version").

NanoGPT retires Private Mode models from time to time. If the model you
chose is no longer offered, the app says so when the scene or chat begins
(and Test attestation shows "✗ No longer offered"), and nothing is sent to
it. A private scene can carry on with another end-to-end encrypted model
NanoGPT still offers (**Use another model…**, or **Summarise with another
model…** when you end it), which then writes the scene's summary; new scenes
use the model under Settings → Private, so choose another there too. For a
chat, choose another with the model button.

What NanoGPT still sees: your account, which model, when, how large the
request and reply are, and the usage and cost. NanoGPT reserves a charge for
up to 32,768 output tokens before each reply and refunds the unused part, so
keep some balance in hand. The prompt cache is keyed by a secret the app
makes and seals inside the request, so no one else can probe it (NanoGPT
issues its own secret; the app keeps its own instead).

The app doesn't use NanoGPT's `@nanogpt/private-mode` proxy. That proxy is
run with `npx …@latest`, so NanoGPT could change the code that holds your
plaintext at any time. Instead the app uses Tinfoil's Python library, pinned
by hash like everything else in the AppImage. The AppImage is reproducible,
so you can rebuild a release and compare its checksum. Tinfoil's library
keeps Sigstore's public trust root in `~/.cache/sigstore-python` and
`~/.local/share/sigstore-python`; nothing from your story is kept there.
Nothing else of it is written: the library would cache what it fetches
(the release's record, the processor's certificate, which names the chip,
and Intel's collateral) in `~/.cache/tinfoil`, and the app keeps it from
writing there. NanoGPT's relay serves Tinfoil's older attestation format,
which this library (tinfoil 0.15) checks; Tinfoil's own API below uses the
newer one, and NanoGPT's `private/` models will move to it when NanoGPT's
relay does.

**Tinfoil's own API (preliminary; first run with an account in November
2026).** An
endpoint on `https://inference.tinfoil.sh/v1` that speaks **Tinfoil** (see
"Running the app") reaches the same router with nothing in between:
- the attestation is Tinfoil's newer format (V3), which its routers alone
  accept from January 16, 2027. The app asks the endpoint's own host
  (`/.well-known/tinfoil-attestation`) for it, bound to a new random number
  each time, without your key, and checks it on your computer with Tinfoil's
  verifier (tinfoil 0.16.1, run in a process of its own): AMD's or Intel's
  signature over the router's measurement, that measurement against the
  release of `tinfoilsh/confidential-model-router` its build's Sigstore
  record names, and the keys it binds. The document carries all it is
  checked against, so nothing is fetched from GitHub, AMD or Intel for it,
  nor from any other Tinfoil address. An attestation is used until the
  deadline it names, five minutes at most, then the router is attested
  again. A source install needs the verifier installed once
  (`python tools/install_tinfoil_v3.py`, see "Linux: from source"); without
  it nothing is sent, and nothing falls back to the older attestation;
- the connection is **pinned** to the router's attested TLS key: as the
  handshake completes, before a byte of the request leaves, the
  certificate's key must be the one the attestation binds, behind a proxy
  too. If it isn't, nothing is sent ("Tinfoil's TLS key isn't the attested
  one") and the router is attested again before the next try. So your key
  and the request's headers reach only the attested enclave;
- the request carries your key, sealed text and nothing else of yours. The
  text is sealed **post-quantum**, with ML-KEM-768 and X25519 together, to
  the router's `hpke-pq` key where its attestation offers one (it does now),
  else with X25519 alone (a Python whose `cryptography` lacks ML-KEM can't
  seal post-quantum, and says so); the model button reads "🔐 E2EE ·
  Tinfoil · post-quantum" or "· X25519 only", each reply's mark adds
  "post-quantum", and its tooltip names the suite;
- the model list (`/v1/models`) is read without your key, the one request
  that isn't sealed, and gives each model's prices, context and the
  reasoning efforts it takes. Only an effort the model lists is sent;
- Tinfoil reports no cost in a stream, so each reply's cost is estimated
  from the listed prices (shown with "~"); checked against Tinfoil's own
  figure, cached prompts included, the estimate was the same.

It works for a private scene (Settings → Private, **Service**: Tinfoil, each
service with its own address and key) and for a simple chat on a Tinfoil
model, as NanoGPT's `private/` models do: attested when the scene or chat
begins, and an end-to-end encrypted chat may move to any end-to-end
encrypted model, NanoGPT's or Tinfoil's. The model button reads "🔐 E2EE ·
Tinfoil · post-quantum" and its tooltip says what was attested (the router's
release, its hardware, when it was checked, and the sealing); the model list's Privacy
column reads "🔐 Encrypted (Tinfoil)"; replies are marked "end-to-end
encrypted", their tooltip naming Tinfoil; Test attestation checks a Tinfoil
model without your key (its attestation and model list are public). What
Tinfoil sees: your account, which
model, when, how large the request and reply are, and the cost, never the
text. What the app doesn't prove: that the router passes your request only to
attested model enclaves (that is the router's published code, whose
attested build the app checks, not something it checks itself).

**Chutes' `-TEE` models (preliminary; first run with an account in November
2026).** A model
whose id ends in `-TEE` on a Chutes endpoint (`https://llm.chutes.ai/v1`, or
`https://claude.chutes.ai` speaking Anthropic), or on Settings → Private's
Chutes service, has each message sealed to the key of one Chutes instance,
sent through `https://api.chutes.ai`. A variant typed after a colon
(`…-TEE:THINKING`) isn't one Chutes lists, so it isn't sent: choose the model
itself.
Before a message goes, the app asks Chutes which instances serve the model
(this needs your key) and checks each one it hasn't checked in the last 15
minutes:
- its Intel TDX quote, for a fresh nonce of ours, up to Intel's root, not a
  debug machine, and NVIDIA's signed verdict on its GPUs;
- that the quote binds the very key the message would be sealed to;
- that the machine's measurements are one of the VM images Chutes
  publishes.

An instance that fails is left out and never sealed to, and with none left
nothing is sent: one whose GPUs NVIDIA can't vouch for is left out too (it
offered no GPU evidence, or NVIDIA's service or its signing keys couldn't be
reached, which is tried again next time), since the model runs on them. It is
**always "⚠ partial"**, for two reasons said on the
model button: the program inside the machine that makes and uses the key is
admitted by Chutes' signature, not measured (a closed library), so Chutes, as
its signer, could run one that gives the key away; and the list of images is
Chutes' own, which Chutes says builds reproducibly, but the app doesn't
rebuild it. Beside NanoGPT's `TEE/` models, the other partial kind: your text
is encrypted all the way here, where theirs passes NanoGPT's gateway in the
clear; but what they attest is the enclave as measured, where here the program
holding the key is outside the measurement. Checking a model's instances
takes about half a minute the first time, and again every 15 minutes. Replies
**stream** as they are written. Each piece of the stream is sealed on its own,
and Chutes' library (the closed one above) numbers the pieces: the app holds
each piece to its number, so a piece dropped, repeated or put out of its place
on the way is refused, and so is a stream that ends before the model says it
is done. Nothing of a refused piece is shown; what came before it stays, as a
stopped passage does, with the refusal said in words. The numbering is what
Chutes' library was seen to do (November 2026), not something Chutes has
promised: should it change, replies are refused, never read in the wrong
order. These models take no
reasoning level, only thinking on or off: **As low as possible** (what a
private scene's model is always asked for) and **Low** switch it off, and
Medium and up leave the model as it is. Left on, the Qwen, Kimi and GLM ones
thought for 300-500 tokens over a one-line question (16-25 s before anything
showed), and once for 8,000, which lost a scene read; switched off, none, in
about 2 s. Each reply's cost is estimated from Chutes' listed prices (shown
with "~"), and checked against what Chutes charged in November 2026, it was
the same.

The model button reads "🔐 E2EE · Chutes ⚠ partial" and its tooltip says what
was attested and what each shortfall costs; the model list's Privacy column
reads "🔐 Encrypted (Chutes, partial)"; replies are marked "end-to-end
encrypted", their tooltip naming the instance. Test attestation works without
a key too, on Chutes' public evidence, but then can't check that the hardware
binds the key a message would be sealed to (only a request made with the key
names it), and says so. What Chutes sees: your account, which model and
instance, when, how large the request and reply are, and the cost. The
instance runs on a third-party operator's machine, which sees ciphertext. An
instance's prompt cache is shared by everyone it serves, so how soon a reply
begins could hint at what another user sent.

## Simple chat

**Have a simple chat** (on the start page, or File → New…) is a plain
conversation with a model in
SealedLore's window: your system prompt and your messages, sent exactly as you
write them, with none of the storytelling around them (no rules, cast, lore,
scene, plot, OOC notes, dice, Questions or side models). Branches, takes, Edit,
Find, pictures and the cost all work as in a story, and a long chat is
summarised in parts as a story is (Settings → Context), with a plain summariser.
- **Characters, for their pictures alone.** A chat's **People** page starts
  empty. **Bring someone in** adds a character from Your characters, or a
  new card; on the cast board, **SillyTavern cards** brings one in from a
  card file or a link, with its picture and expressions (never its
  lorebook: a chat has no lore). Their card and pictures are on the cast
  board (**Cast board…** at the top of People): a chat's card has only what
  drawing them reads (name, summary, description and their pictures), and
  their sheet of looks and expressions works as a story's does. A picture
  the chat made can become one of theirs: **Use as a character's picture…**
  on its ⋯ menu (or a video's last frame). Nothing about them is sent
  to the chat's model. Each is **Here now** or **Set aside** (right-click
  them: **Set aside for now**, **Bring them back here**), and right-click →
  **Show as** chooses which of their pictures they are shown with, from the
  chat's start. When you ask for a picture (**Picture…**), the pictures of
  those here now, as they are shown, are offered first to go with it, as a
  story's characters' are;
  **Story → Pictures and video → Draw pictures for the cards…** draws
  portraits for those with none.

  ![A chat's People page: the line saying its characters are for their pictures alone, Bring someone in, John under Here now in his combat armour, and Jane under Set aside](screenshots/chat-people.webp)

- **Keep in full** (a message's ⋯ menu) sends a message word for word even
  once its part of the chat is summarised: it rides after that part's
  summary. Your first message starts kept. Story so far says when kept
  messages take more than a fifth of the budget.
- The system prompt is set when you start the chat and under **Story →
  Setup…** afterwards; a change costs one cache miss. Under it, the
  **Tail** (also set at the start) is fixed text sent after your message at
  the end of every request (a style reminder, a standing rule). It is never
  saved into the conversation.
- **Saved prompts**, under the two, keeps the pairs you like (**Save this
  prompt and tail…**, with a name of your own) and puts one back in a click,
  system prompt and tail together, in New simple chat, in Chat with them…
  (Your characters) and in Setup. A prompt saved with a blank tail empties
  the tail; one saved before SealedLore kept tails leaves it as it is.
  Saving those of a chat kept in memory only asks first: saved prompts are
  kept in SealedLore's settings on this computer.
  - One comes with SealedLore: **Roleplay**, for playing a scenario you
    describe in your first message. It tells the model to address you as
    "you", not to shy away from dark or violent situations or their real
    outcomes, never to moralize, to speak and act for everyone but you, and
    to answer in no more than two concise paragraphs; its tail says the
    first, the fourth and the fifth again after every message. Its two texts are among SealedLore's own (File → Prompts
    (advanced)…, under Simple chat).
  - Saving offers the name of the prompt you put in the boxes, so a prompt
    you have changed is saved over the old one by pressing OK and answering
    the question, or as a new one by typing another name. A chat's Setup
    knows the saved prompt the chat still has word for word. Saving your own
    under the name Roleplay puts yours in place of the one that comes with
    SealedLore, until you forget yours.
- **A chat can have private scenes**, as a story can (see "Private
  scenes"). The **Private scene** button beside the message box sends what
  you write next to your private model (Settings → Private) and to nothing
  else; the chat's own model sees none of it. Beside it you choose whether
  the scene is **Kept in memory** (gone when the app closes) or **Kept on
  disk**; a chat kept in memory only keeps its private scenes in memory too,
  so it doesn't ask. **End private scene** has the private model write a
  summary for you to approve, change, or do without; what you approve joins
  the chat, marked as the summary of a private scene, and is all the chat's
  model ever reads of it. While a scene is open, Settings and switching to
  another chat or story are paused. A chat on a TEE model has no Private
  scene button: all of it is private already.
- **On a NanoGPT `TEE/` model** the chat is private as a private scene is:
  the enclave is attested when the chat opens, and again before a message
  once that is 15 minutes old (unless Check TEE models is off
  under Settings → Private, which the model button then says), each reply is
  checked against the record the attested key signs and marked with what the
  check showed (see "Private scenes"), every call (summaries and
  picture prompts included) goes to that model, and the chat can move only
  to a model at its own level of privacy or higher (see the table under
  "Private scenes"). The text still passes NanoGPT's gateway, as a private
  scene's does, unless the model is a `private/` one, one on Tinfoil's own
  API, or one of Chutes' `-TEE` models (preliminary): then it is end-to-end
  encrypted (see "Private scenes"). A `private/` or Tinfoil chat moves only to
  `private/` or Tinfoil models; a `TEE/` or Chutes `-TEE` chat to any of those
  four. A move to another service is noted
  under the chat's latest message ("The chat moved from … to …"), kept as the
  chat is (an in-memory chat's in memory). The chat stays as private as it
  was made: if its endpoint is later edited to another address, or removed,
  it sends nothing (its summaries and picture prompts included) and says so
  until the endpoint is set back or the chat is closed, and Settings asks
  before saving such a change. A private scene kept on disk is held the same
  way when it is opened again with Settings → Private pointing elsewhere: it
  sends nothing until it moves to a model as private, or ends; where it would
  be as private on the new server, until you say to carry it on there.
- **Where a chat is kept** is asked when it starts, on any model: **On
  disk**, like any story, or **In memory only**. Nothing of an in-memory
  chat is written on this computer, not even its log, and it teaches the
  settings nothing (changing its model doesn't change your default). It
  isn't in the Stories list, and closing it asks first, since it is then
  gone. Its pictures are kept in memory with it (reference pictures and the
  background too). To keep anything, write it out first: **Story → Export →
  Story backup…** (the whole chat, its pictures and costs), Markdown, or
  **Media → Save all…** for the pictures and videos (it can't be restarted or
  made a scenario, so those aren't offered). File → Import… of such a backup
  asks whether to open it in memory again, writing nothing, or save it as an
  ordinary chat. In memory only is about your computer, not the model: on an
  ordinary model the provider still receives every message (on NanoGPT, your
  account's data retention setting applies there).

## Playing from your phone

Phone access lets a phone play the stories and chats you choose, from Tor
Browser, wherever the phone is, while SealedLore runs on your computer.
SealedLore runs its own tor and gives your computer an onion address, so
there is nothing to set up on your router, no port is opened, and there is
no account or service in between. It is off until you turn it on, and while
it is off nothing of it runs, listens or can be reached. For now it works on
Linux.

The phone needs **Tor Browser** (from the Tor Project, through Google Play,
F-Droid or torproject.org), at its Standard or Safer security level: the page
needs scripts, which Safest turns off.

**Turning it on.** **File → Phone access** turns it on for as long as
SealedLore runs. A small onion then shows in the status bar with what tor is
doing: "Phone: connecting 45%" while tor joins the Tor network (usually ten to
thirty seconds, now and then a few minutes), then "Phone: ready", or
"Phone: 1 connected" while a phone is playing; a click on it opens the phones
and stories. Unticking File → Phone access stops tor and closes every phone's
connection, and so does quitting. To have it start with SealedLore, tick
Settings → Phone → Turn phone access on when SealedLore starts (off unless you
tick it); Settings → Phone → Say when a phone connects shows a notice when
one does.

**If tor is out of date.** Tor checks its own version against what the Tor
network recommends. If it is behind, the sign adds "tor out of date" and File →
Phone devices… says what to do. Phone access keeps working, but that tor may be
missing security fixes: a newer SealedLore brings a newer one, and running from
source, you update the `tor` you installed.

**Choosing what the phones see.** Nothing is shared until you choose it. Tick
the stories under **Stories on your phones** in **File → Phone devices…**, or,
while phone access is on, right-click a story in the Stories list and tick
**Share with phone**; a shared story's row then says "on your phones". A
phone lists and opens only those, and gets nothing at all from any other:
while the desktop has a story open that isn't shared, the phone says only
"The story open on the desktop isn't shared with this phone", not even its
title. What is shared is kept on this computer, not in the story, so a
backup, a copy or a scenario of it starts out unshared. A memory-only chat
can be shared from the same list for as long as it is open, and that choice
is never written down.

**Pairing a phone.**

1. On the phone, open Tor Browser and let it connect.
2. On the computer, open **File → Phone devices…** and choose **Pair a
   phone…**. It shows a QR code, the link it holds, and **Copy link**.
3. Scan the code with the phone's camera, tap **Copy**, and paste the link
   into Tor Browser's address bar. (The camera opens links in the phone's
   usual browser, which can't reach an onion address, and Share doesn't offer
   Tor Browser.) A code works once, for five minutes, and closing the window
   ends it.
4. On the phone, give it a name and tap **Connect**. The computer asks
   whether to allow the phone and shows four digits: allow it only if the
   phone shows the same four (Enter or Esc refuses; allowing takes a click on
   **Allow**).
5. Bookmark the page the phone then shows (⋮ menu → ☆) and tap **I've
   bookmarked it**. **The bookmark is the phone's login**: Tor Browser forgets
   its pages when it closes and has no "Add to home screen", so open the
   bookmark each time you play. Whoever has the bookmark can play what you
   share, so keep it like a password.

**Playing.** The phone shows the story open on the desktop, and the two stay
together: a turn from either shows on both, and the passage is written on
both at once. Under the box are **Speaking as**, the length, and behind
**More** the outcome and, when a roll applies, the roll and its difficulty;
everything else (who you play, who the model may voice) is the desktop's
composer's. Send becomes Stop while a passage is written, and a turn sent
while the reads after a passage finish waits to go (Queue). Under a passage
are ‹ › for its takes, and under the latest **Regenerate**, **Roll again** (when
it was rolled) and **Continue**, which writes more of it onto its end (the
length under the box says how much). **Regenerate with a note…**, beside
Regenerate, opens a box under the passage for a few words on what the new take
should do differently, as ⋯ → Regenerate with a note… does on the desktop;
left blank, it is a plain Regenerate. **Change this passage…** (in a chat,
**Change this reply…**), under any passage the desktop offers it on, opens the
same kind of box for what should change; the passage is then written again
where it stands, and the result is a new take in its place, with the one you
had a ‹ away. A change that is stopped, or comes back empty, leaves the
passage as it was, and the phone says so. **Suggest…**, behind **More** (in a
chat, beside Send), asks for a few things you might write next and lists them
above the box, on the phone that asked and nowhere else; touching one puts it
in the box to change and send yourself (it asks first if the box holds
something), and nothing is ever sent or kept from them. With the desktop's
View → Characters above the box you type
in, the phone shows who is in the scene at the top of its box, and with
Characters on each passage, small pictures over each passage (in a private
scene, only once you choose to see it). The ☰ menu lists the
shared stories (opening one opens it on the desktop too), the story's
branches, and **Forget this phone**. Pictures in the story show small, and
whole when tapped.

Some things wait for the desktop: while a question is open there (a summary
to approve, say), the phone says "The desktop is waiting for an answer". A
private scene is begun and ended on the desktop, and while one is open the
phone can't open another story. When a private scene ends, the page clears
what it held of it: suggestions asked for in the scene, a turn that came
back, and anything typed while it was open. Something asked for from a
phone that fails (the endpoint is down, say) is said on the phone, and on the
desktop in the status bar and under the story's latest message, marked ⚠: it
opens no dialog there, so the phones can go on with nobody at the computer.
And if another story has been opened on the desktop before the page caught
up, what you send is refused rather than sent into that story: the page says
so, shows the story that is open now, and keeps your text in the box. A page
left open from before SealedLore was updated is asked to reload first.

**Private scenes, memory-only chats and private models** can be played from
the phone if their story is shared, and the computer asks first when you
share a story or chat that holds any of them, open or not (a story whose
every model is an end-to-end encrypted one counts, as a chat on such a model
does), and again when you begin a private scene in a story that is already
shared and holds none yet: **No** there takes the story off the phones before
the scene begins. But whatever a phone shows is on that phone: Tor Browser and
Android may keep it (the open tab, screenshots and the recent-apps preview,
what the keyboard learns, backups), and SealedLore can't promise for a phone
what it promises for your computer. The first time the page reaches
something private it says so, full screen, and shows it only after **Show
it**; **Not now** leaves a placeholder you can tap later. That holds for a
Question asked or a picture made in a private scene too, wherever it sits in
the story.

**Phones you no longer want.** **Revoke** beside a phone in **File → Phone
devices…** cuts it off at once; its bookmark stops working. **Forget this
phone** in the phone's own menu does the same from the phone (delete the
bookmark too). **New address…** gives your computer a new onion address and
forgets every phone, so each one has to be paired again: for when you think
a bookmark has got out. **Details** there shows tor's own latest messages.
Wrong logins and wrong pairing codes never lock your own phones out or keep
you from pairing; when there are many, the status bar says so.

**Why the link starts with http://.** An onion address is a key: tor finds
your computer by it, checks that it is talking to the holder of that key, and
encrypts everything from the phone to your computer. Tor Browser therefore
counts it as a secure page. A certificate would add nothing but a warning
page every time. SealedLore answers only requests made to its own onion
address, and everything but the page itself and pairing needs the phone's
login.

**Tor itself.** The AppImage brings tor (the Tor Project's own package for
Ubuntu, with the libraries it needs). Run from source, SealedLore uses the `tor` program on your `PATH`
(see [System packages](#system-packages)); `SEALEDLORE_TOR` names another.
Either way it runs its own copy, with its own settings and its state in the
data folder's `phone` folder, never the tor service your system may run.

## The context budget and archiving

![What the storyteller sees: a chapter summary standing in for archived prose, then the recent passages word for word](screenshots/as-sent-view.webp)

The **Context budget** (File → Settings → Context, with a story open) is how
many tokens the storyteller's whole prompt may use each turn: the rules,
world, cast and chapter summaries as well as the recent story word for word.
When a prompt reaches it, the oldest whole chunk of
the story — ten exchanges by default — is summarised into a chapter, and the
chapter stands in for that prose from then on.

Archiving doesn't stop the moment the story fits again. It keeps taking whole
chapters until the prompt is down to **Archive down to**, 50% of the budget by
default, and then leaves the story alone until the budget is reached again.
Stopping at the budget line left only a few hundred tokens of headroom, so the
next few turns crossed it again and each of those paid for another summary and
another full re-send of the cached prompt. On a 216-turn test story at a 35,000
budget, stopping at the line bought 6 quiet turns; going down to half buys 31.
The same prose is summarised either way — just in fewer, larger runs.

The rest of **Settings → Context** applies to every story:
- **Cast cards may take** (15% of the budget): the room the cast's cards have in
  every prompt, as a share of the story's budget or a fixed number of tokens.
  Past it, the largest cards are sent condensed (see "When the cast's cards
  don't fit").
- **Archive automatically when the budget is reached** (on): chapters are
  written in the background as the story nears its budget, so no turn waits
  for them. Off, a banner offers to archive once the prompt is over budget,
  and the oldest turns are left out until you do.
- **Keep a story ledger beside the chapters** (off): a point-form record,
  updated with each chapter, of how people stand with each other, who knows
  what, open promises and where things stand. It keeps quiet facts that
  summaries lose, for about 1,200 more prompt tokens and one more call a
  chapter.
- **Head a plot story's chapters with their days** (on): each chapter of a
  story with a plot is headed with the story days it covers.
- Under **Chapters and recall (advanced)**: **Turns per chapter** (10),
  **Archive down to** (50%), **Summary length (words)** (250), and the recall
  settings below.

An archival run summarises several chapters in a row, and the status bar names
each one as it lands. If the budget is too small to hold the story even fully
archived, it says that instead of spending every turn trying: a long story's
fixed parts — the rules, world, cast and the chapter summaries themselves — can
be several thousand tokens before a word of recent prose is added.

**Editing what has been archived.** Any message can be edited, archived or
not. An edit to a message that is still sent word for word simply goes as it
is. An edit to an archived message, or another take swapped in under a
chapter, marks that chapter stale, and a banner names it. Nothing is rebuilt
until you press **Rebuild affected summaries** (or **Rebuild** in **Story so
far**), so make all your edits first. The rebuild runs in the background while
you keep playing: the old summary is sent until the new one is in, and the
mark goes then. If you edit the same chapter's messages again meanwhile, that
summary isn't used and the chapter stays marked for another rebuild.

**Parts.** Once the chapter summaries take a fifth of the budget, the oldest
are merged into one part at about half their length; the newest three stay as
they are. Edit or rebuild a chapter inside a part and the part is taken apart,
its chapters sent instead until the next merge. Tick **Keep as written** on a
chapter in **Story so far** to keep it out of every merge: it is sent as it is
however long the story grows, and merging goes around it. A chapter you have
edited by hand is merged like any other unless you keep it.

**Recall.** A part is shorter than the chapters it stands for, so detail goes.
When you ask a Question, the two chapters most about it are brought back into
the storyteller's prompt in full. They are found by the words they and their
archived passages share with your Question (rarer words count for more) and
by your embeddings model; without an embeddings model the words alone do it.
The first time takes a few seconds while the chapters are read. What a
Question brought back stays in the storyteller's prompt for your next few
turns on that branch (**Keep a Question's recall for**, Settings → Context;
three by default), so the story keeps to what you were just told. **Recall
earlier detail** (Settings → Context) can also search the archived passages
themselves (slower the first time: about 25 seconds for a 250-exchange
story), or recall for every story turn as well. In testing, turns seldom
needed it, and it sometimes brought an old state back as though it were
current, so it is off there unless you choose it. **Story so far** shows what
the last turn or Question recalled, what it kept from a recent Question, and
what came next in line.

## The terminal client

A terminal client for the engine: the same stories, without the window.
`--mock` needs no endpoint or API key:

```bash
sealedlore new "The Sundering" --model anthropic/claude-sonnet-4.5
sealedlore list
sealedlore chat <story-id> --mock
```

Inside the chat REPL, `/help` lists every command: among them `/hold` (play
a character), `/present`, `/scene`, `/where`, `/privacy` (who can know what
happens here), `/speaker`, `/ooc`, `/mode`, `/dice`, `/len`, `/style`,
`/regen`, `/undo`, `/ask`, `/review`, `/inspect`, `/budget`, `/summaries`,
`/archive`, `/lore`. The length presets are named as in the app, with
`adaptive` for "Match my turn". `/cast` and `/lore` list, and `/hold`,
`/speaker`, `/npc`, `/begin` and `/present` take by name, only who and what
the story has shown, unless **Show plot** is ticked in the app. `sealedlore
list` also names a story saved by a newer SealedLore, which this version
won't open, and where the terminal can't show a character it prints a `?` in
its place. A story the app left inside a private scene
stays in it: the terminal sends nothing to the scene's model and refuses,
saying why, whatever the window refuses during a scene (`/undo` takes back
only the scene's own messages); end the scene in the app. To talk to a real
endpoint:

```bash
sealedlore configure --api-key <key> --model anthropic/claude-sonnet-4.5
sealedlore chat <story-id>
```

## Where your data goes

Nothing leaves your machine except what the features below send, and every
endpoint must be `https://` (plain `http://` is accepted only for a server
on this computer or your local network: `localhost`, a private address such
as `192.168.1.10`, or a `.local` name; a proxy is never used for these).
Requests to anywhere else go through the proxy your environment sets
(`HTTPS_PROXY`, `HTTP_PROXY` or `ALL_PROXY`, less what `NO_PROXY` names), an
end-to-end encrypted model's sealed requests included. The
one exception the other way is phone access, which answers
phones over plain `http://` on its onion address, where tor encrypts the
whole way (see [Playing from your phone](#playing-from-your-phone)). An API
key (or a password written into the address, `http://user:password@…`, which
goes with every request) sent over plain `http://` to another machine, even
one on your own network, can be read by anyone on that network, a café's or a
hotel's Wi-Fi included, so Settings asks before it saves one there, or sends
one there before Save (Choose, Test speed…, Test attestation and Detect use
the keys as typed), and `sealedlore configure` warns; one sent to this
computer itself (`localhost`, `127.0.0.1`) never leaves it. SealedLore has
no telemetry, update check or crash reporting of its own (see
[No telemetry](#no-telemetry)).

**Seeing every call.** **View → AI calls this session…** lists every call
SealedLore has made to a model since it started, newest first, and keeps up
while it is open: what it was for (a passage, a scene read, a chapter, a
picture…), the model, the endpoint and its host, and any NanoGPT route asked
for (a host, or the fastest or cheapest), how its content travelled (end-to-end
encrypted, and to which service, with the reply opened by the attested key; a
TEE model; or HTTPS only, where the provider can read it), the tokens sent and
received (with what was read from the cache), how long it took, its cost and
whether it finished. A cost the endpoint stated is shown as it is; one it
didn't is estimated from the model's listed prices and marked ~; with neither
it says so. Nothing that was said is kept there, and the list is in memory
only, gone when SealedLore closes: **Clear** empties it, **Copy** copies it as
text. Calls a private scene or a memory-only chat makes are listed too, by
model and cost alone, like the rest.

- **The chat endpoints** (Settings → Endpoints) get every prompt: the world,
  cast, lore, the recent story and your turn; the chapter summaries, scene
  and plot reads, character scans, settings reviews and image prompts made
  from the story; and a request for each one's model list when a price or
  the model picker needs one. Each call goes to the endpoint its model
  names, with that endpoint's key alone.
- **The embeddings endpoint** (Settings → Lore, off by default; nothing at
  all when Made by is this computer) gets the lore
  entries and a query built from the last few passages, and, for recall, the
  chapters merged into parts (and the archived passages, if recall is set to
  search them) and your Question or turn when recall searches for it. Its key is only
  filled in from the chat key when it is the same host. A large lorebook's
  picks also go to the chat endpoint (the lore model), or, with "Jev before
  each turn", to its `/decisions` route with the lore and recent story.
- **The image endpoint** (Settings → Images; by default the chat
  endpoint's host, or a server of your own, ComfyUI or AUTOMATIC1111 / Forge,
  where nothing leaves your computer or network) gets the approved prompt
  and the reference pictures you chose, and the picture comes back and is
  saved with the story (a reply that
  names a download link is fetched from that link, which may be a content
  network, without the key). WaveSpeed takes pictures as links, so the
  reference pictures are uploaded to it first. A redirect of a request that
  carries the prompt or a picture is never followed (it would send them on
  to wherever it points): it is said, and where it pointed. A download
  follows one, and the key never goes past the endpoint's own address. In a
  private scene the prompt is written by the private model but still sent
  there, with a warning in the dialog.
- **The video endpoint** (Settings → Video, off until it has a key) gets the
  approved prompt and the start and end pictures you chose (uploaded first
  to WaveSpeed), then is asked after the video until it is done; the video is
  fetched from the link it gives (NanoGPT's is a content network, fetched
  without the key) and saved with the story.
- **A private scene** goes to the private endpoint alone (Settings →
  Private): a local server, or a NanoGPT `TEE/` or `private/` model. Verifying
  a TEE model sends the enclave's GPU evidence, and nothing else, to NVIDIA's
  attestation service, and fetches Intel's public certificates, revocation
  lists and platform ratings (`api.trustedservices.intel.com`,
  `certificates.trustedservices.intel.com`) to check the enclave's quote.
  With **Name the provider behind each TEE reply** on (Settings → Private,
  off by default), RedPill's public record of the session that ran a reply
  is fetched from `api.redpill.ai`, directly, with the session's id alone.
  A `private/` model's attestation is fetched through
  NanoGPT and checked against Sigstore's public records and Tinfoil's latest
  release on GitHub, over https only, its checks' redirects included; what
  the app sends it is sealed first (see "Private scenes"). Everything else the
  app does with the story is paused until the
  scene ends, and only the summary you approve goes back into it. "In
  memory" keeps the scene's messages off the disk; its calls are logged
  without content, so the cost still adds up.
- **Tinfoil's own API** (preliminary: an endpoint that speaks Tinfoil, or
  Settings → Private's Tinfoil service): `inference.tinfoil.sh` alone. Its
  V3 attestation and its model list, without your key; the attestation
  carries what it is checked against, so nothing else is fetched for it.
  The messages are sealed first (post-quantum where the router offers it),
  and your key goes in a header to `inference.tinfoil.sh` alone, over a
  connection pinned to the attested enclave's TLS key. NanoGPT's `private/`
  models are attested as before (above) until NanoGPT's relay serves the
  newer format.
- **Chutes** (preliminary: an endpoint on one of Chutes' addresses, or
  Settings → Private's Chutes service): its public model list
  (`llm.chutes.ai`), without your key. An ordinary model's messages go with
  your key to the endpoint's own address (`llm.chutes.ai`, or
  `claude.chutes.ai` speaking Anthropic), readable by Chutes as by any
  provider. For a `-TEE` model: the VM images Chutes publishes and its
  instances' evidence (`api.chutes.ai`), Intel's and NVIDIA's checks as for
  TEE models; with your key, to `api.chutes.ai` alone, which instances serve
  the model and each sealed message.
- **Phone access**, off until you turn it on (File → Phone access): SealedLore
  runs its own tor, which talks to the Tor network's relays and publishes your
  computer's onion address there. The address's key is kept in the keychain
  like an API key, and tor's own state (the relays it knows) in the data
  folder's `phone` folder. Phones reach the computer only through tor, and
  only those you paired get anything, and only from the stories you share:
  their messages, pictures and what the composer offers. A phone's login is
  kept only as a hash. `config.json` keeps each phone's name, when it was
  paired and the day it was last seen, and which stories are shared. What a
  phone shows is on the phone, and Tor Browser and Android may keep it (see
  [Playing from your phone](#playing-from-your-phone)).
- **A card or a lorebook by link** (File → Import from a link…, the cast
  board and the Lore page): the link is fetched from its site (Chub's API and its
  picture host for a Chub link, RisuRealm for a RisuRealm one, the link's own
  host otherwise), which sees your address as a browser would. Only the
  request for that link goes, with no key or anything from your stories.
  A link is https, or plain http to this computer or your local network; a
  redirect is followed only over https or within that network, never from
  the internet into your network, nor from any other machine into this
  computer.
- **Token counting** uses `tiktoken`'s vocabulary, which ships with
  SealedLore, in the AppImage and in the source, so it is never downloaded.
  Only an install from a built package (`pip install .` without `-e`, which
  leaves it out) fetches it from OpenAI's public file store, into tiktoken's
  cache in the temporary folder, whenever that folder no longer has it. No
  data about you is sent. The download is given half a minute; until it is
  in (or if it fails) token counts are approximate.

On disk: settings are in `config.json` in the data folder (Help → About
SealedLore shows where). API keys are kept in the system keychain (GNOME
Keyring or KWallet through the Secret Service on Linux, Credential Manager
on Windows) and left blank in `config.json`. A computer without a keychain
keeps them in `config.json` in plain text, and so does choosing "config.json,
in plain text" under File → Settings → Endpoints → Keep API keys in (for the
command line or a test setup: `sealedlore configure --key-storage file`).
The note under each key field says where that key goes. A key already in
`config.json` from an older version moves into the keychain the first time
the window opens. A password written into an endpoint's address
(`https://user:password@host/v1`) goes the same way: `config.json` keeps the
address without it, the keychain the address as typed, and the two come
together again only while `config.json` still has that address. Taking the
password out of the address takes it out of the keychain. An address is
never shown with its password, in a message or by the command line. A key
the keychain can't give back is never deleted: when it is locked, the key
is looked for again at the next start. SealedLore never asks a locked
keychain for its password by itself: the start says it is locked, and
**Unlock keychain…** at the right of the status bar (and **Unlock…** on
Settings → Endpoints) has your desktop ask for it, once. Once you give it, the
keys are read, with no restart; Cancel the prompt and it stays locked, and
Unlock asks again. Saving Settings, or a command you type, asks too. Nothing
in the window waits for the prompt: Settings closes and SealedLore quits as
usual while it is up. A password prompt stays on the screen until it is
answered, after SealedLore has gone too, so one raised at every start would
pile up.
SealedLore gives the keychain two seconds to answer: one that is locked and
waiting for its password (a prompt you don't answer, or one nobody sees) is
taken as locked rather than waited for, so the window still opens, and a key
it didn't take stays in `config.json` until it answers again or you save
Settings. When the keychain answers that it has
no such key (deleted outside SealedLore), the app says so at every start
until you enter it again in Settings; for an endpoint that needs no key any
more, save Settings with the field left blank and it stops asking. A key
with a space, a line break or another character no API key has in it (picked
up where it was copied from, perhaps) is refused when you save it, and before
anything would be sent with it, saying so without showing the key. A key is
sent only to the place (scheme, host and port) it was saved for: change an
endpoint's address to another server and Save asks "Use the saved key with
…?" (No is the default; so do Browse…, Test speed…, Test attestation and
Detect before they send anything). With No, or an address changed in
`config.json` by hand, or `sealedlore configure --base-url` given without
`--api-key`, the key is kept but sent nowhere else, and whatever would have
used it says why; entering the key again for the new address sends it there.
A No is remembered for that address, so later saves don't ask again: under
**Keys held back** on Settings → Endpoints, each such key says where it is
for and where it isn't sent, with **Ask again…** to be asked once more.
An address in `config.json` that can't be read (damaged by hand, or one
SealedLore refuses) is never replaced by another: `https://address-needed.invalid`
stands in for it, nothing is sent there, and its key is kept until you enter the
address again, when Save asks whether the key may go there.
A key (or a password written into the address) that would go over plain http
to another machine on your network, where anyone on that network can read it,
is sent only once you have confirmed it for that machine: Save asks when you
enter one (No is the default; Browse… and the tests ask too), and a key that
was already going there before this version is held back until you confirm
it, listed under **Keys held back** with **Confirm…**, and whatever would have
used it says so. From the command line, giving the key again with
`sealedlore configure --base-url … --api-key …` confirms it. A key sent to
this computer itself (localhost, 127.0.0.1) never leaves it and is never asked
about.
The folder and everything the app writes in it are readable by your user only.
Each story keeps every request and reply in its `api_log.jsonl`, so a story
backup (Story → Export → Story backup…) carries every prompt sent for it; a
scenario export carries only the setup. If the app ever crashes outright,
`crash.log` in the same folder gets the program's stack at that moment (file
and function names, nothing from your stories); it stays on your machine,
for you to send along with a bug report if you choose. The app also tells
the system not to keep a core dump of it (a copy of its memory), the command
line as well as the window, so a crash never writes a memory-only chat or
scene anywhere. On Linux, choosing a file or folder in the app leaves the
desktop's list of recent files as it was: on GNOME, Cinnamon and the other
desktops where the app's file dialog is GTK's, that dialog adds everything
chosen in it to `~/.local/share/recently-used.xbel`, which every program can
read, and the app puts the list back, byte for byte, a moment later, also
where GTK writes it before your choice reaches the app, as a name typed into a
Save dialog can. A change another program makes to the list in the quarter of
a second around your choice is lost, as GTK's own write would lose it. Nor do
its dialogs write the folders they visit into `~/.config/QtProject.conf`, the
settings every Qt program shares: they remember folders only until the app
closes, in a folder of the app's own in your session's runtime folder, which
the next start removes if a crash left it. Swap
and hibernation are the system's own and outside the app's reach: the system
may write the app's memory there, a memory-only chat or scene included. An
encrypted disk, or encrypted swap, covers them. On Linux you can also turn
swap off while you use the app (`sudo swapoff -a`, then `sudo swapon -a`
afterwards); turning it off moves what is already in swap back into memory, so
it needs enough free RAM. The app can't lock its own memory against swapping
instead: an ordinary user may lock only a few megabytes (`ulimit -l`), far
less than it uses.

### No telemetry

SealedLore contains no telemetry, analytics or crash reporting of its own:
no tracing or metrics, no crash or error reports, no usage pings, no update
check. What it does about the libraries it uses and the computer it runs on:

- **Every request says only "SealedLore".** That is its User-Agent, naming
  no library, Python, operating system or version, and the headers some
  libraries add to describe your computer and themselves (an OpenAI-made
  client's `X-Stainless-*`, Google's `X-Goog-Api-Client`) are taken off.
  That holds for the Tinfoil and Sigstore checks of a `private/` model too:
  the Tinfoil library's own `Tinfoil-SDK` headers are taken off its
  requests, and Sigstore's updates of its trust records go as "SealedLore",
  not by their libraries' names and versions.
- **Switches are taken out at every start**, before anything but Python's
  own library is loaded: every environment variable that can turn telemetry
  on (OpenTelemetry's `OTEL_…`, Sentry's `SENTRY_…`, and the like). The
  usual off switches are set in their place (`OTEL_SDK_DISABLED=true`,
  `DO_NOT_TRACK=1`, `HF_HUB_DISABLE_TELEMETRY=1` and others), for SealedLore
  and for the programs it starts (its tor, for phone access). Where
  OpenTelemetry's library is installed, its tracing, metrics and logs are
  set to its do-nothing ones, which OpenTelemetry lets be set only once.
  pydantic,
  which SealedLore builds its data with, loads no plugin (Logfire's is one).
  A crash reporter the system's Python installs for every program (Ubuntu's
  apport, Fedora's ABRT) is set aside for Python's own, so an error is never
  handed to it.
- **It won't start with known telemetry code loaded into it.** Something on
  the computer can load code into every Python program before the program's
  own (a `sitecustomize` module, a `.pth` file, or `PYTHONPATH` naming one, as
  `opentelemetry-instrument` does). If that code is OpenTelemetry's or
  another tracer it knows, or sets Sentry up, SealedLore stops at once and
  says what it found, on the terminal (the window doesn't open). Sentry's library
  merely installed (some systems' own Python carries it) is no reason to
  stop.
- **What it opens for you keeps your own settings.** A link in your browser,
  a folder in your file manager, a video in your player: on Linux these
  are opened with your environment as it was before SealedLore changed its
  own, so a setting you made for your own programs (an `OTEL_…` for your
  own tools, say) still reaches them. Only the programs SealedLore runs
  for its own work (its tor, its file reader, Tinfoil's verifier) get its
  switches. On Windows, which opens them for SealedLore, they get its
  switches too.
- **On Windows**, ONNX Runtime, which runs the built-in embeddings model, is
  told not to log usage events to Windows' own telemetry.
- **The AppImage's build checks that no known reporting package ships**,
  and stops if one would.

To check, run `sealedlore check-telemetry` (from the AppImage,
`./SealedLore-*-x86_64.AppImage cli check-telemetry`). It says "SealedLore
found nothing that would send telemetry", or lists what it found, and ends
with 1 if it found anything. It checks only the copy it runs in, as it
runs: it can't prove that nothing else on the computer reports.

**What SealedLore contacts without being asked each time.** None of it is
telemetry: each fetches or checks something a feature you use needs, and
tells the service no more than your address, the time, and, where said,
your key.

- **At start**: nothing, unless phone access is set to start with
  SealedLore (its tor then joins the Tor network).
- **Opening a story or a chat**:
  - for a model routed to one NanoGPT host, that host's prices, from
    NanoGPT without your key;
  - a chat on a TEE or end-to-end encrypted model, or a story left in a
    private scene kept on disk, is attested: its attestation, with your key
    where the service asks for it, and what it is checked against (Intel's
    certificates and NVIDIA's attestation service for a TEE model; for a
    NanoGPT `private/` model, Tinfoil's latest release and AMD's or Intel's
    keys through Tinfoil's proxies, and Sigstore's public records);
  - a video still being made is asked after until it is done;
  - cards too large for the cast's room are condensed by the authoring
    model, and with embeddings on, the lore's vectors are made: both send
    story text, to your own endpoints.
- **While you play**:
  - each chat endpoint's model list, at most once a session, when a
    model's facts or a reply's price are needed (NanoGPT's public list
    without your key);
  - the side calls made from each passage (scene and plot reads, the lore
    picker, chapters, merges, character scans), to your own endpoints;
  - after each reply from a TEE model, its signed record; and the model is
    attested again: a TEE model once its attestation is 15 minutes old, a
    `private/` model once it is 5 minutes old, Tinfoil's own API every 5
    minutes (its model list every 10), and Chutes is asked which instances
    serve the model before requests (its lists hourly).
- **Following something you did**: a picture or video is downloaded from the
  link its service gives, and WaveSpeed is asked how one is coming along;
  opening Settings, or a picture or video dialog, fetches the model lists
  it shows.

### On Windows

Everything sent over the network is the same on Windows: HTTPS only, the TEE
checks, and the sealing of end-to-end encrypted models. What differs is
what the app can promise on the machine itself.

- **The data folder is yours alone.** `chmod` means nothing on Windows, so
  the app gives the folder its own permissions instead: your account and
  SYSTEM, nobody else, carried down to every file in it. Administrators can
  still take ownership of it, as root can read anything on Linux.
- **A crash can leave a copy of the app's memory.** Linux can be told to
  keep no core dump; Windows can't, reliably. After a crash, Windows Error
  Reporting may save a dump, or send one to Microsoft, and it can hold part
  of a memory-only chat or scene. The app turns off the crash dialog, but
  not the report. To stop it, turn Windows Error Reporting off (or set
  `HKEY_CURRENT_USER\Software\Microsoft\Windows\Windows Error Reporting`
  `Disabled` to 1). The app won't change the registry for you.
- **Other programs you run can read the app's memory.** On Linux the app
  blocks this; Windows has nothing equivalent.
- **Memory can reach the disk**, as swap can on Linux. Windows writes memory
  to `pagefile.sys` and `hiberfil.sys`, which are unencrypted without
  BitLocker or Device Encryption. With Device Encryption on, its recovery key
  is usually stored in your Microsoft account.
- **Screen capture: private windows are left out.** While a private scene or
  a TEE or end-to-end encrypted chat is open, the window is kept out of
  screen capture. That covers Recall on Copilot+ PCs, screenshots, screen
  recordings and remote-desktop viewers: they show whatever is behind the
  window, as if it weren't there, and so will your own screenshots. The
  private summary dialog, and the picture dialog during a scene, are kept
  out too. This needs Windows 10 version 2004 or later.
- **Copying: some copies stay out of clipboard history.** Copy prompt and
  Copy review mark what they copy to be left out of clipboard history
  (Win+V) and the cloud clipboard. Text you select and copy with Ctrl+C is
  not marked, so turn off clipboard history if that matters.
- **OneDrive may upload exports.** Documents and Desktop are often synced
  to OneDrive. A story backup holds every prompt sent for the story, so
  save it somewhere that isn't synced if that matters.
