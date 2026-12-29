# SealedLore plot files

A plot file is a Markdown document that sets up a whole story: its world,
opening, characters and places, and optionally a **plot**. The plot is the set
of facts the story keeps track of and the events a director brings about when
the time and the moment are right. `Doomsville.md` is a worked example.

This guide says what a file may hold. How to word it so the story plays as
you meant (triggers the director can judge, fact meanings the reader can't
misread, lead-ins and aftermaths that hold) is in `WRITING_PLOTS.md` beside
it, also under Help → Writing a plot that plays well.

Import one with **File → Import…** to start a new story, or with
**Story → Plot → Add a plot from a file…** to give an existing story just its facts
and events.
Anything the importer can't read is listed with its line number. Errors stop
the import; notes don't.

You don't have to write the format by hand. **File → Plot file editor…** has
a form for everything below, picks conditions, `brings:`, `reveals:`, `sets:`
and `at:` from what the file already holds, and runs the importer over the
file as you go, so its problems list is what an import would say. It opens
hand-written files too, and keeps what it can't make sense of as written so
the importer can point at it. Its **Add from…** brings in characters from
Your characters, entries from your lorebooks, and the cast, places and lore
of your other stories, as copies with their pictures. **Story → Plot → Open in
the plot editor…** opens it
on a story you already have, everything filled in, to write its plot or
change anything, and saves it all as a new story.

Nor do you have to write a plot at all: **Story → Plot → Write a plot with the
model…** (also the last step of a new story) has the model write one in this
format, from the story alone or from what you describe, checked as an
import would check it.

## How the file is laid out

- Top-level sections are `# Headings`: World (or World info, Setting),
  Opening (or Start), Characters (or Cast), Places, Lore, Storyteller's notes
  (or Notes for the storyteller), Facts, Timeline and Events (or Optional
  events). All are optional, each at most once, and they can come in any
  order. Any other `#` heading is reported and ignored; a `# Map` section,
  from a file made for a map, is skipped with a note.
- Inside a section, each item is a `## Heading`. An event's variants are
  `### Headings`.
- Settings are `- key: value` lines placed **straight after** a heading. The
  first line that isn't a setting ends them, and everything from there on is
  prose. That means a bullet list further down a description stays part of the
  description.
- An indented line continues the setting above it. Use this for long `tell:`
  text.
- A line of prose joins the line before it, as in Markdown, unless it is a list
  item, a heading or a quote; end a line with two spaces to keep the break.
- A backslash before a line that would be read as a heading, a setting or a
  fence (`\# Notes`, `\- Hidden: yes`, a line of three backticks) makes it
  plain text. The plot file editor writes these for you where what you typed
  needs them.
- `<!-- comments -->` are ignored.
- A file is 2 MB at most, with up to 1,000 characters, facts, timeline events and
  optional events each, 5,000 places and as many lore entries, 50 variants an
  event and 200 names on one line.

## Settings at the top

```markdown
---
title: Doomsville
description: One line for the story list.
start: day 1, 15:30          <!-- the clock at the first passage -->
agency: contested            <!-- fiat | plausible | contested | dice -->
world activity: normal       <!-- quiet | normal | eventful -->
perspective: whole story     <!-- whole story | with character -->
tone: gritty                 <!-- gritty | light: how dark the story may go; leave out for the model's own -->
length: adaptive             <!-- adaptive | brief | standard | two_paragraphs | descriptive | literary (never custom) -->
picture style: gritty and realistic   <!-- how its pictures look: see below -->
background: pictures/farm.jpg   <!-- the picture behind the story (see Pictures) -->
---
```

(The notes after each value are comments, as anywhere in the file: a `#`
there would be read as part of the value.)

