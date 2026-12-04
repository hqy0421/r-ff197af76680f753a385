import hashlib
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cutcaption.conform import preview
from cutcaption.cues import Cue, load_project, read_json, save_project
from cutcaption.delivery import publish, render_track
from cutcaption.review import cell_width, inspect
from cutcaption.timeline import Media, Shot, Timeline, milliseconds, timecode

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.project = load_project(EXAMPLES / "pilot.json")
        self.decision = read_json(EXAMPLES / "revision-b.json")

    def test_frame_boundaries_and_visibility(self):
        timeline = self.project.timeline
        self.assertEqual(timeline.cuts, (6, 10))
        self.assertEqual(timeline.tick(3), 130000)
        self.assertEqual(timeline.frame_at(99999).index, 1)
        self.assertEqual(timeline.frame_at(100000).index, 2)
        self.assertEqual(timeline.frame_at(100000).source_pts, 100000)
        with self.assertRaises(ValueError):
            timeline.frame_at(timeline.boundaries[-1])
        self.assertEqual(self.project.visible("en", 2)[0].id, "en-welcome")
        self.assertEqual(self.project.visible("en", 3), [])

    def test_retime_reorders_stretches_and_drops_by_shot_use(self):
        proposal = preview(self.project, self.decision)
        result = proposal.accept(self.project)
        # The fresh ticket insert now matches the old ticket booth material and
        # inherits its dialogue, so all 14 new frames trace back to old frames.
        self.assertEqual(proposal.inherited_frames, 14)
        self.assertEqual(result.timeline.cuts, (6, 9))
        cues = {cue.id: cue for cue in result.cues}
        self.assertEqual((cues["en-street"].start, cues["en-street"].end), (1, 4))
        self.assertEqual((cues["zh-street"].language, cues["zh-street"].speaker), ("zh", "keeper"))
        self.assertEqual((result.timeline.tick(1), result.timeline.tick(4)), (70000, 270000))
        self.assertEqual(result.timeline.frames[2].source_pts, 100000)
        self.assertEqual({m.id: (m.frame, result.timeline.tick(m.frame)) for m in result.markers},
                         {"lamp": (10, 540000), "turn": (2, 130000),
                          "booth": (8, result.timeline.tick(8))})
        self.assertEqual((cues["en-bridge~1"].start, cues["en-bridge~1"].end), (12, 14))
        self.assertEqual((cues["en-bridge~2"].start, cues["en-bridge~2"].end), (6, 7))
        # The ticket booth captions ride onto the matching insert instead of being lost.
        self.assertEqual((cues["en-booth"].start, cues["en-booth"].end), (7, 9))
        self.assertEqual((cues["zh-booth"].start, cues["zh-booth"].end), (7, 9))
        self.assertEqual({loss.id: loss.missing for loss in result.losses},
                         {"en-welcome": (0,), "zh-welcome": (0,)})
        self.assertEqual(len(result.conform_links), 3)
        self.assertTrue(all(link.confirmed for link in result.conform_links))
        changed = self.project.edit_cue("en-welcome", replace(self.project.cues[0], text="Edit after preview"))
        with self.assertRaisesRegex(ValueError, "changed"):
            proposal.accept(changed)

    def test_split_fragments_do_not_bridge_lost_source_frames(self):
        cue = Cue("span", "en", "guide", 0, 5, "Across a removed frame")
        project = self.project.edit_cue(None, cue)
        decision = {
            "base_version": "cut-a", "version": "cut-split", "shots": [
                {"id": "first", "media": "terrace", "source_start": 0, "durations": [40000, 60000],
                 "retain": {"shot": "terrace-a", "offset": 0}},
                {"id": "second", "media": "terrace", "source_start": 3, "durations": [70000, 50000],
                 "retain": {"shot": "terrace-a", "offset": 3}},
            ],
        }
        revised = preview(project, decision).project
        self.assertEqual([(c.start, c.end, c.parent) for c in revised.cues if c.parent == "span"],
                         [(0, 2, "span"), (2, 4, "span")])
        self.assertIn(("span", (2,)), [(loss.id, loss.missing) for loss in revised.losses])
        # The single-use guard still applies to explicit retain declarations…
        decision["shots"][1] = {**decision["shots"][0], "id": "duplicate",
                                "retain": {"shot": "terrace-a", "offset": 0}}
        with self.assertRaisesRegex(ValueError, "used only once"):
            preview(project, decision)
        # …but when two old uses expose the identical material range, a new use
        # without retain is ambiguous and its link stays pending editorial review.
        medium = self.project.timeline.media[0]
        durations = [b - a for a, b in zip(medium.pts, medium.pts[1:])]
        twin_timeline = Timeline(
            self.project.timeline.clock, (medium,),
            (Shot("terrace-a", "terrace", 0, tuple(durations)),
             Shot("terrace-twin", "terrace", 0, tuple(durations))))
        twin = replace(self.project, timeline=twin_timeline, cues=(), markers=())
        ambiguous = {
            "base_version": "cut-a", "version": "cut-twin", "shots": [
                {"id": "first", "media": "terrace", "source_start": 0,
                 "durations": list(durations)},
            ],
        }
        pending = preview(twin, ambiguous)
        self.assertEqual([link.new_shot for link in pending.pending_links], ["first"])
        self.assertEqual({row.shot.id for row in pending.candidates["first"]},
                         {"terrace-a", "terrace-twin"})
        self.assertEqual(pending.project.cues, ())

    def test_language_checks_use_actual_ticks_cells_and_half_open_range(self):
        self.assertEqual(cell_width("灯e\u0301"), 3)
        before = inspect(self.project, ("en",))
        self.assertIn(("en-street", "reading-speed"), {(f.cue, f.rule) for f in before})
        self.assertIn(("en-bridge", "shot-crossing"), {(f.cue, f.rule) for f in before})
        result = preview(self.project, self.decision).project
        after = {(f.cue, f.rule) for f in inspect(result, ("en",))}
        self.assertNotIn(("en-street", "reading-speed"), after)
        self.assertNotIn(("en-bridge", "shot-crossing"), after)
        self.assertNotIn(("en-street-sign", "lane-overlap"), after)

    def test_save_reopen_and_publish_same_snapshot(self):
        result = preview(self.project, self.decision).project
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            saved = folder / "editor.json"
            save_project(result, saved)
            reopened = load_project(saved)
            self.assertEqual(reopened, result)
            package = folder / "delivery"
            evidence = publish(reopened, package)
            self.assertEqual(set(path.name for path in package.iterdir()), {"en.vtt", "zh.vtt", "review.json"})
            audit = json.loads((package / "review.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["version"], "cut-b")
            self.assertEqual(audit["project_sha256"], evidence["project_sha256"])
            for language in ("en", "zh"):
                data = (package / f"{language}.vtt").read_bytes()
                self.assertEqual(audit["tracks"][language]["sha256"], hashlib.sha256(data).hexdigest())
                # The reused ticket insert inherits the booth dialogue into the delivery.
                self.assertIn(b"Tickets" if language == "en" else "请出示门票".encode(), data)
                self.assertIn(b"00:00:00.583 --> 00:00:02.250", data)
            self.assertIn(b"LEFT &amp; RIGHT", (package / "en.vtt").read_bytes())
            self.assertEqual(next(cue for cue in audit["tracks"]["en"]["cues"] if cue["id"] == "en-street")["ticks"],
                             [70000, 270000])
            self.assertEqual(next(m for m in audit["markers"] if m["id"] == "turn")["tick"], 130000)
            self.assertTrue(any(loss["id"] == "en-welcome" for loss in audit["losses"]))
            # Editorial occurrence links persist through save and reopen.
            self.assertEqual({(link.new_shot, link.old_shot, link.state)
                              for link in reopened.conform_links},
                             {("street-b", "street-a", "auto"),
                              ("ticket-insert", "ticket-a", "auto"),
                              ("terrace-b", "terrace-a", "auto")})
            with self.assertRaises(FileExistsError):
                publish(reopened, package)
            self.assertEqual(audit, json.loads((package / "review.json").read_text(encoding="utf-8")))

    def test_rejected_track_or_rounding_failure_does_not_publish_partial_package(self):
        medium = Media("synthetic", "Synthetic", "#123456", (24, 1), (0, 1, 2, 3))
        timeline = Timeline(120000, (medium,), (Shot("tiny", "synthetic", 0, (1, 1, 1)),))
        project = replace(self.project, timeline=timeline, markers=(), cues=(
            Cue("short", "zh", "guide", 0, 1, "短"),
        ))
        self.assertEqual(milliseconds(60, 120000), 1)
        self.assertEqual(timecode(360000123), "100:00:00.123")
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            with self.assertRaisesRegex(ValueError, "collapses"):
                publish(project, folder / "cannot-publish")
            with self.assertRaisesRegex(ValueError, "unknown language"):
                publish(self.project, folder / "invalid-track", ("en", "fr"))
            self.assertEqual(list(folder.iterdir()), [])
        self.assertTrue(render_track(project, "en")[0].startswith(b"WEBVTT"))


class RepeatedMaterialTests(unittest.TestCase):
    """One source clip appears twice; each occurrence keeps its own dialogue."""

    def setUp(self):
        self.project = load_project(EXAMPLES / "pilot-repeat.json")
        self.decision = read_json(EXAMPLES / "revision-repeat.json")

    def test_ambiguous_occurrences_stay_pending_and_inherit_nothing(self):
        proposal = preview(self.project, self.decision)
        self.assertEqual(len(proposal.pending_links), 2)
        self.assertTrue(all(link.old_shot is None for link in proposal.links))
        # Pending links carry no captions, markers or inherited frame count.
        self.assertEqual(proposal.inherited_frames, 0)
        result = proposal.project
        self.assertEqual(result.cues, ())
        self.assertEqual(result.markers, ())
        self.assertEqual({(loss.kind, loss.id) for loss in result.losses},
                         {("cue", "en-first"), ("cue", "en-second"),
                          ("marker", "mark-one"), ("marker", "mark-two")})

    def test_each_new_occurrence_is_confirmed_against_its_own_old_occurrence(self):
        proposal = preview(self.project, self.decision)
        ids = {link.new_shot: link.id for link in proposal.links}
        # The new cut swaps the order; map each new use to the matching old use crosswise.
        decided = (proposal.confirm(ids["street-late"], "street-two")
                           .confirm(ids["street-early"], "street-one"))
        self.assertEqual({(l.new_shot, l.old_shot, l.state) for l in decided.links},
                         {("street-late", "street-two", "manual"),
                          ("street-early", "street-one", "manual")})
        result = decided.accept(self.project)
        by_text = {cue.text: (cue.start, cue.end) for cue in result.cues}
        # street-late sits first in the new cut and carries the second occurrence's line.
        self.assertEqual(by_text["Second appearance line."], (0, 3))
        # street-early sits second and carries the first occurrence's line.
        self.assertEqual(by_text["First appearance line."], (3, 6))
        markers = {marker.id: marker.frame for marker in result.markers}
        self.assertEqual(markers, {"mark-two": 1, "mark-one": 4})

    def test_links_follow_occurrences_when_new_order_changes_again(self):
        proposal = preview(self.project, self.decision)
        ids = {link.new_shot: link.id for link in proposal.links}
        decided = (proposal.confirm(ids["street-late"], "street-two")
                           .confirm(ids["street-early"], "street-one"))
        # The production team swaps the new shot order and the decision is reloaded.
        self.decision["shots"].reverse()
        reopened = preview(self.project, self.decision, prior_links=decided.links)
        result = reopened.project
        by_text = {cue.text: (cue.start, cue.end) for cue in result.cues}
        # street-early is now first in program order but still speaks the first line.
        self.assertEqual(by_text["First appearance line."], (0, 3))
        self.assertEqual(by_text["Second appearance line."], (3, 6))
        # Every chosen old occurrence is still attached to the same new shot id.
        self.assertEqual({link.new_shot: link.old_shot for link in reopened.links},
                         {"street-early": "street-one", "street-late": "street-two"})
        self.assertTrue(all(link.state == "manual" for link in reopened.links))

    def test_pending_link_can_be_reset_and_reconfirmed(self):
        proposal = preview(self.project, self.decision)
        link = proposal.links[0]
        once = proposal.confirm(link.id, "street-one")
        self.assertEqual(next(row for row in once.links if row.id == link.id).state, "manual")
        reset = once.confirm(link.id, None)
        self.assertEqual(next(row for row in reset.links if row.id == link.id).state, "pending")
        again = reset.confirm(link.id, "street-two")
        chosen = next(row for row in again.links if row.id == link.id)
        self.assertEqual((chosen.old_shot, chosen.state), ("street-two", "manual"))
        with self.assertRaisesRegex(ValueError, "old shot occurrence"):
            proposal.confirm(link.id, "no-such-shot")

    def test_confirmed_occurrence_links_round_trip_through_project_storage(self):
        proposal = preview(self.project, self.decision)
        ids = {link.new_shot: link.id for link in proposal.links}
        decided = (proposal.confirm(ids["street-late"], "street-two")
                           .confirm(ids["street-early"], "street-one"))
        result = decided.accept(self.project)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "repeat.json"
            save_project(result, path)
            reopened = load_project(path)
        self.assertEqual(reopened.conform_links, result.conform_links)
        self.assertEqual(reopened, result)
        # Reopening shows which old shot every new occurrence was matched to.
        self.assertEqual({link.new_shot: link.old_shot for link in reopened.conform_links},
                         {"street-late": "street-two", "street-early": "street-one"})

    def test_stored_pending_links_reopen_without_an_old_occurrence(self):
        proposal = preview(self.project, self.decision)
        result = proposal.accept(self.project)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "pending.json"
            save_project(result, path)
            reopened = load_project(path)
        self.assertEqual([link.state for link in reopened.conform_links], ["pending", "pending"])
        self.assertTrue(all(link.old_shot is None for link in reopened.conform_links))
