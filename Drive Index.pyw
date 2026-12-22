r"""Drive Index: search and browse archive drives while they are unplugged.

The catalog is stored in %LOCALAPPDATA%\DriveIndex\catalog.db, shared by all
versions. To release: raise VERSION, add to Changes, run build.ps1.

Changes
  0.8.1  Finds drives that need a moment before they can be read, and disks put
         in a card reader or dock that keeps its letter. Refresh button (F5).
  0.8.0  The second look: Inter for everything in the window, neutral dark
         colors, round corners on buttons, fields and lists, and labels in
         sentence case. The three lists sit in darker panels.
  0.7.0  The look shared with the other apps: new colors and fonts, an app
         icon, and the name, version and state in the top bar.
  0.6.1  When Windows refuses to eject, shows what blocked it and offers to
         release the drive instead (asks for administrator rights).
  0.6.0  Eject USB drives, by hand or automatically after indexing.
  0.5.1  Messages in the app's own dark style, listing unreadable folders
         directly. Empty folders on Mac drives no longer count as unreadable.
  0.5.0  Built as an exe in dist. Version shown in the window. Catalog moved to
         %LOCALAPPDATA%\DriveIndex.
  0.4.0  Export and import of the catalog.
  0.3.0  UX pass: larger text, icons, hints, columns that fit the window.
  0.2.0  Dark theme in Nils-Player style.
  0.1.0  First version: index, search and browse drives.
"""
import ctypes
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import catalog
import eject
import theme

VERSION = "0.8.1"
DB_PATH = os.environ.get("DRIVE_INDEX_DB") or os.path.join(
    os.environ["LOCALAPPDATA"], "DriveIndex", "catalog.db")
LIMIT = 1000
FILE_TYPES = [("Drive Index catalog", "*.driveindex"), ("Copy of catalog.db", "*.db")]
KINDS = {"Files and folders": "all", "Folders only": "dirs", "Files only": "files"}


def human(size):
    if size is None:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1000:
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.2f} TB"


def day(timestamp):
    try:
        return time.strftime("%Y-%m-%d", time.localtime(timestamp)) if timestamp else ""
    except (OSError, ValueError, OverflowError):
        return ""


def number(n):
    return f"{n:,}".replace(",", " ")


