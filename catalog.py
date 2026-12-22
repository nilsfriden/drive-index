"""Drive catalog: volume detection, read-only scanning, and name search.

Nothing in this module writes to a scanned drive. Only names, sizes and dates
are read, via directory listings; file contents are never opened.
"""
import ctypes
import os
import re
import sqlite3
import string
import time
import unicodedata
import urllib.parse
from dataclasses import dataclass

# Raise this when the tables change, and upgrade older files in connect().
FORMAT = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS drives (
    id INTEGER PRIMARY KEY,
    ident TEXT UNIQUE NOT NULL,
    label TEXT NOT NULL,
    fs TEXT, size INTEGER, free INTEGER,
    scanned_at REAL,
    files INTEGER, folders INTEGER,
    first_id INTEGER, last_id INTEGER
);
-- All entries of one drive occupy the id range first_id..last_id.
-- frames > 0 marks a collapsed image sequence.
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    parent_id INTEGER,
    name TEXT NOT NULL,
    is_dir INTEGER NOT NULL,
    size INTEGER, mtime INTEGER, frames INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS entries_parent ON entries(parent_id);
CREATE TABLE IF NOT EXISTS scan_errors (drive_id INTEGER, path TEXT, message TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS fts_dirs USING fts5(
    name, content='entries', content_rowid='id',
    tokenize='trigram remove_diacritics 1');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_files USING fts5(
    name, content='entries', content_rowid='id',
    tokenize='trigram remove_diacritics 1');
"""


class NotACatalog(Exception):
    pass


def _check_format(db, schema):
    found = db.execute(f"PRAGMA {schema}.user_version").fetchone()[0]
    if found > FORMAT:
        raise NotACatalog("This catalog was made by a newer version of Drive Index. "
                          "Use the newest version to open it.")
    return found


def fold(text):
    """Case- and accent-insensitive form, so 'bjorn' finds 'Björn'."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _uri(path, options=""):
    path = os.path.abspath(path).replace("\\", "/")
    return "file://" + ("" if path.startswith("/") else "/") + urllib.parse.quote(path) + options


def connect(path):
    db = sqlite3.connect(_uri(path), timeout=30, isolation_level=None, check_same_thread=False,
                         uri=True)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA cache_size=-100000")
    db.create_function("has", 2, lambda name, part: part in fold(name), deterministic=True)
    try:
        if _check_format(db, "main") < FORMAT:
            db.executescript(SCHEMA)
            db.execute(f"PRAGMA user_version={FORMAT}")
    except BaseException:
        db.close()
        raise
    return db


# ---------------------------------------------------------------- volumes

@dataclass
class Volume:
    root: str       # "E:\\"
    label: str
    ident: str
    fs: str
    size: int
    free: int


def drive_mask():
    """Bitmask of mounted letters. Cheap, and does not wake sleeping drives."""
    return ctypes.windll.kernel32.GetLogicalDrives()


def read_volume(root):
    k32 = ctypes.windll.kernel32
    label = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    serial = ctypes.c_uint32()
    if not k32.GetVolumeInformationW(ctypes.c_wchar_p(root), label, 261,
                                     ctypes.byref(serial), None, None, fs, 261):
        return None
    free, total = ctypes.c_uint64(), ctypes.c_uint64()
    k32.GetDiskFreeSpaceExW(ctypes.c_wchar_p(root), None, ctypes.byref(total), ctypes.byref(free))
    name = unicodedata.normalize("NFC", label.value)
    # Some third-party file system drivers report no serial number.
    ident = f"{serial.value:08X}-{total.value}" if serial.value else f"{name}-{total.value}"
    return Volume(root, name or f"Unnamed {serial.value:08X}", ident, fs.value,
                  total.value, free.value)


def drive_roots():
    """[(root, removable)] for every fixed or removable letter, readable or not."""
    k32 = ctypes.windll.kernel32
    k32.SetErrorMode(1)  # no "please insert a disk" pop-ups
    mask, found = drive_mask(), []
    for i, letter in enumerate(string.ascii_uppercase):
        if mask >> i & 1:
            root = f"{letter}:\\"
            kind = k32.GetDriveTypeW(ctypes.c_wchar_p(root))
            if kind in (2, 3):
                found.append((root, kind == 2))
    return found


def list_volumes():
    volumes = (read_volume(root) for root, _ in drive_roots())
    return [volume for volume in volumes if volume]


def ident_at(root):
    volume = read_volume(root)
    return volume.ident if volume else None


# ---------------------------------------------------------------- sequences

# Formats that are practically always film frames.
FRAME_EXT = {"dpx", "exr", "cin", "ari", "arx", "tga", "sgi"}
# Formats that may equally be photos, which must stay individually searchable.
IMAGE_EXT = {"png", "tif", "tiff", "jpg", "jpeg", "dng", "bmp", "jp2", "j2k"}
CAMERA_PREFIX = re.compile(
    r"(_?img_?|_?dsc_?|dscf|dscn|_?mg_?|dji_?|gopr|g\d*|p\d*|pxl_?|_?[a-z0-9]{3}_?|\d*)", re.I)
NUMBERED = re.compile(r"(.*?)(\d{3,})\.([A-Za-z0-9]+)", re.S)


def collapse_sequences(files):
    """files: [(name, size, mtime)] -> [(name, size, mtime, frames)]"""
    groups, result = {}, []
    for item in files:
        match = NUMBERED.fullmatch(item[0])
        ext = match[3].lower() if match else None
        if ext in FRAME_EXT or ext in IMAGE_EXT:
            key = (match[1], len(match[2]), match[3])
            groups.setdefault(key, []).append((int(match[2]), item))
        else:
            result.append((*item, 0))
    for (prefix, digits, ext), members in groups.items():
        numbers = [n for n, _ in members]
        low, high = min(numbers), max(numbers)
        if ext.lower() in FRAME_EXT:
            is_sequence = len(members) >= 10
        else:
            is_sequence = (len(members) >= 100 and high - low + 1 == len(members)
                           and not CAMERA_PREFIX.fullmatch(prefix))
        if is_sequence:
            result.append((f"{prefix}[{low:0{digits}d}-{high:0{digits}d}].{ext}",
                           sum(i[1] for _, i in members),
                           max(i[2] for _, i in members), len(members)))
        else:
            result.extend((*item, 0) for _, item in members)
    return result


# ---------------------------------------------------------------- scanning

class ScanCancelled(Exception):
    pass


class DriveLost(Exception):
    pass


SKIP_DIRS = {"$recycle.bin", "system volume information", ".spotlight-v100", ".trashes",
             ".fseventsd", ".documentrevisions-v100", ".temporaryitems",
             ".hfs+ private directory data\r"}


def _list_dir(path):
    dirs, files = [], []
    with os.scandir(path) as entries:
        for entry in entries:
            name = unicodedata.normalize("NFC", entry.name)
            # Lone surrogates are legal in Windows names but not in SQLite text.
            name = name.encode("utf-8", "replace").decode("utf-8")
            try:
                info = entry.stat(follow_symlinks=False)
                size, mtime = info.st_size, int(info.st_mtime)
            except OSError:
                size = mtime = 0
            if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                if name.lower() not in SKIP_DIRS:
                    dirs.append((name, entry.path, mtime))
            elif not name.startswith("._") and name != ".DS_Store":
                files.append((name, size, mtime))
    return dirs, files


def _delete_entries(db, first, last):
    for table, is_dir in (("fts_dirs", 1), ("fts_files", 0)):
        db.execute(f"INSERT INTO {table}({table}, rowid, name) SELECT 'delete', id, name "
                   "FROM entries WHERE id BETWEEN ? AND ? AND is_dir=?", (first, last, is_dir))
    db.execute("DELETE FROM entries WHERE id BETWEEN ? AND ?", (first, last))


def _index_names(db, first):
    """Make all entries from this id onwards searchable."""
    for table, is_dir in (("fts_dirs", 1), ("fts_files", 0)):
        db.execute(f"INSERT INTO {table}(rowid, name) SELECT id, name FROM entries "
                   "WHERE id >= ? AND is_dir=?", (first, is_dir))


def scan(db, volume, progress=lambda files, folders, path: None,
         cancelled=lambda: False, still_there=None):
    """Index a volume. All or nothing: on failure the previous index is kept.

    Returns the number of folders that could not be read.
    """
    if still_there is None:
        def still_there():
            now = read_volume(volume.root)
            return now is not None and now.ident == volume.ident

    db.execute("BEGIN IMMEDIATE")
    try:
        first_id = db.execute("SELECT coalesce(max(id), 0) + 1 FROM entries").fetchone()[0]
        next_id = first_id + 1
        root_path = os.path.abspath(volume.root)
        # folders[i] = [id, parent_id, name, mtime, total size]; parents precede children.
        folders = [[first_id, None, volume.label, 0, 0]]
        position = {first_id: 0}
        stack = [(first_id, "\\\\?\\" + root_path)]
        rows, errors, file_count, last_report = [], [], 0, 0.0

        def flush():
            db.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?,?)", rows)
            rows.clear()

        while stack:
            if cancelled():
                raise ScanCancelled
            folder_id, path = stack.pop()
            try:
                dirs, files = _list_dir(path)
            except OSError as error:
                # Some drivers (seen on HFS+) answer "file not found" for an empty folder.
                if getattr(error, "winerror", None) == 2 and os.path.isdir(path):
                    continue
                if not still_there():
                    raise DriveLost(f"{volume.label} stopped responding") from error
                if folder_id == first_id:
                    raise
                errors.append((path[4:].encode("utf-8", "replace").decode(),
                               error.strerror or str(error)))
                continue
            for name, size, mtime, frames in collapse_sequences(files):
                rows.append((next_id, folder_id, name, 0, size, mtime, frames))
                next_id += 1
                file_count += frames or 1
                folders[position[folder_id]][4] += size
            for name, dir_path, mtime in dirs:
                position[next_id] = len(folders)
                folders.append([next_id, folder_id, name, mtime, 0])
                stack.append((next_id, dir_path))
                next_id += 1
            if len(rows) > 20000:
                flush()
            if time.monotonic() - last_report > 0.2:
                last_report = time.monotonic()
                progress(file_count, len(folders) - 1, path[4:])

        if not still_there():
            raise DriveLost(f"{volume.label} was disconnected")
        progress(file_count, len(folders) - 1, "Saving to catalog…")
        for folder in reversed(folders[1:]):
            folders[position[folder[1]]][4] += folder[4]
        rows.extend((i, parent, name, 1, size, mtime, 0)
                    for i, parent, name, mtime, size in folders)
        flush()
        _index_names(db, first_id)

        old = db.execute("SELECT id, first_id, last_id FROM drives WHERE ident=?",
                         (volume.ident,)).fetchone()
        if old:
            _delete_entries(db, old[1], old[2])
            db.execute("DELETE FROM scan_errors WHERE drive_id=?", (old[0],))
        drive_id = db.execute(
            "INSERT OR REPLACE INTO drives VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (old[0] if old else None, volume.ident, volume.label, volume.fs, volume.size,
             volume.free, time.time(), file_count, len(folders) - 1, first_id,
             next_id - 1)).lastrowid
        db.executemany("INSERT INTO scan_errors VALUES (?,?,?)",
                       [(drive_id, *error) for error in errors])
        if cancelled():
            raise ScanCancelled
        db.execute("COMMIT")
        return len(errors)
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def forget(db, drive_id):
    """Remove a drive from the catalog (the drive itself is not touched)."""
    db.execute("BEGIN IMMEDIATE")
    try:
        first, last = db.execute("SELECT first_id, last_id FROM drives WHERE id=?",
                                 (drive_id,)).fetchone()
        _delete_entries(db, first, last)
        db.execute("DELETE FROM scan_errors WHERE drive_id=?", (drive_id,))
        db.execute("DELETE FROM drives WHERE id=?", (drive_id,))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


