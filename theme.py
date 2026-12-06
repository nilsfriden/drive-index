"""Nils-Player dark style, matching RIFE Gapfill (Tools/Rife/gapfill_gui.py)."""
import ctypes
import tkinter as tk
from tkinter import ttk

BG = "#161616"       # bars / window
PANEL = "#101010"    # fields, lists
SEP = "#2C2C2C"      # borders
BTN = "#222222"
HOVER = "#303030"
TRACK = "#3A3A3A"
TEXT = "#E6E6E6"
DIM = "#8A8A8A"
DIMMER = "#5A5A5A"
ACCENT = "#FF9B2E"
ACCENT_HI = "#FFB25C"
ON_ACCENT = "#111111"
SELECTED = "#3A2A18"
FOLDER = "#C98A45"
FRAMES = "#4FB3FF"   # blue, as for repeated frames in Gapfill
# Three sizes: 13 title and search, 10 content, 9 headings and status.
FONT = ("Consolas", 10)
FONT_B = ("Consolas", 10, "bold")
FONT_SMALL = ("Consolas", 9)
FONT_TITLE = ("Consolas", 13, "bold")
FONT_SEARCH = ("Consolas", 13)

# Icons as (colour, x0, y0, x1, y1) rectangles on a 20 x 16 grid.
ICONS = {
    "drive": [(DIM, 1, 4, 15, 12), (PANEL, 2, 5, 14, 11), (DIM, 10, 8, 13, 10)],
    "folder": [(FOLDER, 1, 3, 7, 5), (FOLDER, 1, 5, 15, 13)],
    "file": [(DIMMER, 3, 2, 13, 14), (PANEL, 4, 3, 12, 13), (DIMMER, 6, 6, 10, 7),
             (DIMMER, 6, 9, 10, 10)],
    "frames": [(FRAMES, 1, 3, 11, 10), (PANEL, 2, 4, 10, 9), (FRAMES, 5, 6, 15, 13),
               (PANEL, 6, 7, 14, 12)],
}


def icons(root, px):
    made = {}
    for name, shapes in ICONS.items():
        image = made[name] = tk.PhotoImage(master=root, width=px(20), height=px(16))
        for colour, x0, y0, x1, y1 in shapes:
            image.put(colour, to=(px(x0), px(y0), px(x1), px(y1)))
    return made


def dark_titlebar(window):
    window.update_idletasks()
    hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
    on = ctypes.c_int(1)
    for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE, new and old builds
        if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(on), ctypes.sizeof(on)) == 0:
            break


