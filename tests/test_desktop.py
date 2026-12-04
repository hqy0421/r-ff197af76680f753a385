import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock


class DesktopTests(TestCase):
    def setUp(self):
        if importlib.util.find_spec("tkinter") is None:
            self.skipTest("Tkinter not installed")
        try:
            import tkinter as tk
        except ImportError as error:
            self.skipTest(f"Tkinter unavailable: {error}")
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        self.addCleanup(root.destroy)
        root.withdraw()
        self.root = root

    def test_desktop_edit_check_conform_and_export_controls(self):
        import tkinter as tk
        from tkinter import ttk

        from cutcaption.cues import load_project
        from cutcaption.desktop import EXAMPLES, Workbench

        def button(container, name):
            children = list(container.winfo_children())
            while children:
                child = children.pop()
                if isinstance(child, ttk.Button) and child.cget("text") == name:
                    return child
                children.extend(child.winfo_children())
            self.fail(f"no button {name}")

        workbench = Workbench(self.root, load_project(EXAMPLES / "pilot.json"))
        self.root.update()
        workbench.rows.selection_set("en-street")
        self.root.update()
        workbench.text_field.delete("1.0", "end")
        workbench.text_field.insert("1.0", "Follow the amber lights.")
        button(self.root, "Apply caption").invoke()
        self.root.update()
        self.assertEqual(workbench.project.visible("en", 11)[0].text, "Follow the amber lights.")
        bridge = next(key for key, row in workbench.finding_rows.items() if row.rule == "shot-crossing")
        workbench.findings.selection_set(bridge)
        self.root.update()
        self.assertEqual(workbench.frame, 6)

        with mock.patch("cutcaption.desktop.filedialog.askopenfilename",
                        return_value=str(EXAMPLES / "revision-b.json")):
            button(self.root, "Load cut decision").invoke()
        self.assertEqual(workbench.project.version, "cut-a")
        popup = next(child for child in self.root.winfo_children() if isinstance(child, tk.Toplevel))
        button(popup, "Accept conform").invoke()
        self.root.update()
        self.assertEqual(workbench.project.version, "cut-b")
        self.assertEqual(workbench.project.visible("en", 1)[0].text, "Follow the amber lights.")
        # The reused ticket insert inherits the booth dialogue onto frames 7-9.
        self.assertEqual(workbench.project.visible("en", 7)[0].text, "Tickets, please.")

        with TemporaryDirectory() as directory:
            with mock.patch("cutcaption.desktop.filedialog.askdirectory", return_value=directory), \
                    mock.patch("cutcaption.desktop.simpledialog.askstring", return_value="release"):
                button(self.root, "Export all tracks").invoke()
            self.assertEqual({path.name for path in (Path(directory) / "release").iterdir()},
                             {"en.vtt", "zh.vtt", "review.json"})


    def test_repeated_material_preview_keeps_pending_until_each_use_is_confirmed(self):
        import tkinter as tk
        from tkinter import ttk

        from cutcaption.desktop import EXAMPLES, Workbench
        from cutcaption.model.project import load_project
        from cutcaption.workspace.conform_window import ConformPreview

        def button(container, name):
            children = list(container.winfo_children())
            while children:
                child = children.pop()
                if isinstance(child, ttk.Button) and child.cget("text") == name:
                    return child
                children.extend(child.winfo_children())
            self.fail(f"no button {name}")

        workbench = Workbench(self.root, load_project(EXAMPLES / "pilot-repeat.json"))
        self.root.update()
        with mock.patch("cutcaption.desktop.filedialog.askopenfilename",
                        return_value=str(EXAMPLES / "revision-repeat.json")):
            button(self.root, "Load cut decision").invoke()
        popup = next(child for child in self.root.winfo_children() if isinstance(child, tk.Toplevel))
        # The workbench holds the open preview; reach it through the live window.
        preview = workbench.conform_preview
        self.assertIsInstance(preview, ConformPreview)
        self.assertEqual(len(preview.proposal.pending_links), 2)

        def row_state(new_shot):
            return preview.tree.item(new_shot, "values")[2]

        self.assertEqual(row_state("street-late"), "pending")
        self.assertEqual(row_state("street-early"), "pending")
        # Before confirmation the result panel carries no inherited dialogue.
        result_ids = {preview.result_tree.item(iid, "values")[1]
                      for iid in preview.result_tree.get_children()}
        self.assertFalse(any("appearance line" in row for row in result_ids))

        # Confirm the first new occurrence against the second old appearance.
        preview.tree.selection_set("street-late")
        preview.choose_link()
        names = list(preview.choice.configure("values")[-1])
        two = next(name for name in names if name.startswith("street-two"))
        preview.choice.set(two)
        preview.apply_choice()
        self.root.update()
        self.assertEqual(row_state("street-late"), "manual")
        # Still one pending occurrence; accepting now keeps it undecided.
        preview.tree.selection_set("street-early")
        preview.choose_link()
        one = next(name for name in preview.choice.configure("values")[-1]
                   if name.startswith("street-one"))
        preview.choice.set(one)
        preview.apply_choice()
        self.root.update()
        self.assertEqual(len(preview.proposal.pending_links), 0)

        button(popup, "Accept conform").invoke()
        self.root.update()
        self.assertEqual(workbench.project.version, "cut-r2")
        # Each new occurrence speaks the line of the old occurrence it was mapped to.
        self.assertEqual(workbench.project.visible("en", 0)[0].text, "Second appearance line.")
        self.assertEqual(workbench.project.visible("en", 3)[0].text, "First appearance line.")
        # The chosen links persist on the project for the next session.
        self.assertEqual({link.new_shot: link.old_shot
                          for link in workbench.project.conform_links},
                         {"street-late": "street-two", "street-early": "street-one"})

    def test_review_menu_catalog_markers_notes_import_and_snapshot_comparison(self):
        import tkinter as tk

        from cutcaption.desktop import EXAMPLES, Workbench
        from cutcaption.model.project import load_project

        work = Workbench(self.root, load_project(EXAMPLES / "pilot.json"))
        self.root.update()
        menu = self.root.nametowidget(self.root["menu"])
        review = self.root.nametowidget(menu.entrycget("Review", "menu"))

        def open_window(label):
            before = set(self.root.winfo_children())
            review.invoke(label)
            self.root.update()
            return next(child for child in self.root.winfo_children()
                        if child not in before and isinstance(child, tk.Toplevel))

        for title in ("Find captions…", "Timeline source register…", "Review track coverage…",
                      "Compare languages…", "Speaker workload…", "Edit timeline markers…",
                      "Project settings…"):
            open_window(title).destroy()

        with TemporaryDirectory() as directory:
            target = Path(directory)
            notes = target / "review.json"
            with mock.patch("cutcaption.workspace.notes_window.filedialog.asksaveasfilename",
                            return_value=str(notes)):
                open_window("Caption review notes…").destroy()
            with mock.patch("cutcaption.workspace.comparison_window.filedialog.askopenfilename",
                            return_value=str(EXAMPLES / "pilot.json")):
                open_window("Compare project snapshots…").destroy()
            with mock.patch("cutcaption.workspace.release_reports.filedialog.askopenfilename",
                            return_value=str(EXAMPLES / "revision-b.json")):
                open_window("Preview conform impact…").destroy()
            source = target / "translation.srt"
            source.write_text("1\n00:00:00,000 --> 00:00:00,100\nFirst draft.\n", encoding="utf-8")
            with mock.patch("cutcaption.workspace.subrip_window.filedialog.askopenfilename", return_value=str(source)):
                dialog = open_window("Import SubRip subtitles…")
            toolbar = next(frame for frame in dialog.winfo_children()
                           if any(getattr(child, "cget", None) and child.winfo_class() == "TButton"
                                  and child.cget("text") == "Import ready subtitles"
                                  for child in frame.winfo_children()))
            next(child for child in toolbar.winfo_children()
                 if child.winfo_class() == "TButton" and child.cget("text") == "Import ready subtitles").invoke()
            self.root.update()
            self.assertIn("First draft.", [cue.text for cue in work.project.cues])
