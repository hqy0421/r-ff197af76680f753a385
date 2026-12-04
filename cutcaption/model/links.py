"""Editorial links between shot uses of two cut versions.

A :class:`ConformLink` records that one *new* shot use inherits material from
one *old* shot use.  The same underlying source material can appear more than
once in a cut; every occurrence is a distinct shot use with its own dialogue
and markers, so each new occurrence gets its own link.  A link whose correct
old occurrence cannot be determined automatically stays ``pending`` until an
editor confirms it in the conform preview.

Frame ranges are stored both as program frames (``new_range`` / ``old_range``)
and as source frames (``new_source`` / ``old_source``).  Relocation walks
through source frames, so a new use that starts partway into an old use still
inherits the caption and marker attached to the matching footage.
"""

from dataclasses import dataclass
from uuid import uuid4

from ..timing.timeline import integer, label

STATES = ("auto", "pending", "manual")


@dataclass(frozen=True)
class ConformLink:
    id: str
    from_version: str
    new_shot: str
    old_shot: str | None
    state: str
    new_start: int
    new_end: int
    old_start: int | None
    old_end: int | None
    new_source: int
    length: int
    old_source: int | None = None

    @property
    def confirmed(self):
        """A confirmed link relocates captions and markers; a pending one does not."""
        return self.state in ("auto", "manual") and self.old_shot is not None

    @classmethod
    def from_dict(cls, row):
        state = label(row["state"], "link state")
        if state not in STATES:
            raise ValueError(f"unknown link state {state}")
        old_shot = row.get("old_shot")
        new_range = row.get("new_range")
        if not new_range or len(new_range) != 2:
            raise ValueError("link needs a new frame range")
        new_start = integer(new_range[0], "new link start")
        new_end = integer(new_range[1], "new link end")
        if new_start >= new_end:
            raise ValueError("new link range must be nonempty")
        length = integer(row.get("length", new_end - new_start), "link length", 1)
        new_source = integer(row.get("new_source", 0), "new source start")
        if old_shot is not None:
            label(old_shot, "old shot id")
            ranges = row.get("old_range")
            if not ranges or len(ranges) != 2:
                raise ValueError("confirmed link needs an old frame range")
            old_start = integer(ranges[0], "old link start")
            old_end = integer(ranges[1], "old link end")
            if old_start >= old_end:
                raise ValueError("old link range must be nonempty")
            old_source = integer(row.get("old_source", new_source), "old source start")
        else:
            if row.get("old_range") is not None:
                raise ValueError("pending link must not carry an old range")
            old_start = old_end = old_source = None
        return cls(label(row["id"], "link id"), label(row["from_version"], "link base version"),
                   label(row["new_shot"], "new shot id"), old_shot, state,
                   new_start, new_end, old_start, old_end, new_source, length, old_source)

    def to_dict(self):
        data = {"id": self.id, "from_version": self.from_version, "new_shot": self.new_shot,
                "state": self.state, "new_range": [self.new_start, self.new_end],
                "length": self.length, "new_source": self.new_source}
        if self.old_shot is not None:
            data["old_shot"] = self.old_shot
            data["old_range"] = [self.old_start, self.old_end]
            data["old_source"] = self.old_source
        return data


def make_link(from_version, new_shot, new_start, new_end, new_source, length,
              old_shot=None, old_start=None, old_end=None, old_source=None,
              state="pending", identifier=None):
    if state not in STATES:
        raise ValueError(f"unknown link state {state}")
    confirmed = old_shot is not None
    if confirmed and (old_start is None or old_end is None or old_start >= old_end
                      or old_source is None):
        raise ValueError("a confirmed link needs a nonempty old range and source start")
    if not confirmed and state != "pending":
        raise ValueError("only a pending link may omit its old shot")
    if not confirmed:
        old_start = old_end = old_source = None
    return ConformLink(identifier or uuid4().hex, from_version, new_shot, old_shot, state,
                       new_start, new_end, old_start, old_end, new_source, length, old_source)