# ---------------------------------------------------------------- export and import

DRIVE_COLUMNS = "ident, label, fs, size, free, scanned_at, files, folders"
ENTRY_COLUMNS = "name, is_dir, size, mtime, frames"


def _is_live_catalog(db, path):
    live = db.execute("SELECT file FROM pragma_database_list WHERE name='main'").fetchone()[0]
    return os.path.exists(path) and os.path.samefile(live, path)


def export_catalog(db, path, progress=lambda label: None, cancelled=lambda: False):
    """Write every drive to one file. The search index is left out; import rebuilds it.

    An existing file is replaced only once the new one is complete.
    """
    if _is_live_catalog(db, path):
        raise NotACatalog("That is the catalog in use. Choose another file name.")
    part = path + ".part"
    if os.path.exists(part):
        os.remove(part)
    try:
        db.execute("ATTACH ? AS out", (_uri(part),))
        try:
            db.execute("PRAGMA out.journal_mode=OFF")
            db.execute(f"PRAGMA out.user_version={FORMAT}")
            db.execute("BEGIN")
            for table in ("drives", "entries", "scan_errors"):
                sql = db.execute("SELECT sql FROM main.sqlite_master WHERE name=?",
                                 (table,)).fetchone()[0]
                db.execute(sql.replace("CREATE TABLE ", "CREATE TABLE out.", 1))
                if table != "entries":
                    db.execute(f"INSERT INTO out.{table} SELECT * FROM main.{table}")
            saved = drives(db)
            for drive in saved:
                if cancelled():
                    raise ScanCancelled
                progress(drive["label"])
                db.execute("INSERT INTO out.entries SELECT * FROM main.entries "
                           "WHERE id BETWEEN ? AND ?", (drive["first_id"], drive["last_id"]))
            db.execute("COMMIT")
        finally:
            if db.in_transaction:
                db.execute("ROLLBACK")
            db.execute("DETACH out")
        os.replace(part, path)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise
    return len(saved)


