import os
import tempfile
import unittest

import catalog


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "drive")
        self.db = catalog.connect(os.path.join(self.tmp.name, "catalog.db"))
        self.addCleanup(self.db.close)
        self.put("ClientX/Masters/Final Master.mov", 100)
        self.put("ClientX/Björn intervju.wav", 50)
        self.put("Mac/Målning.txt", 5)  # decomposed å, as Mac drives store it
        self.put("$RECYCLE.BIN/junk master.mov", 1)
        for i in range(20):
            self.put(f"vfx/shot_{i:06d}.exr", 2)

    def put(self, path, size=1):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(b"x" * size)

    def volume(self, label="ARC-001", ident="one"):
        return catalog.Volume(self.root, label, ident, "NTFS", 1000, 10)

    def scan(self, volume=None, **kw):
        kw.setdefault("still_there", lambda: True)
        return catalog.scan(self.db, volume or self.volume(), **kw)

    def names(self, text, **kw):
        return [r[1] for r in catalog.search(self.db, text, **kw)]

    def check_index(self):
        # External-content check is per table over all entries, so compare row counts.
        for table, is_dir in (("fts_dirs", 1), ("fts_files", 0)):
            docs = self.db.execute(f"SELECT count(*) FROM {table}_docsize").fetchone()[0]
            real = self.db.execute("SELECT count(*) FROM entries WHERE is_dir=?",
                                   (is_dir,)).fetchone()[0]
            self.assertEqual(docs, real)

    def test_search(self):
        self.assertEqual(self.scan(), 0)
        self.assertEqual(self.names("master"), ["Masters", "Final Master.mov"])
        self.assertEqual(self.names("master", kind="dirs"), ["Masters"])
        self.assertEqual(self.names("master final"), ["Final Master.mov"])
        self.assertEqual(self.names("bjorn"), ["Björn intervju.wav"])
        self.assertEqual(self.names("BJÖRN"), ["Björn intervju.wav"])
        self.assertEqual(self.names("målning"), ["Målning.txt"])
        self.assertEqual(self.names("final ma"), ["Final Master.mov"])
        self.assertEqual(self.names("final zz"), [])
        self.assertEqual(self.names('a"b" OR'), [])
        self.assertIsNone(catalog.search(self.db, "ma"))
        self.assertEqual(self.names("arc-001"), ["ARC-001"])

    def test_paths_sizes_and_sequences(self):
        self.scan()
        hit = catalog.search(self.db, "final master")[0]
        self.assertEqual([n for _, n in catalog.ancestry(self.db, hit[0])],
                         ["ARC-001", "ClientX", "Masters", "Final Master.mov"])
        self.assertEqual(catalog.search(self.db, "clientx")[0][3], 150)
        sequence = catalog.search(self.db, "shot_")[0]
        self.assertEqual((sequence[1], sequence[3], sequence[5]),
                         ("shot_[000000-000019].exr", 40, 20))
        drive = catalog.drives(self.db)[0]
        self.assertEqual((drive["files"], drive["folders"]), (23, 4))

    def test_photos_stay_individual(self):
        photos = [(f"IMG_{i:04d}.jpg", 1, 0) for i in range(300)]
        sony = [(f"DSC{i:05d}.jpg", 1, 0) for i in range(300)]
        lapse = [(f"timelapse_{i:05d}.jpg", 1, 0) for i in range(300)]
        self.assertEqual(len(catalog.collapse_sequences(photos)), 300)
        self.assertEqual(len(catalog.collapse_sequences(sony)), 300)
        self.assertEqual(len(catalog.collapse_sequences(lapse)), 1)

    def test_rescan_replaces_and_other_drives_survive(self):
        self.scan()
        self.scan(self.volume("ARC-002", "two"))
        os.remove(os.path.join(self.root, "ClientX/Masters/Final Master.mov"))
        self.put("ClientX/new thing.mov")
        self.scan()
        one, two = catalog.drives(self.db)
        self.assertEqual(self.names("final master", drive=one), [])
        self.assertEqual(self.names("final master", drive=two), ["Final Master.mov"])
        self.assertEqual(self.names("new thing"), ["new thing.mov"])
        self.check_index()
        catalog.forget(self.db, two["id"])
        self.assertEqual(self.names("final master"), [])
        self.assertEqual(len(catalog.drives(self.db)), 1)
        self.check_index()

    def test_interrupted_scan_keeps_old_index(self):
        self.scan()
        with self.assertRaises(catalog.ScanCancelled):
            self.scan(cancelled=lambda: True)
        with self.assertRaises(catalog.DriveLost):
            self.scan(still_there=lambda: False)
        self.assertEqual(self.names("final master"), ["Final Master.mov"])
        self.check_index()

    def test_unreadable_folder_is_logged(self):
        real = catalog._list_dir

        def flaky(path):
            if path.endswith("Masters"):
                raise OSError(23, "Data error (cyclic redundancy check)")
            return real(path)
        catalog._list_dir = flaky
        self.addCleanup(setattr, catalog, "_list_dir", real)
        self.assertEqual(self.scan(), 1)
        self.assertEqual(catalog.drives(self.db)[0]["errors"], 1)
        self.assertEqual(self.names("bjorn"), ["Björn intervju.wav"])

    def test_empty_folder_reported_as_not_found(self):
        real = catalog._list_dir

        def hfs_driver(path):
            if path.endswith("Masters"):
                raise FileNotFoundError(2, "The system cannot find the file specified", path, 2)
            return real(path)
        catalog._list_dir = hfs_driver
        self.addCleanup(setattr, catalog, "_list_dir", real)
        self.assertEqual(self.scan(), 0)
        self.assertEqual(self.names("masters"), ["Masters"])

    def other(self):
        db = catalog.connect(os.path.join(self.tmp.name, "other.db"))
        self.addCleanup(db.close)
        return db

    def test_export_import(self):
        self.scan()
        self.scan(self.volume("ARC-002", "two"))
        self.db.execute("INSERT INTO scan_errors VALUES (2, 'x', 'bad')")
        file = os.path.join(self.tmp.name, "my 100% #1 å.driveindex")
        self.assertEqual(catalog.export_catalog(self.db, file), 2)
        self.assertEqual(catalog.export_catalog(self.db, file), 2)  # replaces
        self.assertFalse(os.path.exists(file + ".part"))

        main, self.db = self.db, self.other()
        self.put("only here.mov")
        self.scan(self.volume("ARC-003", "three"))  # shifts ids, must survive
        self.assertEqual(catalog.import_catalog(self.db, file), (["ARC-001", "ARC-002"], [], []))
        self.assertEqual([d["label"] for d in catalog.drives(self.db)],
                         ["ARC-001", "ARC-002", "ARC-003"])
        self.assertEqual([d["errors"] for d in catalog.drives(self.db)], [0, 1, 0])
        self.assertEqual(self.names("only here"), ["only here.mov"])
        two = catalog.drives(self.db)[1]
        hit = catalog.search(self.db, "final master", drive=two)[0]
        self.assertEqual([n for _, n in catalog.ancestry(self.db, hit[0])],
                         ["ARC-002", "ClientX", "Masters", "Final Master.mov"])
        self.check_index()
        # Same file again: nothing newer, nothing changes.
        self.assertEqual(catalog.import_catalog(self.db, file), ([], [], ["ARC-001", "ARC-002"]))
        # A newer version of one drive replaces the old one.
        mine, self.db = self.db, main
        self.scan()
        catalog.export_catalog(self.db, file)
        self.db = mine
        self.assertEqual(catalog.import_catalog(self.db, file), ([], ["ARC-001"], ["ARC-002"]))
        self.assertEqual(len(self.names("only here")), 2)
        self.check_index()

    def test_bad_import_changes_nothing(self):
        self.scan()
        bad = os.path.join(self.tmp.name, "bad.driveindex")
        for content in (b"hello" * 1000, b""):
            with open(bad, "wb") as f:
                f.write(content)
            with self.assertRaises(catalog.NotACatalog):
                catalog.import_catalog(self.db, bad)
        live = os.path.join(self.tmp.name, "catalog.db")
        for action in (catalog.import_catalog, catalog.export_catalog):
            with self.assertRaises(catalog.NotACatalog):
                action(self.db, live)
        catalog.export_catalog(self.db, bad)
        import sqlite3
        raw = sqlite3.connect(bad)
        raw.execute("DELETE FROM entries WHERE name='Masters'")
        raw.commit()
        raw.close()
        self.db = self.other()
        with self.assertRaises(catalog.NotACatalog):
            catalog.import_catalog(self.db, bad)
        self.assertEqual(catalog.drives(self.db), [])
        self.check_index()

    def test_newer_format_is_refused(self):
        self.scan()
        file = os.path.join(self.tmp.name, "new.driveindex")
        catalog.export_catalog(self.db, file)
        import sqlite3
        raw = sqlite3.connect(file)
        self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], catalog.FORMAT)
        raw.execute("PRAGMA user_version=99")
        raw.close()
        with self.assertRaisesRegex(catalog.NotACatalog, "newer version"):
            catalog.import_catalog(self.db, file)
        with self.assertRaisesRegex(catalog.NotACatalog, "newer version"):
            catalog.connect(file)

    def test_cancelled_export_keeps_existing_file(self):
        self.scan()
        file = os.path.join(self.tmp.name, "keep.driveindex")
        with open(file, "w") as f:
            f.write("old")
        with self.assertRaises(catalog.ScanCancelled):
            catalog.export_catalog(self.db, file, cancelled=lambda: True)
        with open(file) as f:
            self.assertEqual(f.read(), "old")
        self.assertFalse(os.path.exists(file + ".part"))


if __name__ == "__main__":
    unittest.main()
