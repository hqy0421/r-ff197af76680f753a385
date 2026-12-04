"""Conform preview with per-occurrence old-shot confirmation.

When one source clip appears more than once, the automatic match can be
ambiguous.  This window lists every new shot use next to the old occurrence it
inherits from, lets the editor pick the correct old occurrence (or leave it
undecided), and refreshes the resulting captions and markers live.  The chosen
links travel with the new shot ids, so reordering occurrences in a later
revision keeps every confirmation attached to its own appearance.
"""

import tkinter as tk
from tkinter import ttk

from ..timing.conform import use_ranges

UNDECIDED = "Undecided — keep pending"


class ConformPreview:
    def __init__(self, workbench, proposal):
        self.workbench = workbench
        self.proposal = proposal
        self.old_ranges = use_ranges(proposal.base.timeline)
        self.old_names = {row.shot.id: self._old_label(row) for row in self.old_ranges}
        self.window = tk.Toplevel(workbench.root)
        self.window.title(f"Conform preview | {proposal.decision['version']}")
        self.window.geometry("1080x640")
        self.window.transient(workbench.root)
        self.summary = tk.StringVar()
        ttk.Label(self.window, textvariable=self.summary, padding=(12, 10, 12, 4),
                  font=("TkDefaultFont", 10, "bold")).pack(fill="x")
        panes = ttk.Panedwindow(self.window, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=12, pady=4)
        self._build_link_panel(panes)
        self._build_result_panel(panes)
        self.buttons = ttk.Frame(self.window, padding=(12, 6))
        self.buttons.pack(fill="x")
        ttk.Button(self.buttons, text="Accept conform", command=self.accept).pack(side="left")
        ttk.Button(self.buttons, text="Discard preview", command=self.window.destroy).pack(side="left", padx=6)
        self.refresh()

    @staticmethod
    def _old_label(row):
        shot = row.shot
        return (f"{shot.id} · {shot.media} src {shot.source_start}"
                f"+{len(shot.durations)} · old frames [{row.start}, {row.end})")

    def _build_link_panel(self, parent):
        panel = ttk.LabelFrame(parent, text="New occurrence → old occurrence")
        holder = ttk.Frame(panel)
        holder.pack(fill="both", expand=True, padx=8, pady=8)
        columns = ("new", "material", "state", "old")
        self.tree = ttk.Treeview(holder, columns=columns, show="headings", height=10, selectmode="browse")
        for key, title, width in (("new", "New shot use", 150), ("material", "Source material", 170),
                                  ("state", "State", 90), ("old", "Inherits old occurrence", 320)):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=70)
        bar = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        self.tree.bind("<<TreeviewSelect>>", self.choose_link)

        controls = ttk.Frame(panel, padding=(8, 0, 8, 8))
        controls.pack(fill="x")
        ttk.Label(controls, text="Map to old occurrence:").pack(side="left")
        self.choice = ttk.Combobox(controls, state="readonly", width=48)
        self.choice.pack(side="left", padx=6)
        self.choice.bind("<<ComboboxSelected>>", self.apply_choice)
        ttk.Button(controls, text="Reset to pending", command=self.reset_choice).pack(side="left", padx=6)
        self.hint = ttk.Label(panel, wraplength=500, padding=(8, 0, 8, 8), foreground="#5a3a00")
        self.hint.pack(fill="x")
        parent.add(panel, weight=3)

    def _build_result_panel(self, parent):
        panel = ttk.LabelFrame(parent, text="Resulting captions and markers")
        self.result_tree = ttk.Treeview(panel, columns=("kind", "id", "range"),
                                        show="headings", height=16)
        for key, title, width in (("kind", "Type", 80), ("id", "ID / text", 260),
                                  ("range", "New frames", 120)):
            self.result_tree.heading(key, text=title)
            self.result_tree.column(key, width=width, minwidth=60)
        bar = ttk.Scrollbar(panel, orient="vertical", command=self.result_tree.yview)
        self.result_tree.configure(yscrollcommand=bar.set)
        self.result_tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        bar.pack(side="right", fill="y", pady=8)
        parent.add(panel, weight=2)

    @property
    def link_rows(self):
        return {link.new_shot: link for link in self.proposal.links}

    def refresh(self):
        existing = self.tree.selection()
        selected_id = existing[0] if existing else None
        self.tree.delete(*self.tree.get_children())
        for link in self.proposal.links:
            old = self.old_names.get(link.old_shot, UNDECIDED) if link.confirmed else UNDECIDED
            self.tree.insert("", "end", iid=link.new_shot,
                             values=(link.new_shot, self._material(link), link.state, old))
        if selected_id and selected_id in self.link_rows:
            self.tree.selection_set(selected_id)
        self._refresh_result()
        pending = len(self.proposal.pending_links)
        confirmed = len(self.proposal.links) - pending
        self.summary.set(
            f"{confirmed} confirmed occurrence(s), {pending} pending · "
            f"{self.proposal.inherited_frames} inherited frame(s) · "
            "pending occurrences carry no captions or markers until confirmed")
        self.choose_link()

    def _material(self, link):
        entry = next(item for item in self.proposal.decision["shots"] if item["id"] == link.new_shot)
        return f"{entry['media']} src {entry['source_start']}+{link.length}"

    def _refresh_result(self):
        self.result_tree.delete(*self.result_tree.get_children())
        result = self.proposal.project
        for cue in sorted(result.cues, key=lambda row: (row.start, row.language, row.id)):
            self.result_tree.insert("", "end", values=(
                cue.language, f"{cue.id}: {' '.join(cue.text.splitlines())}",
                f"[{cue.start}, {cue.end})"))
        for marker in result.markers:
            self.result_tree.insert("", "end", values=("Marker", marker.id, marker.frame))
        base_loss_count = len(self.proposal.base.losses)
        for loss in result.losses[base_loss_count:]:
            self.result_tree.insert("", "end", values=(
                f"Lost {loss.kind}", loss.id, ", ".join(map(str, loss.missing))))

    def _candidate_names(self, link):
        rows = self.proposal.candidates.get(link.new_shot)
        if rows is not None:
            return rows
        entry = next(item for item in self.proposal.decision["shots"]
                     if item["id"] == link.new_shot)
        if entry.get("retain") is not None:
            # Explicit retain keeps its one-to-one old-frame guarantee.
            return tuple(row for row in self.old_ranges if row.shot.id == link.old_shot)
        # Material reuse: offer every old use showing the same media and source start.
        return tuple(row for row in self.old_ranges
                     if row.shot.media == entry["media"]
                     and row.shot.source_start == entry["source_start"]
                     and row.length >= link.length)

    def choose_link(self, event=None):
        selection = self.tree.selection()
        if not selection:
            self.choice.set("")
            self.choice.configure(values=())
            self.hint.configure(text="Select a new occurrence to review its old-shot match.")
            return
        link = self.link_rows[selection[0]]
        candidates = self._candidate_names(link)
        values = [self.old_names[row.shot.id] for row in candidates]
        if link.state == "pending":
            values = [UNDECIDED, *values]
        self.choice.configure(values=values)
        current = self.old_names.get(link.old_shot) if link.confirmed else UNDECIDED
        self.choice.set(current if current in values else (values[0] if values else ""))
        if link.state == "pending":
            self.hint.configure(
                text="This material appears in more than one old shot. Confirm which old "
                     "appearance this new occurrence continues; leave it undecided if the match is unclear.")
        else:
            self.hint.configure(text="This match was resolved automatically or by an earlier confirmation.")

    def apply_choice(self, event=None):
        selection = self.tree.selection()
        if not selection:
            return
        link = self.link_rows[selection[0]]
        value = self.choice.get()
        if value == UNDECIDED:
            return
        old_shot = next((name for name, label in self.old_names.items() if label == value), None)
        if old_shot is None:
            return
        try:
            self.proposal = self.proposal.confirm(link.id, old_shot)
        except ValueError as error:
            self.workbench.show_error(error)
            return
        self.refresh()
        self.tree.selection_set(link.new_shot)

    def reset_choice(self):
        selection = self.tree.selection()
        if not selection:
            return
        link = self.link_rows[selection[0]]
        if link.state != "pending":
            self.workbench.show_error(ValueError("Only an undecided occurrence can be reset."))
            return
        try:
            self.proposal = self.proposal.confirm(link.id, None)
        except ValueError as error:
            self.workbench.show_error(error)
            return
        self.refresh()
        self.tree.selection_set(link.new_shot)

    def accept(self):
        try:
            accepted = self.proposal.accept(self.workbench.project)
        except ValueError as error:
            self.workbench.show_error(error)
            return
        pending = len(self.proposal.pending_links)
        self.workbench.refresh(accepted)
        note = f"Accepted {accepted.version}, retaining {self.proposal.inherited_frames} old frames"
        if pending:
            note += f"; {pending} occurrence(s) left pending"
        self.workbench.status.set(note)
        self.window.destroy()
