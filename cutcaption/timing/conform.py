"""Relocate captions and markers through an editorial cut decision.

The engine works on *shot uses* rather than source frames.  A new shot use may
inherit material from an old use even when another new use already inherits the
same material: repeated occurrences of one source clip each carry their own
dialogue and markers, and each gets its own :class:`~..model.links.ConformLink`.

Where more than one old use shows the same source range the correct match is
ambiguous, so the link stays *pending* and inherits nothing until an editor
confirms it in the preview.  Links are stored on the accepted project, survive
save/reopen and follow the occurrences themselves: swapping the order of new
shot uses never changes which old use each one carries.

Relocation walks through *source frames* (media id plus zero-based source
index), so a new use that starts partway through the old footage still picks up
the caption and marker attached to the matching frames.
"""

from dataclasses import dataclass, replace

from ..model.links import make_link
from ..model.project import Loss
from ..timing.timeline import Shot, Timeline, integer, label


@dataclass(frozen=True)
class UseRange:
    """A shot use together with its half-open program frame range."""
    shot: Shot
    start: int
    end: int

    @property
    def length(self):
        return self.end - self.start

    def covers_source(self, media, source_start, length):
        # Same media and same first source frame, and the old use must be long
        # enough to supply every source frame the new use renders.
        return (self.shot.media == media and self.shot.source_start == source_start
                and self.length >= length)


def use_ranges(timeline):
    ranges = []
    start = 0
    for shot in timeline.shots:
        end = start + len(shot.durations)
        ranges.append(UseRange(shot, start, end))
        start = end
    return tuple(ranges)


def source_candidates(old_ranges, entry):
    """Old uses whose media and source start match the new decision entry."""
    length = len(entry.durations)
    return tuple(row for row in old_ranges
                 if row.covers_source(entry.media, entry.source_start, length))


def _retain_candidate(old_ranges, entry, retain):
    old = next((row for row in old_ranges if row.shot.id == retain["shot"]), None)
    if old is None:
        raise ValueError(f"{entry['id']}: retain references unknown old shot {retain['shot']}")
    offset = integer(retain["offset"], "retain offset")
    length = len(entry["durations"])
    if (offset + length > old.length or entry["media"] != old.shot.media
            or entry["source_start"] != old.shot.source_start + offset):
        raise ValueError(f"{entry['id']}: retained source mismatches the old shot range")
    return old, offset


def _link_for_use(project, shot, new_start, new_end, old_use, state, identifier=None):
    return make_link(project.version, shot.id, new_start, new_end,
                     shot.source_start, len(shot.durations),
                     old_use.shot.id, old_use.start, old_use.start + len(shot.durations),
                     old_use.shot.source_start, state=state, identifier=identifier)


def build_links(project, decision, prior_links=()):
    """Build one link per new shot use.

    Explicit ``retain`` stays the unambiguous path and keeps the historical
    rule that a retained old frame may feed only one retained use.  A reused
    clip without ``retain`` is matched by material: a single matching old use
    links automatically, several matches stay pending for editorial review, and
    no match means fresh material with no link.

    ``prior_links`` carries editorial choices from an earlier preview of the
    same revision.  They are keyed by new shot id, so reordering the decision's
    shot list keeps every manual choice attached to its own occurrence.
    """
    old = project.timeline
    old_ranges = use_ranges(old)
    prior = {link.new_shot: link for link in prior_links
             if link.from_version == project.version and link.state == "manual"}
    links = []
    retained_frames = set()
    frame_count = 0
    for entry in decision["shots"]:
        shot = Shot.from_dict(entry)
        new_start = frame_count
        new_end = frame_count + len(shot.durations)
        retain = entry.get("retain")
        if retain is not None:
            old_use, offset = _retain_candidate(old_ranges, entry, retain)
            old_start = old_use.start + offset
            for frame in range(old_start, old_start + len(shot.durations)):
                if frame in retained_frames:
                    raise ValueError("a retained old frame may be used only once")
                retained_frames.add(frame)
            links.append(make_link(project.version, shot.id, new_start, new_end,
                                   shot.source_start, len(shot.durations),
                                   old_use.shot.id, old_start,
                                   old_start + len(shot.durations),
                                   old_use.shot.source_start + offset, state="auto"))
        else:
            candidates = source_candidates(old_ranges, shot)
            saved = prior.get(shot.id)
            candidate_ids = {row.shot.id for row in candidates}
            if saved is not None and saved.old_shot in candidate_ids:
                old_use = next(row for row in old_ranges if row.shot.id == saved.old_shot)
                links.append(_link_for_use(project, shot, new_start, new_end, old_use,
                                           "manual", identifier=saved.id))
            elif len(candidates) == 1:
                links.append(_link_for_use(project, shot, new_start, new_end, candidates[0], "auto"))
            elif len(candidates) > 1:
                links.append(make_link(project.version, shot.id, new_start, new_end,
                                       shot.source_start, len(shot.durations), state="pending"))
        frame_count = new_end
    return tuple(links)


def link_frame_maps(links):
    """One old->new program-frame dictionary per confirmed link (per occurrence).

    The two sides are aligned through source frames.  An old program frame and
    a new program frame correspond when they render the same source frame, so a
    new use that begins partway through the old footage (different
    ``source_start``) still receives the caption and marker on that footage
    rather than an offset-by-N copy of the old frames.  Per-link maps let the
    same old source frame feed several new occurrences.
    """
    maps = []
    for link in links:
        if not link.confirmed:
            continue
        frame_map = {}
        for new_delta in range(link.length):
            source_frame = link.new_source + new_delta
            old_delta = source_frame - link.old_source
            if 0 <= old_delta < (link.old_end - link.old_start):
                frame_map[link.old_start + old_delta] = link.new_start + new_delta
        maps.append(frame_map)
    return maps