class App:
    def __init__(self, root):
        self.root = root
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        self.db = catalog.connect(DB_PATH)          # UI thread only
        self.search_db = catalog.connect(DB_PATH)   # search thread only
        self.events = queue.Queue()
        self.searches = queue.Queue()
        self.search_number = 0
        self.volumes = {}        # ident -> Volume, connected now
        self.usb = {}            # root -> (device, [roots on the same device])
        self.drives = {}         # ident -> dict, in the catalog
        self.mask = None
        self.check = 0           # number of the latest look for drives
        self.checking = False
        self.watched = {}        # root -> (ident or None, removable), see watch_drives
        self.watch_until = 0.0
        self.scanning = False
        self.cancel = threading.Event()
        self.build()
        self.reload_drives()
        threading.Thread(target=self.search_loop, daemon=True).start()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.pump()
        self.watch_drives()

    # ------------------------------------------------------------ layout

    def build(self):
        root = self.root
        root.title(f"Drive Index v{VERSION}")
        scale = root.winfo_fpixels("1i") / 96
        self.px = lambda n: int(n * scale)
        root.geometry(f"{self.px(1240)}x{self.px(740)}")
        root.minsize(self.px(980), self.px(480))
        theme.apply(root, self.px)
        self.icons = theme.icons(root, self.px)
        pad, edge = self.px(8), self.px(16)

        top = ttk.Frame(root, padding=(edge, 0), height=self.px(theme.BAR_H))
        top.pack(fill="x")
        top.pack_propagate(False)
        theme.wordmark(top, self.px, "Drive Index").pack(side="left")
        ttk.Label(top, text=f"v{VERSION}", style="Version.TLabel").pack(
            side="left", padx=(self.px(12), pad))
        self.token = ttk.Label(top, text="Ready", style="Token.TLabel", width=8, anchor="e")
        self.token.pack(side="right", padx=(edge, 0))
        tk.Frame(root, bg=theme.SEP, height=1).pack(fill="x")
        self.query = tk.StringVar()
        self.entry = ttk.Entry(top, textvariable=self.query, font=theme.FONT,
                               placeholder="Search file and folder names")
        self.entry.pack(side="left", fill="x", expand=True, padx=pad)
        self.kind = tk.StringVar(value="Files and folders")
        kind = ttk.Combobox(top, textvariable=self.kind, values=list(KINDS), state="readonly",
                            width=17, font=theme.FONT)
        kind.pack(side="left")
        self.only_selected = tk.BooleanVar()
        ttk.Checkbutton(top, text="Selected drive only", variable=self.only_selected,
                        command=self.queue_search).pack(side="left", padx=(pad, 0))
        kind.bind("<<ComboboxSelected>>", lambda e: self.queue_search())
        self.query.trace_add("write", lambda *a: self.queue_search())
        self.entry.bind("<Escape>", lambda e: self.query.set(""))
        root.bind("<Control-f>", lambda e: (self.entry.focus(), self.entry.select_range(0, "end")))

        self.status = tk.StringVar()
        bottom = ttk.Frame(root, padding=(edge, pad))
        bottom.pack(side="bottom", fill="x")
        tk.Frame(root, bg=theme.SEP, height=1).pack(side="bottom", fill="x")
        self.catalog_button = ttk.Button(bottom, text="Catalog…", command=self.catalog_menu)
        self.catalog_button.pack(side="right", padx=(pad, 0))
        ttk.Label(bottom, textvariable=self.status, style="Status.TLabel").pack(
            side="left", fill="x", expand=True)

        panes = ttk.PanedWindow(root, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=edge, pady=self.px(12))

        left = ttk.Frame(panes)
        panes.add(left)
        self.eject_when_done = tk.BooleanVar()
        self.refused = []        # [(volume, roots on its device, blocker)]
        self.auto_eject = False  # same value, readable from the worker thread
        options = ttk.Frame(left)
        options.pack(side="bottom", fill="x", pady=(self.px(8), 0))
        ttk.Checkbutton(options, text="Eject when done", variable=self.eject_when_done,
                        command=self.set_auto_eject).pack(side="left")
        ttk.Button(options, text="Refresh", style="Quiet.TButton",
                   command=self.refresh).pack(side="right")
        root.bind("<F5>", lambda e: self.refresh())
        buttons = ttk.Frame(left)
        buttons.pack(side="bottom", fill="x", pady=(self.px(8), 0))
        self.scan_button = ttk.Button(buttons, style="Accent.TButton", command=self.start_scan)
        self.scan_button.pack(side="left", fill="x", expand=True)
        self.eject_button = ttk.Button(buttons, text="Eject", command=self.eject_selected)
        self.eject_button.pack(side="right", padx=(self.px(6), 0))
        self.stop_button = ttk.Button(buttons, text="Stop", command=self.cancel.set)
        self.drive_list = self.make_tree(left, "Drive", 215, (
            ("state", "Letter", 60), ("indexed", "Indexed", 95)), selectmode="extended",
            style="Flat.Treeview")
        self.drive_list.tag_configure("offline", foreground=theme.DIM)
        self.drive_list.bind("<<TreeviewSelect>>", self.drive_selected)
        self.drive_list.bind("<Button-3>", self.drive_menu)

        self.right = ttk.Frame(panes)
        panes.add(self.right, weight=1)
        self.browse_frame = ttk.Frame(self.right)
        self.browse = self.make_tree(self.browse_frame, "Name", 480, (
            ("size", "Size", 90), ("date", "Modified", 105)))
        self.browse.bind("<<TreeviewOpen>>", lambda e: self.expand(self.browse.focus()))
        self.result_frame = ttk.Frame(self.right)
        self.results = self.make_tree(self.result_frame, "Name", 265, (
            ("drive", "Drive", 170), ("folder", "Folder", 190), ("size", "Size", 85),
            ("date", "Modified", 105)), style="Flat.Treeview")
        self.results.bind("<Double-1>", lambda e: self.results.identify_row(e.y)
                          and self.show_in_tree())
        self.results.bind("<Return>", lambda e: self.show_in_tree())
        self.entry.bind("<Down>", self.focus_results)
        for tree in (self.browse, self.results):
            tree.bind("<<TreeviewSelect>>", self.show_path)
            tree.bind("<Button-3>", self.entry_menu)
        self.browse_frame.pack(fill="both", expand=True)
        self.hint = ttk.Label(self.right, style="Hint.TLabel", justify="center")
        self.entry.focus()

    def make_tree(self, parent, title, width, columns, selectmode="browse", style="Treeview"):
        box = theme.well(parent)
        box.pack(fill="both", expand=True)
        tree = ttk.Treeview(box, columns=[c[0] for c in columns], selectmode=selectmode,
                            style=style)
        bar = ttk.Scrollbar(box, command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.heading("#0", text=title, anchor="w")
        tree.column("#0", width=self.px(width), minwidth=self.px(100))
        for key, text, column_width in columns:
            anchor = {"size": "e", "date": "center"}.get(key, "w")
            tree.heading(key, text=text, anchor=anchor)
            tree.column(key, width=self.px(column_width), anchor=anchor, stretch=False)
        tree.bind("<Configure>", lambda e: self.fit_columns(tree, e.width))
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        return tree

    def fit_columns(self, tree, width):
        """Share the spare width between name and folder, so no column is cut off."""
        columns = tree["columns"]
        spare = width - self.px(4) - sum(tree.column(c, "width") for c in columns if c != "folder")
        if "folder" in columns:
            tree.column("folder", width=max(spare * 45 // 100, self.px(60)))
            spare = spare * 55 // 100
        tree.column("#0", width=max(spare, self.px(100)))

    def show(self, frame):
        other = self.result_frame if frame is self.browse_frame else self.browse_frame
        other.pack_forget()
        frame.pack(fill="both", expand=True)

    def message(self, text, details="", title="Drive Index", buttons=("OK",)):
        return theme.dialog(self.root, self.px, title, text, buttons, details)

    def set_hint(self, text=""):
        """Explain an otherwise empty right-hand side."""
        self.hint.configure(text=text)
        if text:
            self.hint.place(relx=0.5, rely=0.4, anchor="center")
            self.hint.lift()
        else:
            self.hint.place_forget()

    def show_path(self, event):
        picked = event.widget.selection()
        if picked and picked[0].isdigit() and not self.scanning:
            self.status.set("\\".join(n for _, n in catalog.ancestry(self.db, int(picked[0]))))

    def icon(self, is_dir, frames):
        return self.icons["folder" if is_dir else "frames" if frames else "file"]

    # ------------------------------------------------------------ background work

    def pump(self):
        """Run callbacks that worker threads have handed to the UI thread."""
        try:
            while True:
                self.events.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(40, self.pump)

    def watch_drives(self):
        """Look for drives when a letter comes or goes, which the mask shows without
        waking any drive. Two cases do not change the mask, so those letters are
        read again: card readers and docks that keep their letter when empty, and,
        for a minute, a new drive that is not readable yet."""
        mask = catalog.drive_mask()
        if mask != self.mask:
            self.mask = mask
            self.watch_until = time.monotonic() + 60
            self.find_drives()
        elif not self.checking:
            fresh = time.monotonic() < self.watch_until
            again = {root: ident for root, (ident, removable) in self.watched.items()
                     if removable or fresh}
            if again:
                self.find_drives(again)
        self.root.after(2000, self.watch_drives)

    def find_drives(self, known=None, then=None):
        """Read all drives on a thread. With known ({root: ident}), only if one of
        those has changed. then() runs once the list is up to date."""
        self.check += 1
        mine, self.checking = self.check, True

        def work():
            result = None
            try:
                if known is None or any(catalog.ident_at(r) != i for r, i in known.items()):
                    volumes = catalog.list_volumes()
                    at = {v.root: v.ident for v in volumes}
                    watched = {root: (at.get(root), removable)
                               for root, removable in catalog.drive_roots()
                               if removable or root not in at}
                    result = {v.ident: v for v in volumes}, eject.usb_devices(), watched
            finally:
                self.events.put(lambda: self.drives_found(mine, result, then))
        threading.Thread(target=work, daemon=True).start()

    def drives_found(self, mine, result, then):
        if mine != self.check:
            return  # a newer look has started
        self.checking = False
        if result:
            self.volumes, self.usb, self.watched = result
            self.reload_drives()
        if then:
            then()

    def refresh(self):
        def report():
            if self.scanning:
                return
            system = os.environ.get("SystemDrive", "C:") + "\\"
            count = sum(v.root != system for v in self.volumes.values())
            text = f"{count} drive{'s' * (count != 1)} connected"
            unread = [root[:2] for root, (ident, _) in self.watched.items() if ident is None]
            if unread:
                text += f". Nothing readable at {', '.join(unread)}"
            self.status.set(text)
        self.watch_until = time.monotonic() + 60
        if not self.scanning:
            self.status.set("Looking for drives…")
        self.find_drives(then=report)

    # ------------------------------------------------------------ drives

    def reload_drives(self):
        self.drives = {d["ident"]: d for d in catalog.drives(self.db)}
        selected = self.drive_list.selection()
        self.drive_list.delete(*self.drive_list.get_children())
        system = os.environ.get("SystemDrive", "C:") + "\\"
        rows = [(d["label"], ident) for ident, d in self.drives.items()]
        rows += [(v.label, ident) for ident, v in self.volumes.items()
                 if ident not in self.drives and v.root != system]
        for label, ident in sorted(
                rows, key=lambda r: (r[1] not in self.volumes, r[0].lower())):
            volume, drive = self.volumes.get(ident), self.drives.get(ident)
            state = volume.root[:2] if volume else ""
            self.drive_list.insert("", "end", ident, text=label, image=self.icons["drive"], values=(
                state, day(drive["scanned_at"]) if drive else "Not yet"),
                tags=() if volume else ("offline",))
        self.drive_list.selection_set([i for i in selected if self.drive_list.exists(i)])
        self.update_scan_button()
        if not self.query.get().strip():
            self.browse_drive(self.selected_drive())
        if not self.scanning and not self.selected_drive():
            self.show_totals()

    def update_scan_button(self):
        chosen = [i for i in self.drive_list.selection() if i in self.volumes]
        if self.scanning:
            text = "Working…"
        elif not chosen:
            text = "Select a connected drive"
        else:
            verb = "Index" if any(i not in self.drives for i in chosen) else "Re-index"
            text = f"{verb} {len(chosen)} drives" if len(chosen) > 1 else f"{verb} drive"
        new = any(i not in self.drives for i in chosen)
        self.scan_button.configure(
            text=text, style="Accent.TButton" if new else "TButton", state="normal" if chosen and not self.scanning else "disabled")

        self.eject_button.configure(
            state="normal" if self.ejectable() and not self.scanning else "disabled")

    # ------------------------------------------------------------ eject

    def set_auto_eject(self):
        self.auto_eject = self.eject_when_done.get()

    def ejectable(self):
        """Selected volumes that are on a USB device."""
        return [self.volumes[i] for i in self.drive_list.selection()
                if i in self.volumes and self.volumes[i].root in self.usb]

    def eject_selected(self):
        chosen = self.ejectable()
        if self.scanning or not chosen:
            return
        allowed = {v.root for v in chosen}
        also = {root for v in chosen for root in self.usb[v.root][1]} - allowed
        if also:
            names = ", ".join(sorted(
                next((v.label for v in self.volumes.values() if v.root == root), "Drive")
                + f" ({root[:2]})" for root in also))
            if self.message(f"Windows can only eject the whole USB device, so this also "
                            f"ejects {names}.", title="Eject",
                            buttons=("Eject all", "Cancel")) != "Eject all":
                return
            allowed |= also

        def job(_db):
            done, problems = self.eject_volumes(chosen, allowed)
            return (f"Safe to unplug: {', '.join(done)}" if done else "Nothing ejected"), problems
        self.run_job(job, f"Ejecting {', '.join(v.label for v in chosen)}…")

    def eject_volumes(self, volumes, allowed):
        """Eject the devices holding these volumes, unless that would also take
        a drive letter outside `allowed`. Runs on the worker thread."""
        done, problems, ejected, refused = [], [], set(), set()
        usb = eject.usb_devices()  # fresh: letters may have moved since the click
        for volume in volumes:
            device, roots = usb.get(volume.root, (None, []))
            if device is None:
                continue
            if device in ejected:
                done.append(volume.label)
                continue
            if device in refused:
                continue
            now = catalog.read_volume(volume.root)
            if now is None or now.ident != volume.ident:
                problems.append(f"{volume.label}: not ejected, it is no longer at "
                                f"{volume.root[:2]}")
            elif not set(roots) <= allowed:
                others = ", ".join(root[:2] for root in roots if root not in allowed)
                problems.append(f"{volume.label}: not ejected, because {others} is on the same "
                                "USB device.")
            elif eject.eject(device):
                ejected.add(device)
                done.append(volume.label)
            else:
                refused.add(device)
                self.refused.append((volume, roots, eject.blocker(device)))
        return done, problems

    def offer_release(self):
        """Windows refused an eject: explain why, and offer the admin way."""
        waiting, self.refused = self.refused, []
        agreed = []
        for volume, roots, blocker in waiting:
            if blocker and blocker != "System":
                why = f"{blocker} is using it. Close that program and try again, or release it."
            elif blocker:
                why = ("It is held by Windows or a driver, not by a program you have open.")
            else:
                why = "Something is still using it."
            if self.message(
                    f"Windows would not eject {volume.label}. {why}\n\nRelease drive asks for "
                    "administrator rights, checks that no files are open, then takes the drive "
                    "offline so it is safe to unplug. To use it again, plug it back in.",
                    title="Eject", buttons=("Release drive", "Cancel")) == "Release drive":
                agreed.append((volume, {v.root: v.ident for v in self.volumes.values()
                                        if v.root in roots}))
        if not agreed or self.scanning:
            return

        def job(_db):
            done, problems = [], []
            for volume, expected in agreed:
                code = eject.release_elevated(expected, os.path.abspath(__file__))
                if code == eject.RELEASED:
                    done.append(volume.label)
                    continue
                reason = {
                    eject.IN_USE: "a program still has files open on it. Close it and try again.",
                    eject.CHANGED: "the connected drives changed. Try again.",
                    eject.DECLINED: "administrator rights were not given.",
                    eject.NO_ACCESS: "Windows did not give access to it.",
                }.get(code, f"it could not be taken offline (code {code}).")
                problems.append(f"{volume.label}: not released, {reason} Do not unplug it yet.")
            return (f"Safe to unplug: {', '.join(done)}" if done else "Nothing released"), problems
        self.run_job(job, "Releasing…")

    def show_totals(self):
        if not self.drives:
            self.status.set("No drives indexed yet")
            return
        files = sum(d["files"] for d in self.drives.values())
        count = len(self.drives)
        self.status.set(f"{count} drive{'s' * (count != 1)} indexed · {number(files)} files")

    def selected_drive(self):
        for ident in self.drive_list.selection():
            if ident in self.drives:
                return self.drives[ident]
        return None

    def drive_selected(self, _event=None):
        self.update_scan_button()
        if self.query.get().strip():
            if self.only_selected.get():
                self.queue_search()
            return
        self.browse_drive(self.selected_drive())

    def browse_drive(self, drive):
        if drive:
            self.set_hint()
        elif self.drive_list.selection():
            self.set_hint("This drive is not indexed yet.\nClick Index to add it to the catalog.")
        elif self.drives:
            self.set_hint("Select a drive to browse it,\nor search all drives above.")
        else:
            self.set_hint("Select your drives on the left, then click Index.\n"
                          "Drives are only read, never written to.")
        root_id = str(drive["first_id"]) if drive else None
        if root_id and self.browse.exists(root_id):
            return
        self.browse.delete(*self.browse.get_children())
        if drive:
            used = drive["size"] - drive["free"]
            self.browse.insert("", "end", root_id, text=drive["label"], open=True,
                               image=self.icons["drive"], values=(human(used), ""))
            self.browse.insert(root_id, "end", f"{root_id}-wait")
            self.expand(root_id)
            if not self.scanning:
                note = (f", {drive['errors']} folders could not be read"
                        if drive["errors"] else "")
                self.status.set(
                    f"{drive['label']}: {number(drive['files'])} files in "
                    f"{number(drive['folders'])} folders, {human(drive['free'])} free of "
                    f"{human(drive['size'])} when indexed{note}")

    def drive_menu(self, event):
        ident = self.drive_list.identify_row(event.y)
        if not ident:
            return
        if ident not in self.drive_list.selection():
            self.drive_list.selection_set(ident)
        drive = self.drives.get(ident)
        menu = tk.Menu(self.root, tearoff=False)
        idle = "disabled" if self.scanning else "normal"
        menu.add_command(label=self.scan_button["text"], command=self.start_scan,
                         state=str(self.scan_button["state"]))
        menu.add_command(label="Eject", command=self.eject_selected,
                         state=str(self.eject_button["state"]))
        if drive and drive["errors"]:
            menu.add_command(label="Show unreadable folders",
                             command=lambda: self.show_errors(drive))
        if drive:
            menu.add_command(label="Remove from catalog", state=idle,
                             command=lambda: self.forget(drive))
        menu.tk_popup(event.x_root, event.y_root)

    def catalog_menu(self):
        menu = tk.Menu(self.root, tearoff=False)
        idle = "disabled" if self.scanning else "normal"
        menu.add_command(label="Export catalog…", command=self.export_catalog,
                         state=idle if self.drives else "disabled")
        menu.add_command(label="Import catalog…", command=self.import_catalog, state=idle)
        menu.add_separator()
        menu.add_command(label="Open catalog folder", command=lambda: os.startfile(
            os.path.dirname(DB_PATH)))
        button = self.catalog_button
        menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() - menu.winfo_reqheight())

    def export_catalog(self):
        path = filedialog.asksaveasfilename(
            title="Export catalog", defaultextension=".driveindex", filetypes=FILE_TYPES[:1],
            initialfile=f"Drive Index {time.strftime('%Y-%m-%d')}.driveindex")
        if path:
            def job(db):
                count = catalog.export_catalog(db, path, self.reporter("Exporting"),
                                               self.cancel.is_set)
                return (f"Exported {count} drive{'s' * (count != 1)} to {os.path.normpath(path)} "
                        f"({human(os.path.getsize(path))})"), []
            self.run_job(job, "Exporting…", can_stop=True)

    def import_catalog(self):
        path = filedialog.askopenfilename(title="Import catalog", filetypes=FILE_TYPES)
        if path:
            def job(db):
                added, updated, skipped = catalog.import_catalog(
                    db, path, self.reporter("Importing"), self.cancel.is_set)
                return (f"Import finished: {len(added)} added, {len(updated)} updated, "
                        f"{len(skipped)} already up to date"), []
            self.run_job(job, "Importing…", can_stop=True)

    def reporter(self, verb):
        return lambda label: self.events.put(lambda: self.status.set(f"{verb} {label}…"))

    def show_errors(self, drive):
        self.message(f"These folders on {drive['label']} could not be read:",
                     self.error_list(self.db, drive["id"]), title="Unreadable folders")

    @staticmethod
    def error_list(db, drive_id):
        return "\n".join(f"{path}: {message}" for path, message in db.execute(
            "SELECT path, message FROM scan_errors WHERE drive_id=? LIMIT 500", (drive_id,)))

    def forget(self, drive):
        if self.message(f"Remove {drive['label']} from the catalog?\n\nThe drive itself is not "
                        "touched, but you need to plug it in again to index it.",
                        title="Remove from catalog", buttons=("Remove", "Cancel")) == "Remove":
            self.run_job(lambda db: catalog.forget(db, drive["id"]),
                         f"Removing {drive['label']}…")

    def start_scan(self):
        if self.scanning:
            return
        chosen = [self.volumes[i] for i in self.drive_list.selection() if i in self.volumes]
        if not chosen:
            self.message("Select a connected drive first.")
            return

        def job(db):
            done, problems, finished = [], [], []
            for volume in chosen:
                # The letter may have been reassigned while earlier drives were scanned.
                now = catalog.read_volume(volume.root)
                if now is None or now.ident != volume.ident:
                    problems.append(f"{volume.label}: no longer connected")
                    continue

                def progress(files, folders, path, label=now.label):
                    self.events.put(lambda: self.status.set(
                        f"Indexing {label}: {number(files)} files, {number(folders)} folders"
                        f"   {path[:110]}"))
                try:
                    errors = catalog.scan(db, now, progress, self.cancel.is_set)
                    done.append(now.label)
                    finished.append(now)
                    if errors:
                        drive_id = db.execute("SELECT id FROM drives WHERE ident=?",
                                              (now.ident,)).fetchone()[0]
                        problems.append(f"{now.label}: indexed, but {errors} "
                                        f"folder{'s' * (errors != 1)} could not be read.\n"
                                        + self.error_list(db, drive_id))
                except catalog.ScanCancelled:
                    problems.append(f"{now.label}: stopped, nothing changed in the catalog")
                    break
                except (catalog.DriveLost, OSError, sqlite3.Error) as error:
                    problems.append(f"{now.label}: not indexed. {error}")
                self.events.put(self.reload_drives)
            summary = f"Indexed {', '.join(done)}" if done else "Nothing indexed"
            if self.auto_eject and finished and not self.cancel.is_set():
                self.events.put(lambda: self.status.set("Ejecting…"))
                ejected, trouble = self.eject_volumes(finished, {v.root for v in finished})
                problems += trouble
                if ejected:
                    summary += f". Safe to unplug: {', '.join(ejected)}"
            return summary, problems
        self.run_job(job, "Starting…", can_stop=True)

    def run_job(self, job, message, can_stop=False):
        """One catalog-changing job at a time, on its own thread and connection."""
        self.scanning = True
        self.token.configure(text="Working", style="Busy.Token.TLabel")
        self.cancel.clear()
        self.update_scan_button()
        if can_stop:
            self.stop_button.pack(side="right", padx=(self.px(6), 0))
        self.status.set(message)

        def work():
            summary, problems = None, []
            try:
                db = catalog.connect(DB_PATH)
                try:
                    summary, problems = job(db) or (None, [])
                finally:
                    db.close()
            except catalog.ScanCancelled:
                summary = "Stopped, nothing changed"
            except catalog.NotACatalog as error:
                problems = [str(error)]
            except Exception as error:
                problems = [f"{type(error).__name__}: {error}"]
            self.events.put(lambda: self.job_done(summary, problems))
        # Not a daemon: closing the window lets the rollback finish.
        threading.Thread(target=work).start()

    def job_done(self, summary, problems):
        self.scanning = False
        self.token.configure(text="Ready", style="Token.TLabel")
        self.stop_button.pack_forget()
        self.browse.delete(*self.browse.get_children())
        self.reload_drives()
        self.drive_selected()
        if self.query.get().strip():
            self.queue_search()
        if summary:
            self.status.set(summary)
        text = details = ""
        if problems:
            # The first line of each problem is the message; the rest is detail.
            parts = [problem.partition("\n") for problem in problems]
            text = "\n\n".join(head for head, _, _ in parts)
            details = "\n".join(rest for _, _, rest in parts if rest)
        if text or self.refused:
            self.root.after_idle(lambda: (text and self.message(text, details),
                                          self.refused and self.offer_release()))

    # ------------------------------------------------------------ browsing

    def expand(self, item):
        """Load a folder's contents the first time it is opened."""
        kids = self.browse.get_children(item)
        if len(kids) != 1 or not kids[0].endswith("-wait"):
            return
        self.browse.delete(kids[0])
        rows = catalog.children(self.db, int(item), 5001)
        for row in rows[:5000]:
            self.add_child(item, row)
        if len(rows) > 5000:
            self.browse.insert(item, "end", f"{item}-more",
                               text="… more files here than can be listed; use search")

    def add_child(self, parent, row):
        entry_id, name, is_dir, size, mtime, frames = row
        item = str(entry_id)
        self.browse.insert(parent, "end", item, text=self.title(name, frames),
                           values=(human(size), day(mtime)), image=self.icon(is_dir, frames))
        if is_dir:
            self.browse.insert(item, "end", f"{item}-wait")

    @staticmethod
    def title(name, frames):
        return f"{name}   ({number(frames)} frames)" if frames else name

    def show_in_tree(self):
        picked = self.results.selection()
        chain = catalog.ancestry(self.db, int(picked[0])) if picked else []
        if not chain:
            return
        drive = next((d for d in self.drives.values() if d["first_id"] == chain[0][0]), None)
        if not drive:
            return
        self.query.set("")
        self.show(self.browse_frame)
        self.drive_list.selection_set(drive["ident"])
        self.drive_list.see(drive["ident"])
        self.browse_drive(drive)
        for entry_id, _ in chain[:-1]:
            self.expand(str(entry_id))
            self.browse.item(str(entry_id), open=True)
        target = str(chain[-1][0])
        if not self.browse.exists(target):  # beyond the 5000 listed
            target = str(chain[-2][0])
        self.browse.selection_set(target)
        self.browse.focus(target)
        self.browse.focus_set()
        self.root.after_idle(lambda: self.browse.exists(target) and self.browse.see(target))

    def entry_menu(self, event):
        tree = event.widget
        item = tree.identify_row(event.y)
        if not item.isdigit():
            return
        tree.selection_set(item)
        chain = catalog.ancestry(self.db, int(item))
        if not chain:
            return
        drive = next((d for d in self.drives.values() if d["first_id"] == chain[0][0]), None)
        volume = self.volumes.get(drive["ident"]) if drive else None
        names = [name for _, name in chain]
        menu = tk.Menu(self.root, tearoff=False)
        if tree is self.results:
            menu.add_command(label="Show in folder tree", command=self.show_in_tree)
        menu.add_command(label="Open in Explorer" if volume else
                         "Open in Explorer (drive is unplugged)",
                         state="normal" if volume else "disabled",
                         command=lambda: self.open_explorer(volume, names[1:]))
        menu.add_command(label="Copy name", command=lambda: self.copy(names[-1]))
        menu.add_command(label="Copy path", command=lambda: self.copy("\\".join(names)))
        menu.tk_popup(event.x_root, event.y_root)

    def copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def open_explorer(self, volume, names):
        path = os.path.join(volume.root, *names)
        if os.path.exists(path):
            subprocess.Popen(f'explorer /select,"{path}"')
            return
        folder = os.path.dirname(path)  # a collapsed sequence, or moved since indexing
        if os.path.isdir(folder):
            os.startfile(folder)
        else:
            self.message("That folder is no longer on the drive. Index the drive again to "
                         "update the catalog.")

    # ------------------------------------------------------------ search

    def queue_search(self):
        self.search_number += 1
        mine = self.search_number
        text = self.query.get().strip()
        self.search_db.interrupt()
        if not text:
            self.show(self.browse_frame)
            self.browse_drive(self.selected_drive())
            return
        drive = self.selected_drive() if self.only_selected.get() else None
        if self.only_selected.get() and not drive:
            self.show_results(mine, [], "Select an indexed drive on the left first.")
            return
        request = (mine, text, KINDS[self.kind.get()], drive)
        self.root.after(120, lambda: mine == self.search_number and self.searches.put(request))

    def search_loop(self):
        while True:
            mine, text, kind, drive = self.searches.get()
            if mine != self.search_number:
                continue
            rows, message = [], None
            try:
                found = catalog.search(self.search_db, text, kind, drive, LIMIT)
                if found is None:
                    message = "Type at least three characters."
                else:
                    for row in found:
                        chain = catalog.ancestry(self.search_db, row[0])
                        if chain:
                            names = [name for _, name in chain]
                            rows.append((row, names[0], "\\".join(names[1:-1])))
                    capped = any(sum(r[2] == d for r in found) >= LIMIT for d in (0, 1))
                    message = (f"First {number(len(rows))} matches shown. Add another word to "
                               "narrow it down." if capped else
                               f"{number(len(rows))} match{'es' * (len(rows) != 1)}" if rows else
                               "No matches")
            except sqlite3.Error as error:
                if mine != self.search_number:
                    continue  # interrupted by newer typing
                message = f"Search failed: {error}"
            self.events.put(lambda m=mine, r=rows, t=message: self.show_results(m, r, t))

    def show_results(self, mine, rows, message):
        if mine != self.search_number:
            return
        self.results.delete(*self.results.get_children())
        roots = {d["first_id"] for d in self.drives.values()}
        for (entry_id, name, is_dir, size, mtime, frames), drive, folder in rows:
            self.results.insert("", "end", str(entry_id), text=self.title(name, frames),
                                values=(drive, folder, human(size), day(mtime)),
                                image=self.icons["drive"] if entry_id in roots
                                else self.icon(is_dir, frames))
        self.show(self.result_frame)
        self.set_hint("" if rows else message)
        if not self.scanning:
            self.status.set(message)

    def focus_results(self, _event):
        rows = self.results.get_children()
        if rows and self.query.get().strip():
            self.results.focus_set()
            self.results.focus(rows[0])
            self.results.selection_set(rows[0])

    def close(self):
        if self.scanning and self.message(
                "Still working. Stop and close?\n\nA drive that is half indexed keeps its "
                "previous index.", buttons=("Stop and close", "Keep working")) != "Stop and close":
            return
        self.cancel.set()
        self.root.destroy()
        # Closing the last connection folds the WAL file back into catalog.db,
        # so that copying catalog.db alone is a complete backup.
        self.search_db.interrupt()
        for db in (self.search_db, self.db):
            try:
                db.close()
            except sqlite3.Error:
                pass


def release_main(arguments):
    """Second copy of the app, running as administrator. Opens no window."""
    def read_ident(root):
        volume = catalog.read_volume(root)
        return volume.ident if volume else None
    pairs = (argument.partition("=") for argument in arguments)
    return eject.release({f"{letter}:\\": ident for letter, _, ident in pairs}, read_ident)


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except OSError:
        pass
    root = tk.Tk()
    app = App(root)
    theme.dark_titlebar(root)
    return root, app


if __name__ == "__main__":
    if sys.argv[1:2] == ["--release"]:
        try:
            code = release_main(sys.argv[2:])
        except Exception:
            code = eject.FAILED
        sys.exit(code)
    try:
        main()[0].mainloop()
    except Exception as error:
        messagebox.showerror("Drive Index", f"{type(error).__name__}: {error}")
        sys.exit(1)