def import_catalog(db, path, progress=lambda label: None, cancelled=lambda: False):
    """Merge an exported file (or a copy of catalog.db) into this catalog.

    A drive present in both keeps whichever version was indexed last. All or
    nothing. Returns the labels of (added, updated, skipped) drives.
    """
    if _is_live_catalog(db, path):
        raise NotACatalog("That is the catalog in use already.")
    added, updated, skipped = [], [], []
    try:
        db.execute("ATTACH ? AS src", (_uri(path, "?immutable=1"),))
    except sqlite3.DatabaseError as error:
        raise NotACatalog("This file is not a Drive Index catalog.") from error
    try:
        try:
            _check_format(db, "src")
            rows = db.execute(f"SELECT id, first_id, last_id, {DRIVE_COLUMNS} FROM src.drives "
                              "ORDER BY label").fetchall()
            db.execute(f"SELECT id, parent_id, {ENTRY_COLUMNS} FROM src.entries LIMIT 1")
            db.execute("SELECT drive_id, path, message FROM src.scan_errors LIMIT 1")
        except sqlite3.DatabaseError as error:
            raise NotACatalog("This file is not a Drive Index catalog, or it is damaged."
                              ) from error
        db.execute("BEGIN IMMEDIATE")
        for source_id, source_first, source_last, *info in rows:
            if cancelled():
                raise ScanCancelled
            ident, label, scanned_at = info[0], info[1], info[5]
            old = db.execute("SELECT id, first_id, last_id, scanned_at FROM main.drives "
                             "WHERE ident=?", (ident,)).fetchone()
            if old and old[3] >= scanned_at:
                skipped.append(label)
                continue
            progress(label)
            first = db.execute("SELECT coalesce(max(id), 0) + 1 FROM main.entries").fetchone()[0]
            shift = first - source_first
            copied = db.execute(
                f"INSERT INTO main.entries (id, parent_id, {ENTRY_COLUMNS}) "
                f"SELECT id + ?, parent_id + ?, {ENTRY_COLUMNS} FROM src.entries "
                "WHERE id BETWEEN ? AND ? ORDER BY id",
                (shift, shift, source_first, source_last)).rowcount
            if copied != source_last - source_first + 1:
                raise NotACatalog(f"The file is incomplete: entries are missing for {label}.")
            _index_names(db, first)
            if old:
                _delete_entries(db, old[1], old[2])
                db.execute("DELETE FROM main.scan_errors WHERE drive_id=?", (old[0],))
            drive_id = db.execute(
                f"INSERT OR REPLACE INTO main.drives (id, first_id, last_id, {DRIVE_COLUMNS}) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (old[0] if old else None, first, source_last + shift, *info)).lastrowid
            db.execute("INSERT INTO main.scan_errors SELECT ?, path, message "
                       "FROM src.scan_errors WHERE drive_id=?", (drive_id, source_id))
            (updated if old else added).append(label)
        db.execute("COMMIT")
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")
        db.execute("DETACH src")
    return added, updated, skipped


# ---------------------------------------------------------------- reading

COLUMNS = "e.id, e.name, e.is_dir, e.size, e.mtime, e.frames"


def drives(db):
    cursor = db.execute("SELECT d.*, (SELECT count(*) FROM scan_errors WHERE drive_id=d.id) "
                        "AS errors FROM drives d ORDER BY label COLLATE NOCASE")
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def children(db, parent_id, limit=5000):
    return db.execute(f"SELECT {COLUMNS} FROM entries e WHERE parent_id=? "
                      "ORDER BY is_dir DESC, name COLLATE NOCASE LIMIT ?",
                      (parent_id, limit)).fetchall()


def ancestry(db, entry_id):
    """[(id, name)] from the drive's root down to the entry itself."""
    chain = []
    while entry_id is not None:
        row = db.execute("SELECT parent_id, name FROM entries WHERE id=?", (entry_id,)).fetchone()
        if row is None:
            return []
        chain.append((entry_id, row[1]))
        entry_id = row[0]
    return chain[::-1]


def search(db, text, kind="all", drive=None, limit=1000):
    """Entries whose name contains every word. Folders come first.

    kind: all | dirs | files. drive: a dict from drives(), or None for all.
    Returns None if no word has the three characters the index needs.
    """
    words = [w for w in fold(text).split() if w]
    long_words = [w for w in words if len(w) >= 3]
    if not long_words:
        return None
    match = " ".join('"' + w.replace('"', '""') + '"' for w in long_words)
    results = []
    for table, wanted in (("fts_dirs", "dirs"), ("fts_files", "files")):
        if kind not in ("all", wanted):
            continue
        sql = (f"SELECT {COLUMNS} FROM {table} f CROSS JOIN entries e ON e.id = f.rowid "
               f"WHERE {table} MATCH ?")
        args = [match]
        if drive:
            sql += " AND f.rowid BETWEEN ? AND ?"
            args += [drive["first_id"], drive["last_id"]]
        for word in words:
            if len(word) < 3:
                sql += " AND has(e.name, ?)"
                args.append(word)
        results += db.execute(sql + " LIMIT ?", (*args, limit)).fetchall()
    return results
