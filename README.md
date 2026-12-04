# CutCaption

An offline Tkinter workbench for editing timed subtitles against a synthetic film timeline,
conforming them to a revised cut, and delivering language tracks with review evidence.

## Run

Use Python 3.11 or newer with Tkinter and an available graphical display. This project uses
only the standard library. From the repository root:

```text
python -m cutcaption
python -m unittest discover -s tests -v
```

On Linux, install the Tk package that matches the interpreter and run the desktop test inside
a graphical session or via `xvfb-run -a python -m unittest discover -s tests -v`.
The test reports a skip when Tk or the display is unavailable. Headless business tests still run.

## Try the included project

1. The app opens **The Lantern Rehearsal**, cut A. Use Play or scrub across a shot boundary.
   The moving dot, shot title and source frame form the project's generated silent footage.
2. Switch between English and Chinese. Select a caption and change the text, speaker, lane
   or the integer frame boundaries. Apply caption commits the edit. Save project writes JSON.
3. Use Run checks, then select the shot-crossing issue for the English bridge caption to seek to the cut point.
4. Load cut decision and choose `examples/revision-b.json`. The preview shows target ranges and
   removed old frames. Accept it to move the street sequence forward and stretch two of its frames.
   The street caption and turn marker shift with that use. A reused clip without `retain` now
   inherits by material: the ticket insert picks up the ticket booth captions because it shows the
   same source frames.
5. Choose Export all tracks, an existing parent and a new folder name. The result is `en.vtt`,
   `zh.vtt` and `review.json`. The single-track action uses the selected track. The review
   file lists exact timings, issues, missing frames and SHA-256 digests for caption files.

### Repeated material and occurrence links

The same source clip can appear more than once in a cut, and each appearance carries its own
dialogue and markers. When a revised cut contains several uses of one clip, the conform preview
lists every new shot use next to the old occurrence it inherits from.

- If the footage matches exactly one old occurrence, the link is resolved automatically (`auto`).
- If several old occurrences show the same media and source range, the match is ambiguous. The new
  use stays **pending** and inherits no captions or markers. In the preview, select the new
  occurrence and pick the old appearance it continues; use *Reset to pending* when the comparison
  is not clear enough to decide.
- Each new occurrence keeps its own link, so two appearances of one clip bring in two different
  subtitles. The links are keyed by new shot id: when the production team swaps the order of the
  repeated shots and the decision is reloaded, every confirmation stays attached to its own
  appearance and the delivered dialogue moves with that appearance.
- Confirmed and pending links are stored in the project's `conform_links`, so reopening a project
  shows which old shot each new occurrence was matched to. Pending links reopen without an old
  occurrence and can be confirmed in the next session.

`examples/pilot-repeat.json` with `examples/revision-repeat.json` is a worked case: one street
clip appears twice in each cut, the new cut swaps the two uses, and both start pending until each
is confirmed against its own old occurrence.

## Time and interchange

A project clock is ticks per second. Source PTS starts at zero and accumulates source durations,
whereas program time accumulates the render durations of ordered shot uses. On variable-frame-rate
media, nominal rate is informational. Timeline intervals use zero-based, half-open frame boundaries
and the last boundary is valid as an end. Markers and cursor positions identify rendered frames.

Project JSON schema 1 retains media durations, ordered shot uses, speaker names, language profiles,
caption lanes and frame ranges, markers, conform loss records and occurrence links. A decision
declares its base and destination version and a complete replacement shot list. A shot's optional
`retain` references an old use ID and zero-based offset within it. The source media and starting
frame must agree with that reference. Reusing material without `retain` is matched by media and
source range: one matching old occurrence links automatically, several leave the new use pending,
and no match inserts fresh material. A retained old frame may be mapped once through explicit
`retain`; reused footage without `retain` may appear in more than one occurrence, each with its own
link. Consecutive inherited runs require adjacency in both versions.

Each entry of `conform_links` binds one new shot use (`new_shot`, `new_range`, `new_source`,
`length`) to one old use (`old_shot`, `old_range`, `old_source`) under `state` `auto`, `manual` or
`pending`. A pending entry omits the old fields and relocates nothing until an editor confirms it.
Links record the base cut in `from_version` and survive save/reopen; they are keyed by new shot id,
so reordering the decision's shots keeps each manual choice on its own occurrence. Frame relocation
aligns old and new program frames through their source frames.

Review measures characters per actual rendered second and estimates single-line display cells.
WebVTT uses nearest milliseconds with ties up, rejects a collapsed interval, and retains speaker
annotations and lanes. The package contains language-specific bytes and review evidence generated
from the same in-memory snapshot. It publishes to a new directory.

Worked example after cut B: **en-street** occupies frames [1, 4), ticks [70000, 270000) at a
120000 ticks/s clock. The **turn** marker moves to frame 2, tick 130000. Frames [6, 9) are the new
ticket insert; because it reuses the ticket booth source range, its occurrence link inherits
`en-booth` / `zh-booth` onto those frames and the **booth** marker travels with the footage. The
terrace head trim still leaves `en-welcome` and `zh-welcome` in the loss evidence.

## Review tools

The Review menu includes caption search, program and source frame registers, language overlap,
track coverage, speaker workload and a read-only comparison of cuts and saved project files.
Use Project settings to add a language or speaker, or preview the effect of updated reading limits.
Edit timeline markers to leave named review points that travel with the corresponding program frames.
Caption notes are stored in a separate local JSON file and show when their referenced caption has
changed. Import SubRip subtitles previews UTF-8 SRT entries against the open cut before adding them
to a language track. Use a signed millisecond offset when the imported file starts at a different time.
Skipped duplicate or out-of-cut entries remain visible in the preview.

The same underlying checks can be run without opening the desktop.

```text
python -m cutcaption findings examples/pilot.json --language en
python -m cutcaption coverage examples/pilot.json --out coverage.csv
python -m cutcaption publish examples/pilot.json local-release
python -m cutcaption verify local-release
```
