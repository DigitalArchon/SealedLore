# SealedLore

A Linux and Windows application for AI-driven roleplay with many characters
in an open world, with a number of particularly useful features.

![The start page: five sample stories, each with its picture and a line on what it is, and below them the ways to start a story of your own and Your characters](docs/screenshots/start-page.webp)

> [!NOTE]
> Everything you write, and the story it belongs to, is sent to the model
> endpoints you choose, and can be read there unless the model is a private
> one (see [Privacy](#privacy)). Stories are written by language models,
> which can be wrong or contradict themselves, even when they sound sure. A
> pay-as-you-go provider charges for every call: set a spending limit with
> yours.

Free software under the AGPL (see [Licence](#licence)). Bug reports and pull
requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md), and report a
security problem privately as [SECURITY.md](SECURITY.md) says.

## What is settled and what is still a trial

Simple Chat is complete, and the most settled part of the app. While simple
by design, it offers features useful to basic roleplay chat: auto
summarization, branching, easy creation of pictures and videos, chats kept in
memory only, and swapping mid chat to a private model, end-to-end encrypted
(NanoGPT's `private/` models) or in a TEE. All those are working properly and
I don't expect many changes to this mode.

Starting a full story from scratch or from a premise is also fully functional
and works well. Most updates to this mode will be improved prompting,
tweaks to features to get better responses and so on. Nothing is broken,
but improvements will come regularly.

Stories with a human authored plot. This also works quite well at the moment,
most improvements here will be related to better integrating the plots into
the story. Making it more natural, more consistent, etc. As above, nothing
is broken, but there are definitely improvements to be made here.

A few newer features are still trials, and may change more than the rest:
characters played by their own model, playing a story's parts with your own
characters, and Tinfoil's own API and Chutes as
end-to-end encrypted services (preliminary, first run with an account in
November 2026). Playing from your phone works on Linux only, for now.

I removed the mapping and Visual Story modes in version 2.5 (see the
[changelog](CHANGELOG.md#new-in-version-2)), to release later as a separate
game once they are fun to play; this app stays focused on text based roleplay.

## New in version 3.6

- **Kitani beside NanoGPT**: the welcome offers Kitani as well (**Set up
  Kitani…**), with a generous free tier for new users, some open models and
  no card needed. The free tier takes about 32,000 tokens a request, so a
  story's budget goes under it, and free requests go to OpenAI for a
  content check before a model sees them: less private than paying.
  Settings → Endpoints has **Add Kitani** beside **Add Tinfoil** and **Add
  Chutes**.
- **Each service has its own recommended models**: a new setup on Kitani,
  Tinfoil or Chutes starts with models chosen for it, and **Use recommended
  models** says whose it fills in.
- **Play a story with your own characters**: a plot can let a player put one
  of their own characters in a part, its lead or anyone it marks (`swap:
  yes`, with a `part:` the player is told). At Start, **Play it with your own
  characters** swaps one in from Your characters, a card file or a link, and
  **Your characters in their parts** gives each a backstory for how they came
  to be there, written yourself or drafted by the AI for you to edit.
  Doomsville's town doctor is a part to try it with.
- **Names and pronouns that follow whoever plays the part**: a plot can
  speak of a swappable character in placeholders (`{Elena}`, `{Elena:they}`).
  In the plot editor, give them a **Gender** and press **Convert to
  placeholders…**: it finds their names and pronouns through the plot, each
  sentence ready to correct before it is made. Swapping your character in
  then asks whether they are a man or a woman.
- **Add from…** in the plot editor brings in characters from Your
  characters, entries from Lorebooks, and the cast, places and lore of other
  stories, as copies with their pictures.
- **Parts the player fills** (3.6.0rc1): a plot can leave a part for the
  player's own character, the one they play or a partner they meet (`swap:
  ask`). At Start they choose one of their characters, bring in a card, or
  **Describe them yourself…** with a name and a few lines; a part left to the
  story is made up by the AI, and shown before the opening to change or
  **Make up another**.
- **Choose where you begin** (3.6.0rc1): an opening of `location: one of …`
  offers its places at Start (**Begin at**, each with its description); the
  others are left out of that story for good, with every event that needed
  them. In the plot editor, the Opening page lists what each start leaves
  out, each event a link to its page.
- **Link words to a character** (3.6.0rc1): in the plot editor, select words
  such as "your" or "the player" and right-click **Link to a character…**:
  they are filled in for whoever plays the part, and the sentence is shown as
  it will read.
- **Ready for a stable release** (3.6.0rc1): a story whose file of messages
  is lost or damaged opens from its backup and says so; Help → **User
  manual** opens the manual of the version you run; AppImage updaters offer
  only stable releases from now on (betas and release candidates are
  published as pre-releases), and an install from source takes the release's
  own tag; when Kitani's free tier refuses a request for its size, the
  failure offers to lower the story's budget to fit; and NanoGPT's Private
  Mode works at api.nano-gpt.com too.
- **Tinfoil's new attestation, and no telemetry** (3.6.0rc2): Tinfoil's own
  API is checked with Tinfoil's V3 attestation, on your computer, and its
  messages are sealed post-quantum (ML-KEM-768 with X25519) where Tinfoil
  offers it; NanoGPT's `private/` models are checked as before until NanoGPT
  serves the new format. SealedLore has never sent telemetry; it now
  closes the known ways a setting or code from outside could switch on the
  reporting built into the libraries it uses, sends every request under its
  own name alone, and refuses to start with known tracing code loaded into
  it;
  `sealedlore check-telemetry` reports what it sees in the copy you run. A
  run from source no longer downloads the token vocabulary, and the
  libraries with security fixes are updated.
- **A long review, and what it fixed** (3.6.0rc3): Chutes' TEE models work
  again, and an honest TEE reply through NanoGPT is no longer said to be
  changed; what couldn't be saved is kept and tried again, with a note that
  says so; a file or a network share that hangs no longer holds the window;
  more of a video's hidden data goes, where a phone's clip was shot
  included; and the private DeepSeek model and Chutes' plot model are the
  ones those services offer now. **If your settings name
  `private/deepseek-v4-1-flash` on NanoGPT, or DeepSeek V4 Flash on Chutes,
  choose the new one in Settings → Models.**
- Phone access runs tor 0.4.9.18 (the release notes for
  [3.6.0b1](https://github.com/DigitalArchon/SealedLore/releases/tag/v3.6.0b1),
  [3.6.0rc1](https://github.com/DigitalArchon/SealedLore/releases/tag/v3.6.0rc1),
  [3.6.0rc2](https://github.com/DigitalArchon/SealedLore/releases/tag/v3.6.0rc2)
  and [3.6.0rc3](https://github.com/DigitalArchon/SealedLore/releases/tag/v3.6.0rc3)
  list everything).

What versions 2, 3 and 3.5 brought is in [CHANGELOG.md](CHANGELOG.md), and every
release's notes are on the
[releases page](https://github.com/DigitalArchon/SealedLore/releases).

## What it does

### Pictures of places

A story can keep a picture of each place it goes to: the place itself, as it
is now, with nobody in it. **Picture of this place…** above the story (and
under Story) has the storyteller's prompt writer describe the place the scene
is at, you check the prompt, and the picture is drawn (FLUX.3 Klein by
default, about a cent); it goes on the place's lore entry, made for it if
there is none, and stands behind the story's text while the story is there.
Come back later and the picture is back. When the place has changed (a bar
after a fight, a house after the fire), **New picture of this place…** draws
it again from the last picture, so it is the same place with the change
shown. Every picture stays on the entry and in Media. Settings → Images →
Place pictures turns the background off; the pictures stay.

### Privacy

The "Sealed" in the name refers both to the plots (see below) and to how the
application handles your chats. It supports NanoGPT's end-to-end encrypted
private models, as well as their standard TEE models (most of them attested
only partially for now: see below) and local servers. But that alone isn't
that special.

What makes it more useful is that you can switch from your usual model to a
private one seamlessly, mid-story, and nothing from the private scene reaches
your usual model except a summary you approve.

Let's say you're using Claude Sonnet for your roleplay, as it is one of the
best models for prose. Then your story goes somewhere Sonnet may not handle,
or somewhere you simply want to keep private. At that point you can start a
private scene on an end-to-end encrypted model like GLM 5.3. The private
model picks up the story where it is (if the story is too long for it, your
usual model can first condense it into a summary), and you carry on with the
private model. When you are done, you end the private scene: the private
model summarises it, keeping anything intimate or sensitive vague and safe
for work, and shows you the summary. You can drop it, change it or approve
it, and the approved summary is added to your main story. You then continue
with the smarter model, and all it knows of that part are the key plot
points, without the material that might cause refusals.

A simple chat can do the same: the Private scene button holds the next part
of the conversation on your private model, and the chat's own model reads
only the summary you approve.

Of NanoGPT's models, the end-to-end encrypted `private/` ones are the
stronger choice. A `TEE/` model's text still passes NanoGPT's gateway in the
clear, and for now some of what its checks should prove can't be checked
through NanoGPT. For most of them what is attested is RedPill's TEE gateway,
which passes each request on to the provider that runs the model: that
provider is the gateway's word, not something the app checks, so the app
counts them as attested only partially. The app says
what was attested and what fell short on the model button and under each
message, attests a TEE model again before a message once 15 minutes have
passed, and refuses the TEE models it can't attest at all.

Two more services work the same way (preliminary, first run with an account
in November 2026). **Tinfoil's own API** (Settings → Endpoints → Add
Tinfoil) seals every message on your computer to Tinfoil's attested router,
as NanoGPT's `private/` models do, with no relay in between: attested with
Tinfoil's newer (V3) attestation, checked on your computer, and sealed
post-quantum (ML-KEM-768 with X25519) where the router offers it, as it does
now; the model button and each reply say which. **Chutes**
(Add Chutes) is an endpoint like NanoGPT for all its models, and its `-TEE`
models are always end-to-end encrypted to one Chutes instance the app has
attested; their replies stream, each piece checked to come in its place.
They are only partly private: the program inside the instance that holds the
key is a closed library Chutes admits by its signature, not measured. The app
names three levels, highest (`private/` and Tinfoil), partial (`TEE/` and
Chutes `-TEE`) and not private (every other model), says each model's level
wherever it is chosen or shown, and a private chat or scene only ever moves to
a model at its own level or higher.

### Author-driven plots

The "Sealed" in the name also refers to plots written by a person (or, I
suppose, an AI) and kept hidden from the player as they play through them.
Events can trigger under specific circumstances, or at specific times in the
story.

So rather than an AI simply injecting random events to spice up a story, an
actual human can write a plot outline that reacts to what you do. A
secondary AI model follows the story to track when triggers are met: for
example, being at a set place at a set time, or how you respond to a certain
person. Things can also happen off screen: if you fail to meet an objective
by a certain date, a town can be overrun in the background, or a character
you would have met may be dead instead, and consequences may follow. A time
skip or an event you write yourself in a Direction turn moves the plot along
with it.

The plot file editor (File → Plot file editor…) lets you write your own
plots and share them, with reference pictures for their characters, places
and lore if you like (kept in a folder beside the file). It also opens a
story you already have (Story → Plot → Open in the plot editor…), everything
filled in, to write its plot or change anything else; saving makes a new
story, and the one you opened stays as it was.

If you'd rather not write one at all, the model can (Story → Plot → Write a
plot with the model…, or the last step of a new story): from the story alone,
or from what you tell it you want. The plot it writes is checked the way a
plot file is, and kept hidden from you too unless you choose to look.

### Auto-fix your story

If the AI isn't responding the way you'd like, but you can't work out which
setting needs changing, Story → Review settings with the model… has an AI
model (I recommend Opus 5.5) look over the story's settings, the model
settings and the prompts the storyteller receives. Based on your complaint, it
recommends how to fix it, and you accept or reject each recommendation.

### Character and scene consistency

It's always annoying when characters suddenly appear in a scene out of
nowhere: "listening in", "standing nearby", "listening on the radio". In a
story this is guarded against by the Scene page, which tracks who is where,
and by prompts that testing has shown do a good job of avoiding it without
breaking the story's flow. And the model never speaks or acts for your
character.

### Pictures and video

Every character can have a portrait, and every lore entry a picture, drawn
from what their cards say: the Start dialog offers them when a story begins,
and you see and can change every prompt first. A portrait can then be drawn
again, changed (older, a scar, other clothes) or shown in the scene as the
story stands, keeping the same face. FLUX.3 Klein draws them by default for
about a cent each; Seedream 5.0 Pro draws the best.

You can also have a picture of the current scene: the AI that has read the
story writes the prompt, using those portraits and any other reference
pictures you give people, places and objects. You see the whole request
before anything is sent. I recommend Seedream 5.0 Pro for this, which is the
default. Every picture and video the story has made is on its Media page.
Pictures can also be drawn for free on your own computer, by ComfyUI or
AUTOMATIC1111 / Forge (Settings → Images): nothing then leaves it.

It can make short videos of the story too (Seedance 2.5 by default), played
in place in the story, from a prompt written for video and, if you like,
starting or ending on one of your pictures. Video costs far more than
pictures, so it is off until you give it an API key of its own (Settings →
Video), and every video shows its price and waits for you to accept it.
Pictures and video can each use a different service from chat (NanoGPT,
OpenRouter, anything OpenAI-compatible, or WaveSpeed, which is preliminary:
built from its documentation and not yet tried with an account).

### Simple chat

You can also have a basic chat without the storytelling features, but still
with summarising, end-to-end encrypted models, image generation, and so on.
Start one from any of your characters, their card as its first message, and
keep the system prompts you like to pick again.

## What else it does

- **Playing**: you write as a character you can switch at any time, as
  narration, or as direction to the model; you can also ask it questions out
  of character.
- **People by their faces**: beside the story, who is here now,
  the rest of the cast and the supporting characters, each with their
  portrait; someone the story brings in without a card gets one in a click.
  Label a character's pictures by look and expression and the one that fits
  is shown as the story goes; the cast board has everyone's cards and shows
  all their pictures, gaps and all.
- **A picture style for each story**, ready-made or your own words or taken
  from a picture, with portraits head and shoulders, upper body or full body,
  and pictures redrawn in another style while keeping what they show.
- **The world and the cast**: a world bible, cast sheets with skills,
  supporting characters the story introduces, and a lorebook whose entries
  can wait, unseen by any model, until you mention them, so what hasn't
  happened yet doesn't happen early.
- **Outcomes and dice**: fiat, plausible, contested, or d100 rolls against
  the character's skills.
- **Length and style**: length presets with measured word counts, a per-turn
  override, and a style block you can edit by hand.
- **Long stories**: old prose summarised into chapters in the background and
  merged into parts as the story grows, with a prompt laid out for prompt
  caching. Edit any chapter or rebuild it in the background; ask a Question
  about something long merged and its chapters come back, for the Question
  and the next few turns.
- **Takes and branches**: regenerate any passage in place, carry the latest
  on from where it stops (**Continue**), or rewrite any earlier message as a
  named branch; a diagram shows them all.
- **Drafting**: a whole story drafted from a premise, as briefly or in as
  much detail as you like, around characters of your own if you like.
- **Every prompt yours to change**: File → Prompts (advanced)… shows every
  instruction SealedLore sends to a model, editable for one story or for every
  story, and exports or imports them as a prompt set to share.
- **Your characters**: every character you keep, outside any story, with
  every field of a SillyTavern V3 card and their pictures as a sheet of looks
  and expressions. Put them into any story, and what a story changes of them
  (a new picture, a changed description) goes back to their card, becomes a
  new version of it, or stays in that story; start a simple chat with one, or
  have a story drafted around them from your premise.
- **Lorebooks**: every lorebook you keep, outside any story, to change, export
  and start stories in, with anyone from Your characters. The people a
  lorebook describes become the story's cast or supporting characters (or are
  kept in Your characters), cut from it word for word, and its instructions
  for the storyteller are pointed out, to move into the style notes.
- **SillyTavern cards and lorebooks**: import character cards into Your
  characters (a PNG, JSON or CHARX file, or just its link on Chub or
  RisuRealm) with every file they carry, bring a card into a story, and export
  characters and lore for SillyTavern.
- **Costs**: per passage, per session and per story.
- **Routes**: on NanoGPT, choose which host serves each model (the fastest,
  the cheapest, or one you pick), and see whether the choice was followed.
  The storyteller's host can be changed beside its model, mid-story or
  mid-chat.
- **Quick replies**: models are asked to reason as little as they allow by
  default (Settings → Generation, for every story). A model that NanoGPT
  lists as reasoning by default is asked for less from its first request;
  one caught thinking at length anyway is noted under the passage and asked
  for less from then on. When a model gets slow or its writing gets worse, the
  two checks under Help → Model trouble → The model takes too long before it
  writes… and Help → Model trouble → The model's writing has got worse… see
  whether its host is to blame, compare other hosts, and let you switch host
  or mark a bad one.
- **Pictures and videos** of the story on its Media page, the videos played in
  place, and a line above the story that always says where it is kept and
  which model and route it is on.
- **Chats kept in memory only**, pictures and all, that leave nothing on
  disk unless you export them.

## API usage fees

I suggest setting a spending limit on your NanoGPT (or other provider's) API
key. With every feature on, SealedLore calls several models, sometimes
several per turn, so it isn't meant to be a cheaper way to roleplay, but a
better one. That said, most of it can be turned off, and you still keep many
of the features.

## Installing

### Linux: the AppImage

Download `SealedLore-<version>-x86_64.AppImage` from the
[releases page](https://github.com/DigitalArchon/SealedLore/releases), then:

```bash
chmod +x SealedLore-*-x86_64.AppImage
./SealedLore-*-x86_64.AppImage
```

It needs x86_64 and glibc 2.34 or newer (Ubuntu 22.04, Mint 21, Debian 12,
Fedora 35 and later), with nothing else to install. (Playing videos in the
app uses the PulseAudio client library, which nearly every desktop has.) To
check the download:

```bash
gh attestation verify SealedLore-<version>-x86_64.AppImage --repo DigitalArchon/SealedLore
```

The build is reproducible, so you can also rebuild a release yourself and
compare checksums: see [Building and checking the AppImage](docs/building.md).

To update, use an AppImage updater: AppImageUpdate, Gear Lever or
AppImageLauncher read the update information inside the AppImage and fetch
from the latest release only the parts that changed. SealedLore itself never
looks for updates.

The AppImage holds every Python file both as source and compiled, and Python
runs the compiled one. So reading the source inside it tells you what runs
only if the compiled files are what that source compiles to, which
`packaging/appimage/verify_bytecode.sh` checks, offline and without a
rebuild: see [Checking the compiled Python](docs/building.md#checking-the-compiled-python).

### Linux: from source

Python 3.11 to 3.14, git, Python's venv support and, on an X11 desktop, the
X11 libraries Qt needs. Install them first:

- **Debian, Ubuntu, Mint:**
  `sudo apt install git python3-venv libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 libxcb-keysyms1 libxcb-xkb1`
- **Fedora:** `sudo dnf install git xcb-util-cursor`; on Fedora 45, whose own
  Python is 3.15, `sudo dnf install git xcb-util-cursor python3.14`, and
  `python3.14 -m venv .venv` in place of the second line below
- **Arch, CachyOS, Manjaro:** `sudo pacman -S git python xcb-util-cursor`

Then:

```bash
git clone --branch v3.6.0rc3 https://github.com/DigitalArchon/SealedLore && cd SealedLore
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python tools/install_tinfoil_v3.py
sealedlore-gui
```

The fourth line installs Tinfoil's attestation verifier beside the app (the
AppImage carries its own); only Tinfoil's own API needs it. If an X11 library
is still missing, `sealedlore-gui` says which and how to
install it ([System packages](docs/manual.md#system-packages)). To add it to
your desktop's menu, see [Desktop entry](docs/manual.md#desktop-entry-optional).

### Windows (from source)

Windows 10 or 11. There is no installer yet: open **Windows PowerShell** from
the Start menu and paste these lines one at a time. Close and reopen
PowerShell after the first two, so it finds what they installed.

```powershell
winget install -e --id Python.Python.3.12 --source winget --accept-source-agreements --accept-package-agreements
winget install -e --id Git.Git --source winget --accept-source-agreements --accept-package-agreements
```

```powershell
git clone --branch v3.6.0rc3 https://github.com/DigitalArchon/SealedLore
cd SealedLore
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\python tools\install_tinfoil_v3.py
.venv\Scripts\pythonw -m sealedlore.gui.app
```

The manual's [Windows section](docs/manual.md#windows-from-source) goes
through this step by step. It covers installing without winget or Git,
making a desktop shortcut, updating, and what to do if something goes wrong.
Linux is the version SealedLore is built and tested on day to day, and
Windows offers weaker privacy on the machine itself (see
[Your data and privacy](#your-data-and-privacy)).

## First five minutes

1. **Point it at an endpoint.** File → Settings → Endpoints takes a base URL
   and an API key. Any endpoint that speaks the OpenAI `/chat/completions`
   protocol works; the defaults assume [NanoGPT](https://nano-gpt.com)
   (`https://nano-gpt.com/api/v1`), and [OpenRouter](https://openrouter.ai)
   (`https://openrouter.ai/api/v1`) or a local server (on this computer or
   another on your local network, over plain `http://` if it likes) work the
   same way. Anthropic's own API works directly too, with an Anthropic key
   and `https://api.anthropic.com` as the base URL (Settings → Endpoints →
   Speaks reads it from the address). Several endpoints can be set up at
   once, each with its own key, and the model picker's Provider column
   shows which endpoint each model is from. The key is kept in the system
   keychain (GNOME Keyring or KWallet on Linux, Credential Manager on
   Windows), or in plain text in the data folder on a computer without one;
   Settings says which under each key field. It is used for nothing else.
   NanoGPT is the recommended endpoint: it also serves the end-to-end
   encrypted models that private scenes and chats use. Make an account at
   [nano-gpt.com](https://nano-gpt.com/), or through the developer's
   [referral link](https://nano-gpt.com/r/cDT4qL3x). It applies to most
   NanoGPT website and API default route usage, including images and video.
   You get a 5% discount there, and the developer gets credit worth up to 10%
   of it. To try SealedLore for free, [Kitani](https://kitani.ai/) has a
   generous free tier for new users, with some open models and no card
   needed; signing up through SealedLore's
   [referral link](https://kitani.ai/signup?ref=sealedlore) doubles the free
   requests from 200 to 400 a day. Its models aren't private (the computers
   that run them can read what you send), and on the free tier Kitani first
   sends each request to OpenAI for a content check, so paying is more
   private. The free tier takes 32,768 tokens a request, so give a story on it
   a context budget of 28,000 or less (Settings → Context; when the free tier
   refuses a request, SealedLore offers to set it). Settings →
   Endpoints → Add Kitani fills in its address. Until an endpoint, key and story model are set, the window's start
   screen walks through these steps, with **Set up NanoGPT…** and **Set up
   Kitani…** to begin with either.

2. **Check the story model** on the Models page. It starts as Claude Sonnet
   4.6, which with Opus 5.5 measured best as a storyteller; GLM 5.3 is a good
   cheap one. **Choose** beside it lists what the endpoint offers. On NanoGPT
   the small calls made on every turn (the scene, the plot, picking lore)
   start on cheaper models that measured well for them; **Use recommended
   models** fills them in on a setup you already have, the **Profile** row
   above the fields puts back a whole set (Default, Recommended, Private, or
   one you saved), and **Test speed…** shows how quickly each model you have
   chosen answers. A field left blank falls back to the story model. For a
   model NanoGPT runs on several hosts, **Route…** beside its field can pick
   the fastest or cheapest host, or one host, billed pay-as-you-go (see the
   manual's Models section).

3. **Start from a sample.** The start page shows the sample stories, each
   with its picture and a line on what it is (File → New… shows them too):
   Doomsville (a survivor at a farmhouse, with a plot), or one of four other
   worlds, each with a plot, a background, and a picture of every character
   and place: The Ashen Reach (grimdark
   science fiction on a dying mining world), The Silverwood (elves, forests,
   caves and a city on a waterfall), Brasshaven (a steampunk city of
   airships and clockwork) and The Ninth Furnace (a hellscape of cultists
   and rivers of lava). Setup opens first; Save, then choose who you are
   playing and the opening is written. Or choose **Draft a story from an
   idea** and describe a story in a sentence or two, or **Write a story from
   scratch**, which walks through it a step at a time, characters and their
   portraits included. Set in a world that already exists? **Fill with lore
   characters…** writes cards for its people.

4. **Play.** Type what your character does or says and press Enter. The
   storyteller answers. Beside the story, **People** shows who is here now,
   by their faces,
   with a portrait drawn for anyone who has none in a click. *Playing* is
   the character you write, *Speaking as* is who a turn's text lands as
   (your character, Narration, Direction to the storyteller, or a Question
   to the model out of character), and **More ▸** has the rest. View →
   Prompt page (advanced) shows exactly what the storyteller was sent.

To look around with no endpoint at all, start it with `--mock`
(`sealedlore-gui --mock`, or the AppImage with `--mock`) and a scripted
storyteller plays instead.

The [manual](docs/manual.md) covers the rest: every part of the window, and
what each feature does.

Have fun!

## Your data and privacy

SealedLore contains no telemetry, analytics or crash reporting of its own,
and no update check, and has never sent any. It closes the known ways a
setting or code from outside could switch on the reporting built into the
libraries it uses, sends every request under the name "SealedLore" alone (no
library, operating system or version), refuses to start when known tracing
code was loaded into it first, and its build checks that no known reporting
package ships. `sealedlore check-telemetry` reports what it can see in the
copy you run; it can't prove that nothing else on your computer reports
([No telemetry](docs/manual.md#no-telemetry)). Every endpoint
must be `https://` (plain `http://` is accepted only for a server on this
computer or your local network). Phone
access, below, answers phones over `http://` on an onion address, which tor
encrypts the whole way.

- **The chat endpoint** gets every prompt: the world, cast, lore, the recent
  story and your turn, and the side calls made from the story (chapter
  summaries, scene and plot reads, reviews, picture prompts).
- **The embeddings endpoint**, off by default, gets the lore entries, the
  chapters merged into parts (and the archived passages, if recall is set to
  search them), a query built from the last few passages, and your Question
  or turn when recall searches for it. With the built-in model (Settings →
  Lore, Made by this computer) nothing is sent at all.
- **Pictures** go to the picture endpoint (Settings → Images; by default the
  chat endpoint): the prompt you approved and the reference pictures you
  chose. Drawn by a server of your own (ComfyUI or AUTOMATIC1111 / Forge),
  they never leave your computer or network.
- **Videos** go to the video endpoint (Settings → Video, off until it has a
  key): the prompt you approved and the start and end pictures you chose.
- **A private scene** goes to the private model alone. Checking a TEE model
  sends the enclave's GPU evidence to NVIDIA and fetches Intel's public
  certificates; nothing from your story goes to either. With **Name the
  provider behind each TEE reply** on (off by default), RedPill's public
  record of the session that ran a reply is fetched from `api.redpill.ai`
  directly, which sees your address; only the session's id is sent. A
  `private/` model is end-to-end encrypted, so NanoGPT relays only
  ciphertext. **Tinfoil's own API** and **Chutes' `-TEE` models** are
  attested before anything is sent (Tinfoil's V3 attestation from
  `inference.tinfoil.sh` itself, which carries what it is checked against, so
  nothing is fetched from GitHub, AMD or Intel for it; each Chutes instance's
  evidence from `api.chutes.ai`, checked with Intel and NVIDIA), and they see
  your account, the model, when, and how large the request and reply are,
  never the text. Chutes' ordinary models are read by Chutes, as any
  provider's are.
- **Phone access**, off unless you turn it on, runs SealedLore's own tor,
  which publishes your computer's onion address on the Tor network. Only
  phones you paired get anything, and only from the stories you share. What a
  phone shows may stay on the phone (Tor Browser and Android keep screenshots,
  previews and what the keyboard learns), private scenes and memory-only
  chats included.
- **A card or a lorebook by link** is fetched from its own site (Chub,
  RisuRealm, or wherever the link points), which sees your address as a
  browser would; nothing from your stories goes with it.
- **On disk**, settings and stories live in a data folder only your user
  can read. API keys go to the system keychain, or into that folder's
  `config.json` in plain text where there is no keychain or you choose it,
  and so does a password written into an endpoint's address. Each story keeps
  every request and reply in its `api_log.jsonl`, so a story backup carries
  every prompt sent for it. An "in memory" private scene keeps its messages
  off the disk (only a content-free record of each call is kept, for the
  cost); an "in memory" chat, on any model, writes nothing at all.
  On Linux the app tells the system to keep no core dump after a crash;
  `crash.log` records only where in the program it happened, never your
  stories. Its file dialogs leave the desktop's list of recent files
  (`~/.local/share/recently-used.xbel`, which GTK's dialog adds to) as it
  was, and keep the folders they visit out of Qt's shared settings
  (`~/.config/QtProject.conf`).
- **Swap and hibernation** belong to the operating system, on Linux and
  Windows alike: it may write the app's memory, a memory-only scene or chat
  included, to swap or a hibernation file (`pagefile.sys` and `hiberfil.sys`
  on Windows). Disk encryption covers them. On Linux, if privacy is your
  main concern, turn swap off while you use SealedLore with
  `sudo swapoff -a`, and back on afterwards with `sudo swapon -a`. Turning
  it off first moves whatever is already in swap back into memory, which
  needs enough free RAM. Don't hibernate meanwhile.

**On Windows** the network side is the same, but the machine gives less
protection:

- a crash may leave a memory dump with Windows Error Reporting;
- other programs you run can read the app's memory;
- OneDrive may upload exports saved in synced folders.

The app does keep private windows out of screen capture and Recall.

The full account, including what the TEE and end-to-end encryption checks
prove and what they don't, is in the manual:
[Where your data goes](docs/manual.md#where-your-data-goes) and
[Private scenes](docs/manual.md#private-scenes).

## More

- [The manual](docs/manual.md): installing in detail, the window, every
  feature, the terminal client.
- [The plot file format](SampleStories/PLOT_FORMAT.md), with
  [Doomsville](SampleStories/Doomsville.md) as a worked example, and
  [Writing a plot that plays well](SampleStories/WRITING_PLOTS.md), on how
  to word one.
- [Building and checking the AppImage](docs/building.md).
- [The changelog](CHANGELOG.md): what each version before 3.6 brought.
- [Security policy](SECURITY.md): how to report a vulnerability privately, and
  what counts as one.
- [Contributing](CONTRIBUTING.md): setting up, running the tests, and how
  the project works.

## Licence

SealedLore is free software under the **GNU Affero General Public License,
version 3 or later** ([LICENSE](LICENSE)). You may use, study, change and
share it. If you distribute it, changed or not, or let people use a changed
version over a network, you must offer them its source under the same
licence. This is a summary: the licence itself is what applies.

Digital Archon, SealedLore's author, can also license SealedLore's own code
on other terms by separate written agreement, for example for use in
software that isn't released under the AGPL. To ask, contact Digital Archon
through <https://www.digitalarchon.com.au>.
Such an agreement covers SealedLore's code only. The third-party software it
uses keeps its own licence, and anyone who ships that software must still
follow its terms. Contributions are accepted under the terms in
[CONTRIBUTING.md](CONTRIBUTING.md), which allow both.

**Third-party software.** SealedLore's dependencies keep their own licences,
all of them compatible with the AGPL. Qt for Python (PySide6) is under the
LGPL-3.0; httpx, pydantic, tiktoken, numpy, tinfoil, sigstore, tuf,
cryptography, keyring, onnxruntime, tokenizers and the packages they use are
under permissive licences (MIT, BSD, Apache-2.0 and the like, and MPL-2.0 for
certifi and part of tqdm). The source carries one file that isn't SealedLore's:
`src/sealedlore/engine/vocabulary/`, tiktoken's `o200k_base` vocabulary as
OpenAI publishes it for tiktoken (MIT), so that a run from source never
downloads it. The AppImage lists everything it bundles, with
versions, sources and licence texts, in
`usr/share/licenses/sealedlore/THIRD-PARTY-NOTICES.md`
(template: [packaging/appimage/THIRD-PARTY-NOTICES.md](packaging/appimage/THIRD-PARTY-NOTICES.md)).