`picture style` is one of the app's styles by name (gritty and realistic,
clean and polished sci-fi, glamorous, anime, painted fantasy, comic book,
storybook watercolour, 3D animated) or your own words ("painterly
science-fiction concept art"). Left out, portraits are realistic photographs.

A key the importer doesn't know is noted and ignored.

## World and Opening

`# World` is the world bible, taken as written, including any sub-headings.

`# Opening` holds the notes the storyteller writes the first passage from.
These settings go straight after the heading:

| key | meaning |
|---|---|
| `mode` | `generate` (default): the model writes the opening from the notes. `as written` (or `written`): the notes *are* the first passage. |
| `location`, `time`, `situation` | Where the starting scene is. A `location` that names one of the file's places ("The farmhouse, an hour before dark") is where the plot takes the story to open; a `time` that names an hour or a time of day ("mid-morning", "15:30") starts the clock there when the file has no `start:`. |

A `location` of `one of` and some of the file's places (`one of Your Log
Cabin, The Camp or Your Farmhouse`) lets the player choose at the start where
the story begins. Each must be under `# Places` and not hidden; the first is
the default. The places not chosen are left out of that story for good:
nothing of them reaches the storyteller or any other model, and no event
brings them back, nor any event that happens there or needs a visit there,
nor any event that needs one of those to have happened. On import each start
is noted with what beginning there leaves out ("Beginning at Your Log Cabin:
The barn burns can't happen: it happens at Your Farmhouse"), with the hidden
people and places only those events would bring in, and an opening or world
that names one of the starts (true only for that start) is noted too. Write
each place so that it stands on its own as where the story begins, since the
player reads its description when choosing.

A location that begins “one of” and names none of the file's places ("One of
the outlying farms, at dusk") is a location like any other. With a backslash
before it (`\One of the sheds, The mill`) it is one whatever it names.

## Characters

```markdown
## John
- role: player          <!-- player | storyteller (default) | supporting | author -->
- choose: start         <!-- play one of the "choose: start" characters (also "at start", "one", "yes"); the others never appear -->
- present: yes          <!-- in the opening scene -->
- aliases: Johnny, the soldier
- canon: Night of the Living Dead (1968)   <!-- an established character from a known work; blank if invented -->
- voice: Clipped, few words.
- summary: One line; otherwise the first sentence of the description is used.
- hidden: yes           <!-- kept out of the story until an event brings them in -->
- swap: yes             <!-- the player may put a character of their own in this one's place; left out, playable characters may and others may not; `ask`: the part is the player's to fill -->
- part: the survivor    <!-- what the player is told of this part when choosing, without spoilers -->
- gender: male          <!-- male or female: the pronouns {John:they} and the like take for them (see Swapping) -->
- picture: pictures/john.png | front view | look: winter coat   <!-- a reference picture, one line each; labels optional (see Pictures) -->
The description.
```

- **player**: the author can play them, and the storyteller writes them on
  turns when the author is playing someone else.
- **storyteller**: the storyteller always writes them.
- **author**: only the author ever writes them.
- **supporting**: a supporting card rather than a cast member. It is kept for
  continuity and shown to the storyteller only when the character comes up.

**Hidden characters** (`hidden: yes`) are kept from every model, and from your
Cast board, until an event brings them in (`brings:`, below). Until then the
storyteller doesn't know they exist, so it can't reach for them early. Once
the event happens they join the cast for the rest of that branch. Keep a
character's description to who they are; when and how they turn up belongs to
the event that brings them.

**Swapping in the player's own characters.** Whoever plays the story can put
one of their own characters (from Your characters, or a SillyTavern card) in
the place of any character that may be swapped, and the story follows them
instead: their name, look and voice, with everything the plot does to the
original done to them. Playable characters (`role: player` or `author`) may
be swapped unless the file says `swap: no`; anyone else only with `swap:
yes`, which is how a best friend or a love interest becomes the player's
own. `part:` is what the player is told when choosing: who this character is
to theirs ("your closest friend"), never what will happen to them. A hidden
character may be swappable too: until the event that brings them in, the
player sees only the part. Before the story starts the player may give each
character they swapped in a backstory for this story, how they came to be in
this world and in the part, written by them or drafted by the AI from the
character's card, the world and the opening (never the plot).

**Parts the player fills.** `swap: ask` writes a part for the player's own
character: the one they play, or a partner the story has them meet. At the
start the player chooses one of their characters, brings in a card, or
describes someone with a name and a few lines; a part they leave is filled
by the AI, which makes someone up from the part, the world, the opening and
the player's own character (never the plot). Write such a part as what it is
for: its `part:`, and a description of what the story needs of them ("Someone
the survivor will come to trust"), not of who they are. Use placeholders for
its name and pronouns in the rest of the plot, so they follow whoever fills
it.

A swappable character's name and pronouns can be placeholders, filled with
whoever plays the part: `{Elena}` (or `{Elena Ruiz}`, `{Ruiz}`, an alias that
is a name) for the name as written there, and `{Elena:they}`, `{Elena:them}`,
`{Elena:their}`, `{Elena:theirs}` or `{Elena:themselves}` for a pronoun, said
as "they" says it since only "they" has a word for each; capitalised
(`{Elena:They}`) at the start of a sentence. `gender:` (male or female) gives
the original character's words: `{Elena:their}` is "her" for a woman, "his"
for a man, and the player says their own character's when swapping. A story
reads as written until a swap; then each text written with placeholders is
filled for the player's character, exactly. A name left plain is still
renamed, but not in a text (a place's description, an event's `tell`, the
world) that has a placeholder for that person's name: there only the
placeholders change, so a name that is also an ordinary word can be kept
apart ("{Will} runs the ferry. Will anyone cross tonight?"). The importer
notes one left plain beside a placeholder. A "she" not made one stays a
"she". In the plot editor,
**Convert to placeholders** on a swappable character's page finds their names
and pronouns throughout and lists each sentence with them made, for you to
change and keep, and **Link to a character…** (right-click a selection in any
long text box) makes one placeholder of whatever words you choose, "your" or
"the player" included, showing the sentence as it will read. A placeholder that
names nobody, or a pronoun role that isn't one, is noted on import: it would
reach the story as written. So is one in a title, a character's name, an alias
or a picture's caption, where none are filled in. The importer
notes a he or she in a sentence that names a swappable character (or follows
a sentence that does), unless it also names someone who can't be swapped,
whose word it probably is.

```markdown
## Elena Ruiz
- role: supporting
- swap: yes
- gender: female
- part: the town's doctor

# Events
## The fall of Hellsville
- tell: {Elena}, fleeing east, crosses the player's character's path, and
  {Elena:they} tells them the town is under attack.
```

Names are matched by their *parts* when the scene read and the supporting
cards look for who a passage mentions. The importer warns when two
characters share one (John / John Smith), because one can then be mistaken
for the other.

## Places

Each `## Place` becomes a lore entry, found by its name and by any `keywords:`
you add. Set `always: yes` to have it sent every turn, and `hidden: yes` to keep
it out of the story until an event reveals it (`reveals:`). A place can have
reference pictures (`picture:`, see Pictures).

The places are also where the program tracks the player's character: after
each passage it records which place they are at (or none), and every place
they have been. Events test that with `at = Place` and `visited Place`, so
there's no need for facts like "at_hellsville".

**Each playable character has their own place.** `at = …` and `visited …`
are about whoever the author is holding; switch characters and the program
follows, and switching back finds the first one where they were. To test a
particular character whoever is held, put their name first:
`John at = Hellsville`, `Jane visited The Hidden Caves`. A character's place
is only read from the prose while the author holds them, so progress they
make off-screen (a search told as cutaways while the author plays someone
else) is better kept in a fact that the events set.

## Lore

`# Lore` holds background the storyteller needs now and then but that isn't
somewhere to be: how a technology works, a history, a people. Entries take the
same settings as places (`keywords`, `always`, `hidden`, `picture`), and an event can
`reveals:` a hidden one, but the program never records the character as being
at one, and `at =` / `visited` can't name them.

## Storyteller's notes

`# Storyteller's notes` (or `# Notes for the storyteller`) holds what only
the storyteller is told: the truth behind what the story has not shown yet,
and what its people want and hide. It is prose, taken as written like
`# World`, sub-headings included, with no settings and no items of its own.

```markdown
# Storyteller's notes

The fever on the east road was no accident: someone fouled the well at the
crossroads, and the miller saw who. He says nothing, because the same people
hold his debts.

The ferryman wants to be gone before the thaw, and hides that he cannot swim.
```

The storyteller has the notes with every passage from the first, and holds
to them: when the player's character looks, asks or is there, what they find
is what the notes say. They are not lore. Nothing looks them up by a keyword,
no event reveals them, and they are never somewhere to be. The director and
the reads are not sent them.

Whoever imports the file has not read them. In the new story they are under
**Story → Setup… → Storyteller's notes**, which says only how long they are
until its author asks to see them, so a file's secrets can still surprise
whoever plays it. An empty section is no notes, and
**Story → Plot → Add a plot from a file…** takes a file's facts and events alone,
never its notes.

The importer notes it when the notes name a character, a place or a lore
entry the file marks `hidden: yes`: the storyteller would know of them
before the event that brings them in. That is a note, never an error. What
belongs in the notes, in hidden lore and on a hidden card is in
`WRITING_PLOTS.md`.

## Pictures

A character, a place or a lore entry can come with reference pictures, so
that pictures generated in the story draw them the same way each time. A
plot file is text, so the pictures are files in a folder beside it, each named
on a line of its own among the item's settings:

```markdown
## John
- role: player
- picture: pictures/john-front.png | front view, in his winter coat
- picture: pictures/john-side.png
- picture: pictures/john-angry.png | look: winter coat | expression: angry
- picture: pictures/john-armour.png | look: combat armour | expression: neutral
```

- The path is written from the plot file's own folder, with forward slashes.
  It must stay inside that folder: a path that is absolute, or that climbs
  out with `..`, stops the import.
- After `|` comes the caption: what the picture shows. It is optional.
- A character's picture may also carry two labels, each after a `|` of its
  own: `look:`, what lasts until the story changes it (clothes, armour,
  injured), and `expression:`, the moment's expression or pose (angry, happy,
  in a fighting stance). With a few pictures labelled like this, the story
  shows each character in the one that suits the scene as it goes (Looks, in
  the manual). Places and lore entries have no labels.
- PNG, JPEG, WebP, BMP and GIF are read.
- An item may have as many `picture:` lines as you like.
- `background:` at the top of the file names a picture the same way, shown
  behind the story's transcript (View → Background picture… changes it).
- **Share the folder with the file.** A story with pictures is the `.md` and
  its `pictures` folder together (zipped, or as they are).

When the file is imported, each picture is copied into the new story and put
on its character's card or its entry, with any hidden data in it (where and
when a photograph was taken) removed. A picture that is missing or can't be
read is noted and left out; it never stops the import. The plot file editor
keeps the folder for you: **Add…** under Pictures copies a picture into it,
cropped first to whatever part or shape you choose, with its hidden data
removed.

## Facts

Facts are what the story keeps track of in the program's own records, not just
in the prose. Events test them, and set them with `sets:`.

```markdown
- elena: in hellsville (in hellsville, fleeing east, dead) — what became of Elena
- has_companions: no [watch] — yes once another living person has joined them to travel on together; meeting someone is not enough
```

The format is `name: starting value (allowed values) [watch] — meaning`
(`[watched]` also works).

- A fact whose starting value is yes or no can only be yes or no.
- **Only `[watch]` facts are read from the prose.** After each passage a small
  model checks them against what the prose shows. Every other fact changes
  only when an event sets it, or when you do. Watch as few as you can: a
  model judging facts it has no need to see gets them wrong.
- The meaning matters most for watched facts. It is all the model has to go on,
  so say *when* it changes.
- Whether an event has happened is already tracked (`<event> happened`), and so
  are places (`at`, `visited`): don't make facts for those.
- You can see and correct every fact while you play.

## Events

The `# Timeline` section holds events with a window of days. The `# Events`
section holds optional events, which have conditions but no dates.

```markdown
## The fall of Hellsville
- when: day 30–50         <!-- a day is chosen at random within it (see below for optional events) -->
- pacing: quiet moment    <!-- quiet moment (default; also "lull") | any time (also "anytime", "immediately") -->
- lead-in: yes            <!-- the storyteller may be told ahead of time, so it can foreshadow -->
- requires: hellsville = standing
- trigger: In plain words, what has to be happening. The director judges it.
- aftermath: What is left afterwards, and what people say. Passed on when it becomes relevant.
- sets: hellsville = fallen
- brings: Marcus Webb     <!-- hidden characters it brings into the story -->
- reveals: The Old Mill   <!-- hidden places it reveals -->
- must happen: yes        <!-- timeline events: see "Every timeline event resolves" below -->
- at: Hellsville          <!-- where it happens: once seen, the player's character is there -->
What the storyteller is told should happen. It can also be given as `- tell:`.

### The player's character is in town
- requires: at = Hellsville
- tell: How it goes in this case.
- sets: hellsville = under attack

### Never visited
- requires: not visited Hellsville
- offscreen: yes          <!-- happens without the player's character: no prose, only the facts -->
```

`when:` takes a range (`day 30–50`, `day 30 to 50`) or one day (`day 12`).
An optional event can have `when:` too: it can't happen before the first day,
and once the last has passed it is skipped, rather than waited for, if its
conditions don't hold then, or if it has no `requires:` of its own (nothing
else to wait for). It is never forced, and `must happen:` on an
optional event is noted and ignored. A variant (`###`) takes the same
settings as its event: `requires`, `tell`, `sets`, `trigger`, `brings`,
`reveals`, `at` and `offscreen`.