def apply(root, px):
    """px scales a 96-dpi pixel count to the current display."""
    root.configure(bg=BG)
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=BG, foreground=TEXT, fieldbackground=PANEL, bordercolor=SEP,
                 lightcolor=BG, darkcolor=BG, troughcolor=TRACK, focuscolor=BG,
                 selectbackground=ACCENT, selectforeground=ON_ACCENT, insertcolor=TEXT,
                 font=FONT, relief="flat")
    st.configure("Title.TLabel", foreground=ACCENT, font=FONT_TITLE)
    st.configure("Status.TLabel", foreground=DIM, font=FONT_SMALL)
    st.configure("Version.TLabel", foreground=DIMMER, font=FONT_SMALL)
    st.configure("Hint.TLabel", background=PANEL, foreground=DIM)

    st.configure("TButton", background=BTN, bordercolor=SEP, lightcolor=BTN, darkcolor=BTN,
                 padding=(px(12), px(5)))
    st.map("TButton",
           background=[("disabled", BG), ("pressed", TRACK), ("active", HOVER)],
           foreground=[("disabled", DIMMER)],
           bordercolor=[("disabled", SEP), ("active", ACCENT), ("focus", DIM)],
           lightcolor=[("disabled", BG), ("active", HOVER)],
           darkcolor=[("disabled", BG), ("active", HOVER)])
    st.configure("Accent.TButton", background=ACCENT, foreground=ON_ACCENT, bordercolor=ACCENT,
                 lightcolor=ACCENT, darkcolor=ACCENT, font=FONT_B)
    st.map("Accent.TButton",
           background=[("disabled", BTN), ("pressed", "#E0841F"), ("active", ACCENT_HI)],
           foreground=[("disabled", DIMMER)],
           bordercolor=[("disabled", SEP), ("active", ACCENT_HI), ("focus", TEXT)],
           lightcolor=[("disabled", BTN), ("active", ACCENT_HI)],
           darkcolor=[("disabled", BTN), ("active", ACCENT_HI)])

    st.configure("TEntry", lightcolor=PANEL, darkcolor=PANEL, padding=(px(8), px(5)),
                 placeholderforeground=DIM)
    st.map("TEntry", bordercolor=[("focus", ACCENT), ("hover", TRACK)],
           lightcolor=[("focus", PANEL)])
    st.configure("TCombobox", background=BTN, arrowcolor=TEXT, lightcolor=PANEL,
                 darkcolor=PANEL, padding=(px(8), px(7)), arrowsize=px(12))
    st.map("TCombobox",
           fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)],
           selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", TEXT)],
           background=[("active", HOVER), ("pressed", TRACK)],
           lightcolor=[("focus", PANEL)],
           bordercolor=[("focus", ACCENT), ("hover", TRACK)], arrowcolor=[("active", ACCENT)])
    for option, value in (("background", PANEL), ("foreground", TEXT),
                          ("selectBackground", ACCENT), ("selectForeground", ON_ACCENT),
                          ("font", FONT), ("borderWidth", 0)):
        root.option_add(f"*TCombobox*Listbox.{option}", value)
    for option, value in (("background", BTN), ("foreground", TEXT),
                          ("activeBackground", ACCENT), ("activeForeground", ON_ACCENT),
                          ("disabledForeground", DIMMER), ("font", FONT), ("borderWidth", 0),
                          ("activeBorderWidth", 0), ("relief", "flat")):
        root.option_add(f"*Menu.{option}", value)

    st.configure("TCheckbutton", indicatorbackground=PANEL, indicatorforeground=ACCENT,
                 upperbordercolor=TRACK, lowerbordercolor=TRACK,
                 indicatorsize=px(11), indicatormargin=(0, 0, px(6), 0))
    st.map("TCheckbutton", background=[("active", BG)],
           foreground=[("active", ACCENT_HI), ("focus", ACCENT_HI)],
           indicatorbackground=[("pressed", HOVER), ("selected", PANEL), ("active", HOVER)],
           indicatorforeground=[("selected", ACCENT)],
           upperbordercolor=[("active", ACCENT)], lowerbordercolor=[("active", ACCENT)])

    st.configure("Vertical.TScrollbar", background=BTN, troughcolor=PANEL, bordercolor=PANEL,
                 lightcolor=BTN, darkcolor=BTN, arrowcolor=DIM, gripsize=0, arrowsize=px(11))
    st.map("Vertical.TScrollbar", background=[("disabled", PANEL), ("active", HOVER)],
           lightcolor=[("disabled", PANEL)], darkcolor=[("disabled", PANEL)],
           arrowcolor=[("disabled", TRACK), ("active", ACCENT)])
    st.configure("Sash", background=BG, bordercolor=BG, lightcolor=BG, gripsize=0,
                 sashthickness=px(10))

    st.configure("Treeview", background=PANEL, lightcolor=PANEL, darkcolor=PANEL,
                 rowheight=px(26), indicatorsize=px(9))
    # Flat lists have nothing to expand, so drop the space for the arrow.
    st.layout("Flat.Treeview.Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
        ("Treeitem.image", {"side": "left", "sticky": ""}),
        ("Treeitem.text", {"sticky": "nswe"})]})])
    st.configure("Flat.Treeview.Item", padding=(px(3), 0, 0, 0))
    st.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", TEXT)],
           bordercolor=[("focus", TRACK)])
    st.configure("Treeview.Heading", foreground=DIM, font=FONT_SMALL, bordercolor=BG,
                 padding=(px(3), px(5)))
    st.map("Treeview.Heading", background=[("active", HOVER)], foreground=[("active", TEXT)])


def dialog(root, px, title, text, buttons=("OK",), details=""):
    """Modal message in the app's style. Returns the clicked button's text.

    The first button is the default (Enter). Escape or closing returns None.
    """
    answer = []
    window = tk.Toplevel(root, bg=BG)
    window.withdraw()
    window.title(title)
    window.transient(root)
    window.resizable(False, False)
    body = ttk.Frame(window, padding=px(18))
    body.pack(fill="both", expand=True)
    ttk.Label(body, text=text, wraplength=px(560), justify="left").pack(anchor="w")

    if details:
        box = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground=SEP)
        box.pack(fill="both", pady=(px(12), 0))
        lines = details.count("\n") + 1
        listing = tk.Text(box, width=84, height=min(max(lines * 2, 3), 14), wrap="char",
                          bg=PANEL, fg=DIM, font=FONT_SMALL, relief="flat", borderwidth=0,
                          highlightthickness=0, padx=px(10), pady=px(8), spacing3=px(4),
                          selectbackground=ACCENT, selectforeground=ON_ACCENT)
        bar = ttk.Scrollbar(box, command=listing.yview)
        listing.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        listing.pack(side="left", fill="both", expand=True)
        listing.insert("1.0", details)
        listing.configure(state="disabled")

    def choose(name):
        answer.append(name)
        window.destroy()

    row = ttk.Frame(body)
    row.pack(fill="x", pady=(px(18), 0))
    made = [ttk.Button(row, text=name, command=lambda n=name: choose(n),
                       style="TButton" if i else "Accent.TButton")
            for i, name in enumerate(buttons)]
    for button in reversed(made):
        button.pack(side="right", padx=(px(8), 0))
        button.bind("<Return>", lambda e: e.widget.invoke())
    window.bind("<Escape>", lambda e: window.destroy())

    window.update_idletasks()
    x = root.winfo_rootx() + (root.winfo_width() - window.winfo_reqwidth()) // 2
    y = root.winfo_rooty() + (root.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    dark_titlebar(window)
    window.deiconify()
    window.wait_visibility()
    window.grab_set()
    made[0].focus_set()
    root.wait_window(window)
    return answer[0] if answer else None