def confirm_link(links, identifier, old_shot, old_ranges, new_shots, retained_ids=()):
    """Point a link at a chosen old shot use, or reset it back to pending."""
    link = next((row for row in links if row.id == identifier), None)
    if link is None:
        raise ValueError("the selected conform link no longer exists")
    new_shot = next(shot for shot in new_shots if shot.id == link.new_shot)
    if link.new_shot in retained_ids and old_shot not in (None, link.old_shot):
        raise ValueError("an explicit retain is fixed; edit the cut decision to change it")
    if old_shot is None:
        if link.state == "auto":
            raise ValueError("an automatic link cannot be reset; choose an old occurrence")
        reset = make_link(link.from_version, link.new_shot, link.new_start, link.new_end,
                          link.new_source, link.length, identifier=link.id)
        return tuple(reset if row.id == identifier else row for row in links)
    old_use = next((row for row in old_ranges if row.shot.id == old_shot), None)
    if old_use is None:
        raise ValueError("choose an old shot occurrence from the base cut")
    if old_use.shot.media != new_shot.media:
        raise ValueError("the old occurrence must show the same source material")
    if old_use.shot.source_start != new_shot.source_start:
        raise ValueError("the old occurrence must start at the same source frame")
    length = min(link.length, old_use.length)
    updated = make_link(link.from_version, link.new_shot, link.new_start, link.new_end,
                        new_shot.source_start, link.length,
                        old_use.shot.id, old_use.start, old_use.start + length,
                        old_use.shot.source_start, state="manual", identifier=link.id)
    return tuple(updated if row.id == identifier else row for row in links)


def relocate_cues(project, links):
    maps = link_frame_maps(links)
    output = []
    losses = list(project.losses)
    reserved = {cue.id for cue in project.cues}
    for cue in project.cues:
        segments = []
        removed = []
        last_source = None
        for source in range(cue.start, cue.end):
            target = next((frame_map[source] for frame_map in maps if source in frame_map), None)
            if target is None:
                removed.append(source)
                continue
            # The caption follows the occurrence it belongs to; consecutive
            # frames on one occurrence stay in a single (possibly retimed) cue.
            if segments and last_source == source - 1 and segments[-1][-1] + 1 == target:
                segments[-1].append(target)
            else:
                segments.append([target])
            last_source = source
        if removed:
            losses.append(Loss("cue", cue.id, project.version, tuple(removed)))
        if len(segments) == 1:
            start, end = segments[0][0], segments[0][-1] + 1
            output.append(replace(cue, start=start, end=end))
        elif segments:
            for index, segment in enumerate(segments, 1):
                child = f"{cue.id}~{index}"
                while child in reserved:
                    child += "~"
                reserved.add(child)
                output.append(replace(cue, id=child, parent=cue.id,
                                      start=segment[0], end=segment[-1] + 1))
    return tuple(output), tuple(losses)


def relocate_markers(project, links):
    maps = link_frame_maps(links)
    markers = []
    losses = []
    for marker in project.markers:
        target = next((frame_map[marker.frame] for frame_map in maps
                       if marker.frame in frame_map), None)
        if target is not None:
            markers.append(replace(marker, frame=target))
        else:
            losses.append(Loss("marker", marker.id, project.version, (marker.frame,)))
    return tuple(markers), tuple(losses)


def build_project(project, decision, links):
    version = label(decision["version"], "new version")
    old = project.timeline
    shots = tuple(Shot.from_dict(entry) for entry in decision["shots"])
    timeline = Timeline(old.clock, old.media, shots)
    cues, cue_losses = relocate_cues(project, links)
    markers, marker_losses = relocate_markers(project, links)
    return replace(project, version=version, timeline=timeline, cues=cues,
                   markers=markers, losses=cue_losses + marker_losses, conform_links=links)


@dataclass(frozen=True)
class Proposal:
    base: object
    decision: object
    links: tuple
    candidates: dict
    prior_links: tuple = ()

    @property
    def project(self):
        return build_project(self.base, self.decision, self.links)

    @property
    def inherited_frames(self):
        return sum(link.length for link in self.links if link.confirmed)

    @property
    def pending_links(self):
        return tuple(link for link in self.links if link.state == "pending")

    def with_links(self, links):
        return replace(self, links=tuple(links))

    def confirm(self, identifier, old_shot):
        new_shots = tuple(Shot.from_dict(entry) for entry in self.decision["shots"])
        retained_ids = frozenset(entry["id"] for entry in self.decision["shots"]
                                 if entry.get("retain") is not None)
        return self.with_links(confirm_link(
            self.links, identifier, old_shot,
            use_ranges(self.base.timeline), new_shots, retained_ids))

    def accept(self, current):
        if current != self.base:
            raise ValueError("project changed after preview; load the cut decision again")
        return build_project(current, self.decision, self.links)


def preview(project, decision, prior_links=()):
    if decision["base_version"] != project.version:
        raise ValueError("cut decision is for another project version")
    version = label(decision["version"], "new version")
    if version == project.version:
        raise ValueError("cut decision needs a distinct version")
    links = build_links(project, decision, prior_links)
    old_ranges = use_ranges(project.timeline)
    candidates = {}
    for entry in decision["shots"]:
        if entry.get("retain") is None and len(source_candidates(old_ranges, Shot.from_dict(entry))) > 1:
            candidates[entry["id"]] = source_candidates(old_ranges, Shot.from_dict(entry))
    return Proposal(project, decision, links, candidates, tuple(prior_links))