**Conditions** (`requires:`) are all checked by the program, never by a model.
A variant's conditions apply on top of the event's own.

| Condition | Meaning |
|---|---|
| `fact = value` (or `fact is value`) | The fact has this value. |
| `fact != value` (or `is not`, `isn't`) | The fact has any other value. |
| `flag` / `not flag` | Short for `flag = yes` / `flag = no`. |
| `at = Place` / `at != Place` (or `at Place`, `not at Place`) | The player's character is (isn't) at that place. |
| `visited Place` / `not visited Place` (or `has visited`, `never visited`) | They have (haven't) ever been there. |
| `Name at = Place`, `Name visited Place` | The same, about that character whoever the author holds. |
| `<event> happened` (or `has happened`) | The event has happened. |
| `<event> not happened` (or `hasn't happened`, `has not happened`) | The event hasn't happened. |

Separate several conditions with commas or "and". Anything fuzzy goes in
`trigger:` (`WRITING_PLOTS.md` has what makes a trigger the director can
judge).

**Variants** (`###`) are the different ways an event can go. When it happens,
the variant whose conditions hold is the one used. An event-level `sets:`
applies to every variant; a variant's own value for the same fact wins.

**How an event happens:**

1. From the event's chosen day (timeline events), or once its conditions hold
   (optional events), the director watches for the right moment. With
   `pacing: quiet moment`, that means a lull: short turns from the author, or
   the character settling down for the night. Nothing intense gets interrupted,
   and a question your character asks gets its answer first: the event waits
   that turn, though never two turns running.
2. The director tells the storyteller what should happen. You don't see this
   instruction unless you open View → Prompt page (advanced) and read the
   prompt. The storyteller still writes the scene, and never decides what your
   character does.
   When the event starts, the storyteller is also given the full cards of
   whoever it `brings:` and whatever it `reveals:`.
3. Once the prose shows the event happened, its `sets:` apply, and what it
   brings joins the story for good. An offscreen variant's `sets:` apply the
   moment it fires, and brings nobody in (nobody was met) until the author's
   character learns of it. Then whoever it brings, and any hidden character
   or place its `aftermath:` names, join the story.

**Every timeline event resolves.** When a timeline event's window closes and it
still hasn't happened:

- if an on-screen variant fits, it happens at the next chance, whatever the moment;
- otherwise, if an offscreen variant fits, it happens silently, dated to its own day;
- otherwise the plot model picks the variant that best fits the story so far, and
  that one happens.

The exception is an event with its own `requires:` (not just its variants'),
such as "only if they are alone": it applies only if they hold, and is skipped
otherwise. `must happen: yes` or `no` overrides either default. Even a
must-happen event is skipped if its own `requires:` no longer hold when its
window closes. The story has moved past it: give the fall of a town
`requires: town = standing`, and a story that burned the town some other way
won't have it attacked again. An event it requires that simply hasn't happened
yet is different: the event waits for it, and its window runs on to the day
that event happens, so one late event doesn't take everything after it with it.

**Skipped over.** When the story jumps well past an event's window (more than
three days), the event isn't started as a scene that late. The storyteller's
model is asked, in one extra call, how each skipped-over event went in the
time that passed, fitted to what the story says about that time. The next
passage then treats it as the past, and the account is kept for the rest of
the story. A Director or Narration turn that says time goes by ("Three weeks
pass.", "By day 40, the snow has come.") moves the clock before anything is
written, so the passage that tells the skip already knows what happened in it;
a day given as a plan ("they must be ready by day 40") doesn't. If the story shows an event can't have happened yet (the character
never left the place it would have taken them from), it begins on-screen
instead. An event sent to the storyteller without asking the director (its
window closed, or "any time" with no trigger) that the prose still hasn't
shown after six passages is taken as having happened, so the facts always
reach an outcome. One the director began that the prose still hasn't shown
after six passages goes back to waiting, to be begun again when the moment
suits.

The director is a small extra call before a turn, made only while some event
could happen or be foreshadowed. An optional event whose conditions are already
met keeps the director asking every turn until it happens, so tight
`requires:` lines save calls and time.

You can write an event yourself: a Director or Narration turn that tells it
("The next day, the Dominion attack again.") counts it as happened, with what
it sets and brings, so it isn't scheduled again later. It has to be told in
your own turn, not only in the storyteller's passage. If the program misses one,
mark it happened on the Plot page.

Each event happens at most once per playthrough. Every branch keeps its own
clock, facts and events.
