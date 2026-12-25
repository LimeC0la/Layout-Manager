# ── Windows DPI awareness ───────────────────────────────────────────────────
# Must be set before importing/using tkinter, pygetwindow, or pyautogui.
# This keeps saved/restored coordinates in real screen pixels on scaled displays.
import ctypes
try:
    # Per-monitor DPI aware v2 where available.
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    try:
        # Fallback for older Windows versions.
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

import tkinter as tk
from tkinter import messagebox, ttk
import pygetwindow as gw
import pyautogui
import json
import os
import time
from collections import defaultdict

# ── Paths ────────────────────────────────────────────────────────────────────
BASE_DIR     = os.path.dirname(os.path.abspath(__file__))
USERS_FILE   = os.path.join(BASE_DIR, "users.json")
WINDOWS_FILE = os.path.join(BASE_DIR, "windows.json")   # fallback/default
WINDOWS_FILES_BY_SCALE = {
    100: os.path.join(BASE_DIR, "windows_100.json"),
    125: os.path.join(BASE_DIR, "windows_125.json"),
}
PROFILES_DIR = os.path.join(BASE_DIR, "profiles")
STATE_FILE   = os.path.join(BASE_DIR, "state.json")

VERSION = "4.4"

# Tab layout: each tab shows two crews side by side
TAB_CREWS = [
    ("Crews A & B", ["A", "B"]),
    ("Crews C & D", ["C", "D"]),
]

# ── Colours ──────────────────────────────────────────────────────────────────
CLR_BG                 = "#F8F7F4"
CLR_SURFACE            = "#FFFFFF"
CLR_BORDER             = "#D3D1C7"
CLR_TEXT               = "#2C2C2A"
CLR_TEXT_MUTED         = "#5F5E5A"
CLR_ACCENT             = "#534AB7"   # purple - selected name
CLR_BTN_RESTORE        = "#E1F5EE"   # teal tint
CLR_BTN_RESTORE_ACTIVE = "#9FE1CB"
CLR_BTN_SAVE           = "#FAEEDA"   # amber tint
CLR_BTN_SAVE_ACTIVE    = "#FAC775"
CLR_STATUS_OK          = "#0F6E56"
CLR_STATUS_WARN        = "#854F0B"
CLR_STATUS_ERR         = "#993C1D"
CLR_CREW_HEADER        = "#EEEDFE"   # light purple - crew column header
CLR_CREW_HEADER_TEXT   = "#3C3489"

RESTORE_DELAY_SECS = 0

# ── Scale/config + click automation settings ─────────────────────────────
SUPPORTED_SCALES = [100, 125]
MENU_CLICK_DELAY_SECS = 0.15
# 0.70 means the Mine Map drag is 30% faster than the original test timing.
MINE_MAP_DRAG_SPEED_FACTOR = 0.6
MODULE_OPEN_TIMEOUT_SECS = 4
WINDOW_MOVE_RETRY_COUNT = 2
WINDOW_MOVE_RETRY_DELAY_SECS = 0.1
MINE_MAP_POST_DRAG_SETTLE_SECS = 0.6
BLANK_MINE_MAP_MIN_WIDTH = 100
BLANK_MINE_MAP_MIN_HEIGHT = 70
EARLY_OPEN_CHECK_TIMEOUT_SECS = 0.2
EARLY_OPEN_CHECK_POLL_SECS = 0.04

# Close loose CMS-owned module windows before restoring a profile.
# Broad rule: close CMS PID top-level windows not protected by the selected layout.
CLOSE_EXTRA_CMS_PID_WINDOWS_BEFORE_RESTORE = True
CLOSE_EXTRA_WINDOW_SETTLE_SECS = 0.1

# Mine Map toolbar stops stretching visually once the window is around this wide.
# Negative X Mine Map clicks should anchor to this width, not the full window width.
MINE_MAP_TOOLBAR_MAX_WIDTH = 1700

# Known blank-title Windows shell/desktop window sizes to exclude from Mine Map detection.
# These are confirmed shell/desktop sizes from diagnostics, not snap helper sizes.
KNOWN_FULLSCREEN_BLANK_SHELL_SIZES = {
    (3840, 1080),
    (5120, 1440),
}

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.1

# Mine Map has a blank/null title, so remember the actual window handle once found/opened.
MINE_MAP_HWND = None
# Keep False for normal operation. True only for troubleshooting a stuck/docked Mine Map.
FORCE_REOPEN_MINE_MAP_ON_RESTORE = False


# ── Config loaders ───────────────────────────────────────────────────────────

def load_users():
    """
    Returns a dict keyed by crew letter, each value a sorted list of names.
    Supports both old format (list of strings) and new format
    (list of {name, crew} objects).
    """
    if not os.path.exists(USERS_FILE):
        return {}
    with open(USERS_FILE, "r") as f:
        data = json.load(f)

    crews = defaultdict(list)

    if not isinstance(data, list) or not data:
        return {}

    # Detect format from first entry
    if isinstance(data[0], str):
        # Legacy plain-string format - put everyone in crew A
        for name in data:
            crews["A"].append(name)
    else:
        # New {name, crew} format
        for entry in data:
            name = entry.get("name", "").strip()
            crew = entry.get("crew", "?").strip().upper()
            if name:
                crews[crew].append(name)

    # Sort names within each crew
    for crew in crews:
        crews[crew].sort(key=lambda s: s.casefold())

    return dict(crews)


def load_users_raw():
    """
    Returns users as a clean list of {name, crew} dictionaries.
    Also converts the old legacy ["Name", ...] format to Crew A records.
    """
    if not os.path.exists(USERS_FILE):
        return []

    try:
        with open(USERS_FILE, "r") as f:
            data = json.load(f)
    except Exception:
        return []

    if not isinstance(data, list):
        return []

    users = []
    for entry in data:
        if isinstance(entry, str):
            name = entry.strip()
            crew = "A"
        elif isinstance(entry, dict):
            name = entry.get("name", "").strip()
            crew = entry.get("crew", "A").strip().upper()
        else:
            continue

        if name:
            users.append({"name": name, "crew": crew})

    users.sort(key=lambda u: (u.get("crew", ""), u.get("name", "").casefold()))
    return users


def save_users_raw(users):
    """Writes the users list back to users.json."""
    cleaned = []
    for user in users:
        name = user.get("name", "").strip()
        crew = user.get("crew", "A").strip().upper()
        if name:
            cleaned.append({"name": name, "crew": crew})

    cleaned.sort(key=lambda u: (u["crew"], u["name"].casefold()))
    with open(USERS_FILE, "w") as f:
        json.dump(cleaned, f, indent=4)


def add_user_record(name, crew):
    """Adds a user to users.json. Returns (ok, message)."""
    name = name.strip()
    crew = crew.strip().upper()

    if not name:
        return False, "Please enter a name."
    if crew not in {"A", "B", "C", "D"}:
        return False, "Please choose Crew A, B, C, or D."

    users = load_users_raw()
    if any(u["name"].casefold() == name.casefold() for u in users):
        return False, f"{name} already exists."

    users.append({"name": name, "crew": crew})
    save_users_raw(users)
    return True, f"Added {name} to Crew {crew}."


def delete_user_record(name):
    """Deletes a user from users.json. Returns (ok, message)."""
    name = name.strip()
    users = load_users_raw()
    kept = [u for u in users if u["name"].casefold() != name.casefold()]

    if len(kept) == len(users):
        return False, f"Could not find {name}."

    save_users_raw(kept)
    return True, f"Deleted {name} from users.json."


def detect_display_scale_percent():
    """Detect current Windows display scale as a percentage, e.g. 100 or 125."""
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
        return int(round((dpi / 96) * 100))
    except Exception:
        try:
            return int(ctypes.windll.shcore.GetScaleFactorForDevice(0))
        except Exception:
            return 125


def active_scale_percent():
    detected = detect_display_scale_percent()
    return min(SUPPORTED_SCALES, key=lambda s: abs(s - detected))


def active_scale_tag():
    return str(active_scale_percent())


def active_windows_file():
    scale_file = WINDOWS_FILES_BY_SCALE.get(active_scale_percent())
    if scale_file and os.path.exists(scale_file):
        return scale_file
    return WINDOWS_FILE


def load_windows_config():
    config_file = active_windows_file()
    if not os.path.exists(config_file):
        return {}
    try:
        with open(config_file, "r") as f:
            data = json.load(f)
    except Exception:
        return {}
    if isinstance(data, list):
        return {"target_windows": data}
    if isinstance(data, dict):
        return data
    return {}


def load_menu_centres():
    config = load_windows_config()
    centres = config.get("menu_centres", {})
    return centres if isinstance(centres, dict) else {}


def load_module_openers():
    config = load_windows_config()
    openers = config.get("module_openers", {})
    return openers if isinstance(openers, dict) else {}


def get_cms_window_title():
    config = load_windows_config()
    return config.get("cms_window_title", "Control for Miners System")


def load_target_windows():
    config = load_windows_config()
    targets = config.get("target_windows", [])
    return targets if isinstance(targets, list) else []


def profile_path(username, scale=None):
    """Path to a user's scale-specific layout profile."""
    os.makedirs(PROFILES_DIR, exist_ok=True)
    scale = scale or active_scale_tag()
    return os.path.join(PROFILES_DIR, f"layout_{username}_{scale}.json")


def profile_exists(username):
    """Return True only if a profile exists for the current display scale."""
    return os.path.exists(profile_path(username))


# ── State persistence ────────────────────────────────────────────────────────

def load_state():
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(data):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(data, f, indent=4)
    except Exception:
        pass


def get_last_user():
    return load_state().get("last_user")


def set_last_user(username):
    state = load_state()
    state["last_user"] = username
    save_state(state)


# ── Window automation helpers ────────────────────────────────────────────────

def get_hwnd(win):
    return getattr(win, "_hWnd", None) or getattr(win, "_hwnd", None)


def get_window_pid(hwnd):
    """Return the Process ID (PID) for a given window handle using ctypes."""
    if hwnd is None:
        return None
    try:
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value
    except Exception:
        return None


def find_window(title_contains):
    """
    Find a window by title.

    Important:
    - CMS is allowed to use a contains match because its title can include a changing suffix.
    - Normal modules use exact matching only. This prevents "Fast Access" from being
      mistaken for "Fast Access(Map Forms)" when the plain Fast Access window is absent.
    """
    wanted = (title_contains or "").strip()
    if not wanted:
        return None

    wins = gw.getAllWindows()
    wanted_cf = wanted.casefold()

    # CMS title can have changing text appended, so use contains matching for CMS only.
    if wanted_cf == "control for miners system":
        for win in wins:
            actual = (win.title or "").strip().casefold()
            if wanted_cf in actual:
                return win
        return None

    # All module windows must be exact matches.
    for win in wins:
        actual = (win.title or "").strip().casefold()
        if actual == wanted_cf:
            return win

    return None


def screen_size():
    try:
        return pyautogui.size()
    except Exception:
        return (0, 0)


def get_virtual_screen_rect():
    """
    Return the full Windows virtual desktop rectangle across all monitors.
    """
    try:
        user32 = ctypes.windll.user32
        x = int(user32.GetSystemMetrics(76))   # SM_XVIRTUALSCREEN
        y = int(user32.GetSystemMetrics(77))   # SM_YVIRTUALSCREEN
        w = int(user32.GetSystemMetrics(78))   # SM_CXVIRTUALSCREEN
        h = int(user32.GetSystemMetrics(79))   # SM_CYVIRTUALSCREEN
        return x, y, w, h
    except Exception:
        sw, sh = screen_size()
        return 0, 0, sw, sh


def is_close(a, b, tolerance=10):
    return abs(int(a) - int(b)) <= tolerance


def is_fullscreen_blank_shell(win):
    """
    Filters out desktop/fullscreen-sized blank shell windows.
    """
    w = max(0, int(win.width))
    h = max(0, int(win.height))

    vx, vy, vw, vh = get_virtual_screen_rect()
    if vw <= 0 or vh <= 0:
        return False

    fills_virtual_desktop = (
        is_close(win.left, vx) and
        is_close(win.top, vy) and
        is_close(w, vw) and
        is_close(h, vh)
    )

    if fills_virtual_desktop:
        return True

    if (w, h) in KNOWN_FULLSCREEN_BLANK_SHELL_SIZES:
        return is_close(win.left, vx) and is_close(win.top, vy)

    return False


# Windows extended style / owner checks used to tell real taskbar windows from shell helpers.
GWL_EXSTYLE = -20
GW_OWNER = 4
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
DWMWA_CLOAKED = 14


def get_window_exstyle(hwnd):
    try:
        get_long_ptr = getattr(ctypes.windll.user32, "GetWindowLongPtrW", None)
        if get_long_ptr:
            return int(get_long_ptr(hwnd, GWL_EXSTYLE))
        return int(ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
    except Exception:
        return 0


def get_owner_hwnd(hwnd):
    try:
        return int(ctypes.windll.user32.GetWindow(hwnd, GW_OWNER))
    except Exception:
        return 0


def is_window_visible_by_hwnd(hwnd):
    try:
        return bool(ctypes.windll.user32.IsWindowVisible(hwnd))
    except Exception:
        return True


def is_window_cloaked(hwnd):
    """Return True for DWM-cloaked windows, which are usually hidden shell/UWP surfaces."""
    try:
        cloaked = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(
            ctypes.c_void_p(hwnd),
            DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked)
        )
        return cloaked.value != 0
    except Exception:
        return False


def is_taskbar_candidate_window(win):
    """
    Return True if the window looks like a real taskbar/Alt-Tab top-level window.
    """
    hwnd = get_hwnd(win)
    if hwnd is None:
        return False

    if not is_window_visible_by_hwnd(hwnd):
        return False

    if is_window_cloaked(hwnd):
        return False

    exstyle = get_window_exstyle(hwnd)

    if exstyle & WS_EX_TOOLWINDOW:
        return False

    if exstyle & WS_EX_APPWINDOW:
        return True

    owner = get_owner_hwnd(hwnd)
    return owner == 0


def is_reasonable_blank_window(win, target_pid=None):
    """
    Mine Map is expected to be a blank/null-title top-level window.
    Includes optional PID filtering to restrict to CMS process.
    """
    title = (win.title or "").strip()
    if title:
        return False

    hwnd = get_hwnd(win)
    if hwnd is None:
        return False

    if target_pid is not None:
        if get_window_pid(hwnd) != target_pid:
            return False

    if win.isMinimized:
        return False

    if win.width <= 0 or win.height <= 0:
        return False

    if is_fullscreen_blank_shell(win):
        return False

    if not is_taskbar_candidate_window(win):
        return False

    return True


def get_window_by_hwnd(hwnd):
    """Return a live pygetwindow window object by handle, or None if it no longer exists."""
    if hwnd is None:
        return None
    for win in gw.getAllWindows():
        if get_hwnd(win) == hwnd:
            return win
    return None


def get_blank_windows(target_pid=None):
    return [w for w in gw.getAllWindows() if is_reasonable_blank_window(w, target_pid)]


def get_blank_window_handles(target_pid=None):
    handles = set()
    for win in get_blank_windows(target_pid):
        hwnd = get_hwnd(win)
        if hwnd is not None:
            handles.add(hwnd)
    return handles


def find_blank_mine_map_window(preferred_coords=None):
    """
    Mine Map detaches as a blank/null-title window.
    """
    global MINE_MAP_HWND

    cms_win = find_window(get_cms_window_title())
    cms_pid = get_window_pid(get_hwnd(cms_win)) if cms_win else None

    remembered = get_window_by_hwnd(MINE_MAP_HWND)
    if remembered and is_reasonable_blank_window(remembered, target_pid=cms_pid):
        return remembered

    MINE_MAP_HWND = None

    blanks = get_blank_windows(target_pid=cms_pid)
    if not blanks:
        return None

    if len(blanks) == 1:
        MINE_MAP_HWND = get_hwnd(blanks[0])
        return blanks[0]

    if isinstance(preferred_coords, dict):
        try:
            target_cx = int(preferred_coords["x"]) + int(preferred_coords["w"]) / 2
            target_cy = int(preferred_coords["y"]) + int(preferred_coords["h"]) / 2
            target_area = max(1, int(preferred_coords["w"]) * int(preferred_coords["h"]))

            def saved_position_score(win):
                win_cx = win.left + win.width / 2
                win_cy = win.top + win.height / 2
                centre_gap = abs(win_cx - target_cx) + abs(win_cy - target_cy)
                area_gap = abs((win.width * win.height) - target_area) / target_area
                return (centre_gap * 0.25) + (area_gap * 300)

            chosen = min(blanks, key=saved_position_score)
            MINE_MAP_HWND = get_hwnd(chosen)
            time.sleep(MINE_MAP_POST_DRAG_SETTLE_SECS)
            return chosen
        except Exception:
            pass

    cms = find_window(get_cms_window_title())
    if cms:
        cms_cx = cms.left + cms.width / 2
        cms_cy = cms.top + cms.height / 2

        def cms_proximity_score(win):
            win_cx = win.left + win.width / 2
            win_cy = win.top + win.height / 2
            return abs(win_cx - cms_cx) + abs(win_cy - cms_cy)

        chosen = min(blanks, key=cms_proximity_score)
        MINE_MAP_HWND = get_hwnd(chosen)
        return chosen

    chosen = max(blanks, key=lambda w: w.width * w.height)
    MINE_MAP_HWND = get_hwnd(chosen)
    return chosen


def close_blank_mine_map_windows():
    """
    Safely close the remembered Mine Map window only.
    """
    global MINE_MAP_HWND

    win = get_window_by_hwnd(MINE_MAP_HWND)
    if not win or not is_reasonable_blank_window(win):
        MINE_MAP_HWND = None
        return []

    hwnd = get_hwnd(win)
    try:
        win.close()
        time.sleep(0.2)
        MINE_MAP_HWND = None
        return [hwnd]
    except Exception:
        return []


def find_module_window(title, preferred_coords=None):
    win = find_window(title)
    if win:
        return win
    if title == "Mine Map":
        return find_blank_mine_map_window(preferred_coords=preferred_coords)
    return None


def wait_for_window(title_contains, timeout=MODULE_OPEN_TIMEOUT_SECS, poll_interval=0.05):
    """Wait for a module window using fast polling instead of fixed sleeps."""
    end_time = time.time() + timeout
    while time.time() < end_time:
        win = find_module_window(title_contains)
        if win:
            return win
        time.sleep(poll_interval)
    return None


def early_find_opened_module_window(module_title):
    """
    Briefly check whether a module has appeared during an opener sequence.
    """
    if module_title == "Fast Access(Map Forms)":
        end_time = time.time() + EARLY_OPEN_CHECK_TIMEOUT_SECS
        while time.time() < end_time:
            win = find_fast_access_map_forms_window()
            if win:
                return win
            time.sleep(EARLY_OPEN_CHECK_POLL_SECS)
        return None

    return wait_for_window(
        module_title,
        timeout=EARLY_OPEN_CHECK_TIMEOUT_SECS,
        poll_interval=EARLY_OPEN_CHECK_POLL_SECS
    )


def activate_window(win):
    try:
        if win.isMinimized:
            win.restore()
        win.activate()
        time.sleep(0.1)
    except Exception:
        pass


def move_window_to_layout(win, coords, timeout=1.6):
    """
    Move/resize a window, then poll until Windows confirms the new position.
    """
    last_error = None
    target_x = int(coords["x"])
    target_y = int(coords["y"])
    target_w = int(coords["w"])
    target_h = int(coords["h"])

    for attempt in range(WINDOW_MOVE_RETRY_COUNT):
        try:
            if win.isMinimized or win.isMaximized:
                win.restore()
                time.sleep(0.15)

            activate_window(win)
            hwnd = get_hwnd(win)

            if hwnd:
                ctypes.windll.user32.SetWindowPos(
                    ctypes.c_void_p(hwnd),
                    None,
                    target_x,
                    target_y,
                    target_w,
                    target_h,
                    0x0040  # SWP_SHOWWINDOW
                )
            else:
                win.moveTo(target_x, target_y)
                win.resizeTo(target_w, target_h)

            end_time = time.time() + timeout
            while time.time() < end_time:
                hwnd = get_hwnd(win)
                refreshed = get_window_by_hwnd(hwnd) if hwnd is not None else win
                if refreshed:
                    dx = abs(refreshed.left - target_x)
                    dy = abs(refreshed.top - target_y)
                    dw = abs(refreshed.width - target_w)
                    dh = abs(refreshed.height - target_h)
                    if dx <= 10 and dy <= 10 and dw <= 14 and dh <= 14:
                        return refreshed
                    win = refreshed
                time.sleep(0.05)

        except Exception as e:
            last_error = e
            time.sleep(0.12)

    if last_error:
        raise last_error
    return win


def resolve_window_relative_point(win, rel_x, rel_y, right_anchor_width=None):
    """
    Convert config coordinates to screen coordinates.
    """
    rel_x = int(rel_x)
    rel_y = int(rel_y)

    effective_width = win.width
    if right_anchor_width is not None:
        effective_width = min(win.width, int(right_anchor_width))

    if rel_x < 0:
        screen_x = win.left + effective_width + rel_x
    else:
        screen_x = win.left + rel_x

    if rel_y < 0:
        screen_y = win.top + abs(rel_y)
    else:
        screen_y = win.top + rel_y

    return screen_x, screen_y


def click_cms_relative(cms_win, label, rel_x, rel_y):
    screen_x, screen_y = resolve_window_relative_point(cms_win, rel_x, rel_y)
    pyautogui.click(screen_x, screen_y)
    time.sleep(MENU_CLICK_DELAY_SECS)


def drag_cms_relative(cms_win, start_coords, end_coords):
    """Drag from one CMS-relative point to another. Used by Mine Map detaching."""
    start_x, start_y = resolve_window_relative_point(cms_win, start_coords[0], start_coords[1])
    end_x, end_y = resolve_window_relative_point(cms_win, end_coords[0], end_coords[1])

    factor = MINE_MAP_DRAG_SPEED_FACTOR
    pyautogui.moveTo(start_x, start_y, duration=0.2 * factor)
    pyautogui.mouseDown(button="left")
    time.sleep(0.2 * factor)
    pyautogui.moveTo(end_x, end_y, duration=0.6 * factor)
    time.sleep(0.2 * factor)
    pyautogui.mouseUp(button="left")
    time.sleep(0.5 * factor)


def drag_new_blank_window(cms_win, start_coords, end_coords, timeout=MODULE_OPEN_TIMEOUT_SECS):
    """Drag-detach Mine Map and capture the new blank CMS-owned window."""
    cms_pid = get_window_pid(get_hwnd(cms_win))
    before_handles = get_blank_window_handles(target_pid=cms_pid)

    drag_cms_relative(cms_win, start_coords, end_coords)

    end_time = time.time() + timeout
    while time.time() < end_time:
        new_blanks = []
        for win in get_blank_windows(target_pid=cms_pid):
            hwnd = get_hwnd(win)
            if hwnd is not None and hwnd not in before_handles:
                new_blanks.append(win)
        if new_blanks:
            chosen = min(new_blanks, key=lambda w: abs(w.left - (cms_win.left + cms_win.width)))
            global MINE_MAP_HWND
            MINE_MAP_HWND = get_hwnd(chosen)
            return chosen
        time.sleep(0.05)
    return find_blank_mine_map_window()


def ensure_mine_map_window():
    """Return the detached blank-title Mine Map window, opening it if required."""
    mine_map = find_blank_mine_map_window()
    if mine_map:
        return True, mine_map, "Mine Map already open."

    ok, msg = open_module_window("Mine Map")
    if not ok:
        return False, None, msg

    mine_map = find_blank_mine_map_window()
    if not mine_map:
        return False, None, "Mine Map opener ran but blank Mine Map window was not found."

    return True, mine_map, "Mine Map opened."


def click_mine_map_relative(label, rel_x, rel_y):
    """Click inside the detached Mine Map window using Mine Map toolbar-aware coordinate rules."""
    ok, mine_map, msg = ensure_mine_map_window()
    if not ok:
        return False, msg

    screen_x, screen_y = resolve_window_relative_point(
        mine_map,
        rel_x,
        rel_y,
        right_anchor_width=globals().get("MINE_MAP_TOOLBAR_MAX_WIDTH", 1700)
    )

    pyautogui.click(screen_x, screen_y)
    time.sleep(MENU_CLICK_DELAY_SECS)
    return True, f"Clicked Mine Map {label}."


def find_existing_fast_access_map_forms_window():
    """Return an existing Map Forms Fast Access window only when the title clearly says Map."""
    for win in gw.getAllWindows():
        title = (win.title or "").strip()
        lower = title.casefold()

        if "fast access" in lower and "map" in lower:
            return win

    return None


def find_fast_access_map_forms_window():
    """Find the Map Forms Fast Access window after clicking its opener."""
    candidates = []
    for win in gw.getAllWindows():
        title = (win.title or "").strip()
        if not title:
            continue
        lower = title.casefold()
        if "fast access" in lower and "map" in lower:
            candidates.append(win)
    if candidates:
        return max(candidates, key=lambda w: w.width * w.height)

    fast_access_windows = []
    for win in gw.getAllWindows():
        title = (win.title or "").strip()
        if title.casefold() == "fast access":
            fast_access_windows.append(win)
    if len(fast_access_windows) == 1:
        return fast_access_windows[0]
    return None


def open_module_window(module_title, saved_coords=None):
    """Open configured CMS module."""
    if module_title == "Mine Map":
        existing = find_module_window(module_title, preferred_coords=saved_coords)
        if existing:
            if saved_coords:
                move_window_to_layout(existing, saved_coords)
            return True, f"{module_title} already open."

        if FORCE_REOPEN_MINE_MAP_ON_RESTORE:
            close_blank_mine_map_windows()
        existing = None

    elif module_title == "Fast Access(Map Forms)":
        existing = find_existing_fast_access_map_forms_window()

    else:
        existing = find_module_window(module_title)

    if existing:
        if saved_coords:
            move_window_to_layout(existing, saved_coords)
        return True, f"{module_title} already open."

    opener_steps = load_module_openers().get(module_title)
    if not opener_steps:
        return False, f"No opener configured for {module_title} in {os.path.basename(active_windows_file())}."

    cms_win = find_window(get_cms_window_title())
    if not cms_win:
        return False, f"Could not find {get_cms_window_title()}."

    activate_window(cms_win)
    opened_win = None

    for step in opener_steps:
        if not isinstance(step, (list, tuple)) or len(step) < 1:
            continue

        action = step[0]

        if action == "require_mine_map":
            ok, mine_map, msg = ensure_mine_map_window()
            if not ok:
                return False, msg
            continue

        if action == "drag_new_blank_window" and len(step) == 3:
            opened_win = drag_new_blank_window(cms_win, step[1], step[2])
            continue

        if action == "mine_map_click" and len(step) == 3:
            label = step[1]
            coords = step[2]
            if isinstance(coords, (list, tuple)) and len(coords) == 2:
                ok, msg = click_mine_map_relative(label, coords[0], coords[1])
                if not ok:
                    return False, msg
            continue

        if len(step) >= 2:
            coords = step[1]
            if isinstance(coords, (list, tuple)) and len(coords) == 2:
                click_cms_relative(cms_win, action, coords[0], coords[1])

                early_win = early_find_opened_module_window(module_title)
                if early_win:
                    opened_win = early_win
                    break

    if not opened_win:
        if module_title == "Fast Access(Map Forms)":
            end_time = time.time() + MODULE_OPEN_TIMEOUT_SECS
            while time.time() < end_time:
                opened_win = find_fast_access_map_forms_window()
                if opened_win:
                    break
                time.sleep(0.05)
        else:
            opened_win = wait_for_window(module_title)

    if not opened_win:
        return False, f"Clicked opener but {module_title} did not appear."

    if saved_coords:
        move_window_to_layout(opened_win, saved_coords)

    return True, f"Opened {module_title}."


# ── Core logic ───────────────────────────────────────────────────────────────

def save_layout(username):
    """Capture current window positions and write to the user's scale-specific profile."""
    targets = load_target_windows()
    if not targets:
        return False, f"{os.path.basename(active_windows_file())} is missing or empty."

    layout = {}
    missing = []

    previous_layout = {}
    ppath = profile_path(username)
    if os.path.exists(ppath):
        try:
            with open(ppath, "r") as f:
                previous_layout = json.load(f)
        except Exception:
            previous_layout = {}

    for title in targets:
        win = find_module_window(title, preferred_coords=previous_layout.get(title))
        if win:
            layout[title] = {
                "x": win.left,
                "y": win.top,
                "w": win.width,
                "h": win.height
            }
        else:
            missing.append(title)

    if not layout:
        return False, "No target windows found. Make sure the Java app is open."

    with open(profile_path(username), "w") as f:
        json.dump(layout, f, indent=4)

    msg = f"Saved {len(layout)} window(s) for {username} at {active_scale_tag()}% scale."
    msg += f"\nConfig: {os.path.basename(active_windows_file())}"
    msg += f"\nProfile: {os.path.basename(profile_path(username))}"
    if missing:
        msg += f"\nNot found (skipped): {', '.join(missing)}"
    return True, msg


def ordered_restore_items(layout):
    """
    Restore order matters:
    1. CMS first, so all relative menu clicks use the saved CMS location.
    2. Mine Map second, so Mine Map-dependent modules can use the detached map window.
    3. Everything else in the saved profile order.
    """
    priority = {
        "Control for Miners System": 0,
        "Mine Map": 1,
    }
    return sorted(
        layout.items(),
        key=lambda item: (priority.get(item[0], 2), list(layout.keys()).index(item[0]))
    )


def _all_current_windows():
    """Return current top-level windows, using native EnumWindows when available."""
    try:
        if "get_all_windows_fast" in globals():
            return get_all_windows_fast()
    except Exception:
        pass
    try:
        return gw.getAllWindows()
    except Exception:
        return []


def _is_cms_main_window(win):
    """Return True for the main CMS shell window, which must never be auto-closed."""
    title = (getattr(win, "title", "") or "").strip().casefold()
    cms_title = get_cms_window_title().strip().casefold()
    return bool(cms_title and cms_title in title)


def _is_safe_extra_window_candidate(win, cms_pid):
    """
    Return True for CMS-owned top-level windows that are safe to close before restore.
    """
    hwnd = get_hwnd(win)
    if hwnd is None:
        return False

    if get_window_pid(hwnd) != cms_pid:
        return False

    if _is_cms_main_window(win):
        return False

    if is_window_cloaked(hwnd):
        return False

    title = (getattr(win, "title", "") or "").strip()

    if not title:
        return is_reasonable_blank_window(win, target_pid=cms_pid)

    try:
        if win.width <= 0 or win.height <= 0:
            return False
    except Exception:
        return False

    try:
        if not is_window_visible_by_hwnd(hwnd) and not win.isMinimized:
            return False
    except Exception:
        pass

    return True


def close_extra_cms_pid_windows_before_restore(layout):
    """
    Close CMS-PID top-level windows that are not part of the selected layout.
    """
    global MINE_MAP_HWND

    if not CLOSE_EXTRA_CMS_PID_WINDOWS_BEFORE_RESTORE:
        return []
    if not isinstance(layout, dict) or not layout:
        return []

    cms_win = find_window(get_cms_window_title())
    cms_hwnd = get_hwnd(cms_win) if cms_win else None
    cms_pid = get_window_pid(cms_hwnd) if cms_hwnd else None
    if not cms_pid:
        return []

    protected_hwnds = set()
    if cms_hwnd is not None:
        protected_hwnds.add(cms_hwnd)

    for title, coords in layout.items():
        try:
            if title == "Mine Map":
                win = find_blank_mine_map_window(preferred_coords=coords)
            elif title == "Fast Access(Map Forms)":
                win = find_existing_fast_access_map_forms_window()
            else:
                win = find_window(title)
            hwnd = get_hwnd(win) if win else None
            if hwnd is not None:
                protected_hwnds.add(hwnd)
        except Exception:
            pass

    closed = []

    for win in list(_all_current_windows()):
        try:
            hwnd = get_hwnd(win)
            if hwnd is None or hwnd in protected_hwnds:
                continue
            if not _is_safe_extra_window_candidate(win, cms_pid):
                continue

            title = (getattr(win, "title", "") or "").strip()
            label = title if title else "Blank CMS window"

            win.close()
            closed.append(label)

            if hwnd == MINE_MAP_HWND:
                MINE_MAP_HWND = None

            time.sleep(CLOSE_EXTRA_WINDOW_SETTLE_SECS)
        except Exception:
            pass

    return closed


def restore_layout(username, delay_secs=RESTORE_DELAY_SECS, step_callback=None):
    """
    Read the user's scale-specific profile and move windows into saved positions.
    """
    def notify(title, status):
        if step_callback:
            try:
                step_callback(title, status)
            except Exception:
                pass

    ppath = profile_path(username)
    if not os.path.exists(ppath):
        return False, f"No {active_scale_tag()}% saved layout for {username}. Save one first."

    with open(ppath, "r") as f:
        layout = json.load(f)

    if delay_secs > 0:
        time.sleep(delay_secs)

    closed_extra = close_extra_cms_pid_windows_before_restore(layout)

    moved = []
    opened = []
    missing = []

    notify(None, "init")

    for title, coords in ordered_restore_items(layout):
        notify(title, "running")
        try:
            if title == "Mine Map":
                if FORCE_REOPEN_MINE_MAP_ON_RESTORE:
                    close_blank_mine_map_windows()
                    win = None
                else:
                    win = find_module_window(title, preferred_coords=coords)
            elif title == "Fast Access(Map Forms)":
                win = find_existing_fast_access_map_forms_window()
            else:
                win = find_module_window(title)

            if not win:
                ok, msg = open_module_window(title, saved_coords=coords)
                if ok:
                    opened.append(title)
                    moved.append(title)
                    notify(title, "done")
                else:
                    missing.append(f"{title} ({msg})")
                    notify(title, "failed")
                continue

            moved_win = move_window_to_layout(win, coords)

            if title == "Mine Map":
                global MINE_MAP_HWND
                MINE_MAP_HWND = get_hwnd(moved_win or win)

            moved.append(title)
            notify(title, "done")
        except Exception as e:
            missing.append(f"{title} ({e})")
            notify(title, "failed")

    if not moved:
        return False, "No windows were moved or opened. Check CMS is open and the correct scale config exists."

    msg = f"Restored {len(moved)} window(s) for {username} at {active_scale_tag()}% scale."
    msg += "\nConfig: " + os.path.basename(active_windows_file())
    msg += "\nProfile: " + os.path.basename(ppath)
    if closed_extra:
        msg += "\nClosed extra before restore: " + ", ".join(closed_extra)
    if opened:
        msg += "\nOpened first: " + ", ".join(opened)
    if missing:
        msg += "\nNot opened/found: " + ", ".join(missing)
    return len(missing) == 0, msg


def delete_profile(username):
    """Remove a user's saved layout file for the current display scale."""
    ppath = profile_path(username)
    if not os.path.exists(ppath):
        return False, f"No {active_scale_tag()}% profile found for {username}."
    try:
        os.remove(ppath)
        return True, f"{active_scale_tag()}% profile deleted for {username}."
    except Exception as e:
        return False, f"Could not delete profile: {e}"


# ── Name button widget ────────────────────────────────────────────────────────

class NameButton(tk.Button):
    """
    A single selectable name button inside a crew column.
    Green tint = profile saved. Amber tint = no profile yet.
    Highlights with accent colour when selected.
    """

    def __init__(self, parent, name, on_select_cb, **kwargs):
        self.name = name
        self._on_select_cb = on_select_cb
        self._selected = False

        super().__init__(
            parent,
            text=self.name,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            borderwidth=0,
            padx=10,
            pady=4,
            anchor="w",
            cursor="hand2",
            command=self._clicked,
            **kwargs
        )
        self.refresh()

    def refresh(self):
        """Update colour and label to reflect current profile state."""
        has = profile_exists(self.name)
        if self._selected:
            bg = CLR_ACCENT
            fg = "#FFFFFF"
        elif has:
            bg = CLR_BTN_RESTORE
            fg = CLR_STATUS_OK
        else:
            bg = CLR_BTN_SAVE
            fg = CLR_STATUS_WARN

        marker = "●" if has else "○"
        self.config(
            text=f"{marker}  {self.name}",
            bg=bg,
            fg=fg,
            activebackground=bg,
            activeforeground=fg
        )

    def set_selected(self, selected: bool):
        self._selected = selected
        self.refresh()

    def _clicked(self):
        self._on_select_cb(self.name)


# ── Scrollable Crew Column ────────────────────────────────────────────────────

class ScrollableCrewList(tk.Frame):
    """
    Holds a vertical list of NameButtons inside a crew column.
    Automatically shows a thin scrollbar only when the crew list exceeds the column height.
    """

    def __init__(self, parent, bg):
        super().__init__(parent, bg=bg)
        self.bg = bg

        self.canvas = tk.Canvas(
            self,
            bg=bg,
            bd=0,
            highlightthickness=0
        )
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)

        self._win_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)

        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        self.canvas.bind("<Enter>", self._bind_mousewheel)
        self.canvas.bind("<Leave>", self._unbind_mousewheel)

    def _on_inner_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar_visibility()

    def _on_canvas_configure(self, event):
        self.canvas.itemconfig(self._win_id, width=event.width)
        self._update_scrollbar_visibility()

    def _update_scrollbar_visibility(self):
        req_h = self.inner.winfo_reqheight()
        canvas_h = self.canvas.winfo_height()
        if canvas_h > 10 and req_h > canvas_h:
            if not self.scrollbar.winfo_ismapped():
                self.scrollbar.pack(side="right", fill="y", padx=(2, 0))
        else:
            if self.scrollbar.winfo_ismapped():
                self.scrollbar.pack_forget()

    def _bind_mousewheel(self, _event=None):
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _unbind_mousewheel(self, _event=None):
        self.canvas.unbind_all("<MouseWheel>")

    def _on_mousewheel(self, event):
        if self.inner.winfo_reqheight() <= self.canvas.winfo_height():
            return
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")


# ── GUI ──────────────────────────────────────────────────────────────────────

class LayoutApp:

    def __init__(self, root):
        self.root = root
        self.root.title(f"Layout Manager - {active_scale_tag()}%")
        self.root.geometry("520x860")
        self.root.minsize(480, 720)
        self.root.resizable(True, True)
        self.root.configure(bg=CLR_BG)

        self._selected_user = None
        self._all_buttons = {}              # name -> NameButton, across all tabs
        self._current_loading_status = {}   # title -> restore progress state

        self._configure_soft_industrial_theme()
        self._build_ui()
        self._restore_last_user()

        # Redraw the preview after Tkinter has finished laying out the startup UI.
        self.root.after(150, self._draw_startup_preview)

    # ── UI construction ──────────────────────────────────────────────────────

    def _rebuild_ui(self, select_tab=None):
        """Rebuilds the interface after users.json changes."""
        for child in self.root.winfo_children():
            child.destroy()

        self._selected_user = None
        self._all_buttons = {}
        self._build_ui()
        self._restore_last_user()

        if select_tab and select_tab in self._tab_indices:
            self.notebook.select(self._tab_indices[select_tab])

    def _populate_user_list(self):
        """Refreshes the Users tab Treeview from users.json."""
        if not hasattr(self, "user_tree"):
            return

        for item in self.user_tree.get_children():
            self.user_tree.delete(item)

        self._manager_users = load_users_raw()
        scale_label = f"{active_scale_tag()}%"

        for idx, user in enumerate(self._manager_users):
            name = user["name"]
            crew = user["crew"]
            has_layout = profile_exists(name)
            status_text = f"● Saved ({scale_label})" if has_layout else "○ Not saved"
            tag = "saved" if has_layout else "unsaved"
            self.user_tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(name, f"Crew {crew}", status_text),
                tags=(tag,)
            )

        self._on_manager_select()

    def _selected_manager_user(self):
        """Returns the selected user dictionary from the Users tab Treeview."""
        if not hasattr(self, "user_tree"):
            return None

        selection = self.user_tree.selection()
        if not selection:
            return None

        try:
            idx = int(selection[0])
        except ValueError:
            return None

        if idx < 0 or idx >= len(getattr(self, "_manager_users", [])):
            return None

        return self._manager_users[idx]

    def _on_manager_select(self, _event=None):
        """Updates the Remove Selected button state when a row is picked."""
        if not hasattr(self, "btn_remove_user"):
            return
        user = self._selected_manager_user()
        if user:
            self.btn_remove_user.config(
                state="normal",
                text=f"Remove {user['name']}"
            )
        else:
            self.btn_remove_user.config(
                state="disabled",
                text="Remove Selected"
            )

    def _on_add_user(self, _event=None):
        name = self.user_name_var.get().strip()
        crew_raw = self.user_crew_var.get().strip().upper()
        crew = crew_raw.replace("CREW", "").strip()

        ok, msg = add_user_record(name, crew)
        if not ok:
            messagebox.showwarning("Add Profile", msg)
            return

        self.user_name_var.set("")
        self._set_status(msg, CLR_STATUS_OK)
        self._rebuild_ui(select_tab="Users")

    def _on_delete_user(self):
        user = self._selected_manager_user()
        if not user:
            messagebox.showwarning("Remove Profile", "Select a profile from the list first.")
            return

        name = user["name"]
        delete_profile_too = bool(self.delete_profile_var.get())
        extra = "\n\nTheir saved window layout file will also be deleted." if delete_profile_too else ""

        if not messagebox.askyesno("Remove Profile", f"Remove {name} (Crew {user['crew']})?{extra}"):
            return

        ok, msg = delete_user_record(name)
        if not ok:
            messagebox.showerror("Remove Profile", msg)
            return

        if delete_profile_too:
            delete_profile(name)

        if self._selected_user == name:
            set_last_user("")

        self._set_status(msg, CLR_STATUS_OK)
        self._rebuild_ui(select_tab="Users")

    def _draw_layout_preview(self, username, highlight_statuses=None):
        """Draw a wide, aspect-correct preview of the saved virtual desktop layout."""
        if not hasattr(self, "preview_canvas"):
            return

        canvas = self.preview_canvas
        canvas.delete("all")

        if not username:
            return

        ppath = profile_path(username)
        if not os.path.exists(ppath):
            return

        try:
            with open(ppath, "r") as f:
                layout = json.load(f)
        except Exception:
            return

        if not isinstance(layout, dict) or not layout:
            return

        windows = []
        for title, coords in layout.items():
            try:
                x = int(coords["x"])
                y = int(coords["y"])
                w = max(1, int(coords["w"]))
                h = max(1, int(coords["h"]))
            except Exception:
                continue
            windows.append((title, x, y, w, h))

        if not windows:
            return

        min_x = min(x for _, x, _, _, _ in windows)
        min_y = min(y for _, _, y, _, _ in windows)
        max_x = max(x + w for _, x, _, w, _ in windows)
        max_y = max(y + h for _, _, y, _, h in windows)

        bounds_w = max(1, max_x - min_x)
        bounds_h = max(1, max_y - min_y)

        canvas_w = max(1, int(canvas.winfo_width() or canvas["width"]))
        canvas_h = max(1, int(canvas.winfo_height() or canvas["height"]))
        pad = 6
        usable_w = max(1, canvas_w - (pad * 2))
        usable_h = max(1, canvas_h - (pad * 2))

        scale = min(usable_w / bounds_w, usable_h / bounds_h)
        draw_w = bounds_w * scale
        draw_h = bounds_h * scale
        offset_x = pad + (usable_w - draw_w) / 2
        offset_y = pad + (usable_h - draw_h) / 2

        def sx(value):
            return offset_x + ((value - min_x) * scale)

        def sy(value):
            return offset_y + ((value - min_y) * scale)

        canvas.create_rectangle(offset_x, offset_y, offset_x + draw_w, offset_y + draw_h,
                                outline="#555555", width=1)

        if bounds_w / bounds_h >= 3.0:
            mid_x = offset_x + draw_w / 2
            canvas.create_line(mid_x, offset_y, mid_x, offset_y + draw_h,
                               fill="#3a3a3a", dash=(3, 3))

        status_colours = {
            "running": "#FAC775",
            "done": "#0F9D75",
            "failed": "#D94A2B",
        }
        highlight_statuses = highlight_statuses or {}

        for title, x, y, w, h in windows:
            x1 = sx(x)
            y1 = sy(y)
            x2 = sx(x + w)
            y2 = sy(y + h)

            if x2 - x1 < 3:
                x2 = x1 + 3
            if y2 - y1 < 3:
                y2 = y1 + 3

            status = highlight_statuses.get(title)
            if status in status_colours:
                colour = status_colours[status]
            elif title == "Control for Miners System":
                colour = "#4A90E2"
            elif title == "Mine Map":
                colour = "#E94E4E"
            else:
                colour = "#888888"

            outline = "#FFFFFF" if status == "running" else "#111111"
            width = 2 if status == "running" else 1
            canvas.create_rectangle(int(x1), int(y1), int(x2), int(y2),
                                    fill=colour, outline=outline, width=width)

            rect_w = x2 - x1
            rect_h = y2 - y1
            label = title[:12]
            if status == "running":
                label = "▶ " + label[:10]
            elif status == "done":
                label = "✓ " + label[:10]
            elif status == "failed":
                label = "! " + label[:10]

            if rect_w > 34 and rect_h > 14:
                canvas.create_text(int((x1 + x2) / 2), int((y1 + y2) / 2),
                                   text=label, fill="white", font=("Segoe UI", 6))

    # ── UI helpers ──────────────────────────────────

    def _display_version(self):
        raw = str(VERSION).strip()
        return f"v{raw}"

    def _configure_soft_industrial_theme(self):
        """Styling for tabs, comboboxes, and user directory table."""
        self.ui = {
            "outer_pad": 10,
            "gap": 7,
            "panel_bg": "#FAFAF8",
            "tab_idle": "#ECEAE4",
            "preview_bg": "#1F211F",
            "danger_soft": "#F8E6E2",
        }

        self.style = ttk.Style()
        try:
            self.style.theme_use("clam")
        except Exception:
            pass

        self.style.configure("Soft.TNotebook",
                             background=CLR_SURFACE,
                             borderwidth=0,
                             tabmargins=(0, 0, 0, 0))
        self.style.configure("Soft.TNotebook.Tab",
                             font=("Segoe UI", 10, "bold"),
                             padding=(12, 5),
                             width=13,
                             background=self.ui["tab_idle"],
                             foreground=CLR_TEXT_MUTED,
                             borderwidth=1)
        self.style.map("Soft.TNotebook.Tab",
                       background=[("selected", CLR_SURFACE), ("active", "#F4F2EE")],
                       foreground=[("selected", CLR_ACCENT), ("active", CLR_TEXT)],
                       padding=[("selected", (12, 5)), ("!selected", (12, 5))])
        try:
            self.style.layout("Soft.TNotebook.Tab", [
                ("Notebook.tab", {
                    "sticky": "nswe",
                    "children": [
                        ("Notebook.padding", {
                            "side": "top",
                            "sticky": "nswe",
                            "children": [
                                ("Notebook.label", {"side": "top", "sticky": ""})
                            ]
                        })
                    ]
                })
            ])
        except Exception:
            pass

        self.style.configure("Soft.TCombobox",
                             padding=4,
                             fieldbackground=CLR_SURFACE,
                             background=CLR_SURFACE,
                             foreground=CLR_TEXT)

        # Clean Treeview styling for the Users tab
        self.style.configure("Users.Treeview",
                             font=("Segoe UI", 9),
                             rowheight=26,
                             background=self.ui["panel_bg"],
                             fieldbackground=self.ui["panel_bg"],
                             foreground=CLR_TEXT,
                             borderwidth=0)
        self.style.configure("Users.Treeview.Heading",
                             font=("Segoe UI", 9, "bold"),
                             background=CLR_CREW_HEADER,
                             foreground=CLR_CREW_HEADER_TEXT,
                             relief="flat",
                             padding=(6, 4))
        self.style.map("Users.Treeview",
                       background=[("selected", CLR_ACCENT)],
                       foreground=[("selected", "#FFFFFF")])
        self.style.map("Users.Treeview.Heading",
                       background=[("active", "#E2E0FC")])

    def _make_card(self, parent, title=None):
        card = tk.Frame(parent, bg=CLR_SURFACE,
                        highlightbackground=CLR_BORDER,
                        highlightcolor=CLR_BORDER,
                        highlightthickness=1,
                        bd=0)
        if title:
            head = tk.Frame(card, bg=CLR_SURFACE)
            head.pack(fill="x", padx=10, pady=(6, 0))
            tk.Label(head, text=title,
                     font=("Segoe UI", 10, "bold"),
                     bg=CLR_SURFACE, fg=CLR_TEXT,
                     anchor="w").pack(anchor="w")
        content = tk.Frame(card, bg=CLR_SURFACE)
        content.pack(fill="both", expand=True, padx=10, pady=(5, 8))
        return card, content

    def _soft_button(self, parent, text, bg, active_bg, fg=CLR_TEXT,
                     font=("Segoe UI", 10, "bold"), command=None, **kwargs):
        return tk.Button(parent,
                         text=text,
                         font=font,
                         bg=bg,
                         fg=fg,
                         activebackground=active_bg,
                         activeforeground=fg,
                         relief="flat",
                         bd=0,
                         borderwidth=0,
                         highlightthickness=0,
                         padx=10,
                         pady=6,
                         cursor="hand2",
                         command=command,
                         **kwargs)

    def _build_ui(self):
        outer_pad = self.ui["outer_pad"]
        gap = self.ui["gap"]

        # ── Main shell ───────────────────────────────────────────────────────
        self.main_shell = tk.Frame(self.root, bg=CLR_BG)
        self.main_shell.pack(fill="both", expand=True, padx=outer_pad, pady=outer_pad)

        # ── Header ───────────────────────────────────────────────────────────
        hdr = tk.Frame(self.main_shell, bg=CLR_SURFACE,
                       highlightbackground=CLR_BORDER,
                       highlightcolor=CLR_BORDER,
                       highlightthickness=1,
                       bd=0)
        hdr.pack(fill="x", pady=(0, gap))
        hdr.columnconfigure(0, weight=1)

        hdr_left = tk.Frame(hdr, bg=CLR_SURFACE)
        hdr_left.grid(row=0, column=0, sticky="w", padx=12, pady=7)
        tk.Label(hdr_left, text="Layout Manager",
                 font=("Segoe UI", 13, "bold"),
                 bg=CLR_SURFACE, fg=CLR_TEXT, anchor="w").pack(anchor="w")
        tk.Label(hdr_left, text="Screen layout control panel",
                 font=("Segoe UI", 8),
                 bg=CLR_SURFACE, fg=CLR_TEXT_MUTED, anchor="w").pack(anchor="w")

        hdr_right = tk.Frame(hdr, bg=CLR_SURFACE)
        hdr_right.grid(row=0, column=1, sticky="e", padx=12, pady=7)
        tk.Label(hdr_right, text=self._display_version(),
                 font=("Segoe UI", 8, "bold"),
                 bg=CLR_SURFACE, fg=CLR_TEXT_MUTED).pack(anchor="e")
        tk.Label(hdr_right, text=f"Scale {active_scale_tag()}%",
                 font=("Segoe UI", 8),
                 bg=CLR_SURFACE, fg=CLR_TEXT_MUTED).pack(anchor="e")
        self.status_dot = tk.Label(hdr_right, text="●",
                                   font=("Segoe UI", 10),
                                   bg=CLR_SURFACE, fg=CLR_TEXT_MUTED)

        # ── Operator selection card (expands to fit 6+ profiles cleanly) ─────
        operator_card, operator_body = self._make_card(self.main_shell, title="Select Operator")
        operator_card.pack(fill="both", expand=True, pady=(0, gap))

        legend = tk.Frame(operator_body, bg=CLR_SURFACE)
        legend.pack(fill="x", pady=(0, 5))
        tk.Label(legend, text="Status:",
                 font=("Segoe UI", 8, "bold"),
                 bg=CLR_SURFACE, fg=CLR_TEXT_MUTED).pack(side="left")
        tk.Label(legend, text="  ● Saved",
                 font=("Segoe UI", 8, "bold"),
                 bg=CLR_SURFACE, fg=CLR_STATUS_OK).pack(side="left", padx=(6, 2))
        tk.Label(legend, text="  ○ Not saved",
                 font=("Segoe UI", 8, "bold"),
                 bg=CLR_SURFACE, fg=CLR_STATUS_WARN).pack(side="left", padx=(8, 0))

        # ── Crew tabs ────────────────────────────────────────────────────────
        self.notebook = ttk.Notebook(operator_body, style="Soft.TNotebook")
        self.notebook.pack(fill="both", expand=True)
        self.notebook.configure(height=310)

        crews_data = load_users()
        self._tab_indices = {}   # tab_label -> notebook tab index

        for tab_label, crew_letters in TAB_CREWS:
            tab_frame = tk.Frame(self.notebook, bg=CLR_SURFACE,
                                 highlightbackground=CLR_BORDER,
                                 highlightcolor=CLR_BORDER,
                                 highlightthickness=1,
                                 bd=0)
            self.notebook.add(tab_frame, text=f"  {tab_label}  ")
            idx = self.notebook.index("end") - 1
            self._tab_indices[tab_label] = idx

            tab_inner = tk.Frame(tab_frame, bg=CLR_SURFACE)
            tab_inner.pack(fill="both", expand=True, padx=6, pady=6)
            tab_inner.columnconfigure(0, weight=1, uniform="crew")
            tab_inner.columnconfigure(1, weight=1, uniform="crew")
            tab_inner.rowconfigure(0, weight=1)

            for col, crew_letter in enumerate(crew_letters):
                col_frame = tk.Frame(tab_inner, bg=self.ui["panel_bg"],
                                     highlightbackground="#E4E1D8",
                                     highlightcolor="#E4E1D8",
                                     highlightthickness=1,
                                     bd=0)
                col_frame.grid(row=0, column=col, sticky="nsew",
                               padx=((0, 5) if col == 0 else (5, 0)), pady=0)

                names = crews_data.get(crew_letter, [])
                count_str = f" ({len(names)})" if names else ""

                tk.Label(col_frame,
                         text=f"Crew {crew_letter}{count_str}",
                         font=("Segoe UI", 10, "bold"),
                         bg=CLR_CREW_HEADER,
                         fg=CLR_CREW_HEADER_TEXT,
                         pady=5,
                         anchor="center").pack(fill="x")

                scroll_col = ScrollableCrewList(col_frame, bg=self.ui["panel_bg"])
                scroll_col.pack(fill="both", expand=True, padx=6, pady=5)

                if names:
                    for name in names:
                        btn = NameButton(scroll_col.inner, name, on_select_cb=self._apply_selection)
                        btn.pack(fill="x", pady=2)
                        self._all_buttons[name] = btn
                else:
                    tk.Label(scroll_col.inner,
                             text="No members",
                             font=("Segoe UI", 9),
                             bg=self.ui["panel_bg"],
                             fg=CLR_TEXT_MUTED).pack(pady=12)

        # ── User management tab (Separated Add vs. Directory/Remove) ─────────
        users_tab = tk.Frame(self.notebook, bg=CLR_SURFACE,
                             highlightbackground=CLR_BORDER,
                             highlightcolor=CLR_BORDER,
                             highlightthickness=1,
                             bd=0)
        self.notebook.add(users_tab, text="  Manage Users  ")
        self._tab_indices["Users"] = self.notebook.index("end") - 1

        users_tab.columnconfigure(0, weight=1)
        users_tab.rowconfigure(1, weight=1)

        # 1. Top Box: Add New Controller
        add_box = tk.Frame(users_tab, bg=self.ui["panel_bg"],
                           highlightbackground="#E4E1D8",
                           highlightcolor="#E4E1D8",
                           highlightthickness=1,
                           bd=0)
        add_box.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 6))
        add_box.columnconfigure(1, weight=1)

        tk.Label(add_box, text="Add Controller:",
                 font=("Segoe UI", 9, "bold"),
                 bg=self.ui["panel_bg"], fg=CLR_TEXT).grid(
                     row=0, column=0, columnspan=4, sticky="w", padx=8, pady=(5, 2)
                 )

        tk.Label(add_box, text="Name",
                 font=("Segoe UI", 8, "bold"),
                 bg=self.ui["panel_bg"], fg=CLR_TEXT_MUTED).grid(
                     row=1, column=0, sticky="w", padx=(8, 4), pady=(0, 7)
                 )

        self.user_name_var = tk.StringVar()
        name_entry = tk.Entry(
            add_box,
            textvariable=self.user_name_var,
            font=("Segoe UI", 10),
            relief="flat",
            bg=CLR_SURFACE,
            fg=CLR_TEXT,
            highlightthickness=1,
            highlightbackground=CLR_BORDER
        )
        name_entry.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=(0, 7), ipady=3)
        name_entry.bind("<Return>", self._on_add_user)

        self.user_crew_var = tk.StringVar(value="Crew A")
        crew_combo = ttk.Combobox(
            add_box,
            textvariable=self.user_crew_var,
            values=["Crew A", "Crew B", "Crew C", "Crew D"],
            state="readonly",
            width=8,
            style="Soft.TCombobox"
        )
        crew_combo.grid(row=1, column=2, sticky="ew", padx=(0, 8), pady=(0, 7))

        self._soft_button(
            add_box,
            text="+ Add",
            font=("Segoe UI", 9, "bold"),
            bg=CLR_BTN_SAVE,
            active_bg=CLR_BTN_SAVE_ACTIVE,
            fg=CLR_STATUS_WARN,
            padx=12,
            pady=4,
            command=self._on_add_user
        ).grid(row=1, column=3, sticky="e", padx=(0, 8), pady=(0, 7))

        # 2. Middle Box: Existing Profiles Table
        list_frame = tk.Frame(users_tab, bg=CLR_SURFACE,
                              highlightbackground=CLR_BORDER,
                              highlightcolor=CLR_BORDER,
                              highlightthickness=1,
                              bd=0)
        list_frame.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 6))
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)

        self.user_tree = ttk.Treeview(
            list_frame,
            columns=("name", "crew", "status"),
            show="headings",
            selectmode="browse",
            style="Users.Treeview",
            height=5
        )
        self.user_tree.heading("name", text="Controller", anchor="w")
        self.user_tree.heading("crew", text="Crew", anchor="center")
        self.user_tree.heading("status", text="Layout Status", anchor="w")

        self.user_tree.column("name", width=150, anchor="w", stretch=True)
        self.user_tree.column("crew", width=75, anchor="center", stretch=False)
        self.user_tree.column("status", width=130, anchor="w", stretch=False)

        self.user_tree.tag_configure("saved", foreground=CLR_STATUS_OK)
        self.user_tree.tag_configure("unsaved", foreground=CLR_TEXT_MUTED)

        self.user_tree.grid(row=0, column=0, sticky="nsew")
        self.user_tree.bind("<<TreeviewSelect>>", self._on_manager_select)

        user_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.user_tree.yview)
        user_scroll.grid(row=0, column=1, sticky="ns")
        self.user_tree.configure(yscrollcommand=user_scroll.set)

        # 3. Bottom Bar: Remove Selected Controls
        remove_bar = tk.Frame(users_tab, bg=CLR_SURFACE)
        remove_bar.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 7))
        remove_bar.columnconfigure(0, weight=1)

        self.delete_profile_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            remove_bar,
            text="Also delete saved layout file",
            variable=self.delete_profile_var,
            font=("Segoe UI", 8),
            bg=CLR_SURFACE,
            fg=CLR_TEXT_MUTED,
            activebackground=CLR_SURFACE,
            selectcolor=CLR_SURFACE,
            anchor="w"
        ).grid(row=0, column=0, sticky="w")

        self.btn_remove_user = self._soft_button(
            remove_bar,
            text="Remove Selected",
            font=("Segoe UI", 9, "bold"),
            bg=self.ui["danger_soft"],
            active_bg="#F2C9C1",
            fg=CLR_STATUS_ERR,
            padx=12,
            pady=4,
            state="disabled",
            command=self._on_delete_user
        )
        self.btn_remove_user.grid(row=0, column=1, sticky="e")

        self._populate_user_list()

        # ── Actions card ─────────────────────────────────────────────────────
        actions_card, actions_body = self._make_card(self.main_shell, title="Actions")
        actions_card.pack(fill="x", pady=(0, gap))
        actions_body.columnconfigure(0, weight=1)
        actions_body.columnconfigure(1, weight=0)

        self.btn_restore = self._soft_button(
            actions_body,
            text="⟳  Restore Layout",
            font=("Segoe UI", 11, "bold"),
            bg=CLR_BTN_RESTORE,
            active_bg=CLR_BTN_RESTORE_ACTIVE,
            fg=CLR_TEXT,
            command=self._on_restore
        )
        self.btn_restore.grid(row=0, column=0, sticky="ew", padx=(0, 8), ipady=0)

        self.btn_save = self._soft_button(
            actions_body,
            text="Save Layout",
            font=("Segoe UI", 10, "bold"),
            bg=CLR_BTN_SAVE,
            active_bg=CLR_BTN_SAVE_ACTIVE,
            fg=CLR_TEXT,
            width=12,
            command=self._on_save
        )
        self.btn_save.grid(row=0, column=1, sticky="ew", ipady=0)

        self.btn_delete = tk.Button(
            actions_body,
            text="Delete saved layout",
            font=("Segoe UI", 8),
            bg=CLR_SURFACE,
            activebackground=CLR_SURFACE,
            fg=CLR_STATUS_ERR,
            activeforeground=CLR_STATUS_ERR,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            cursor="hand2",
            state="disabled",
            command=self._on_delete
        )
        self.btn_delete.grid(row=1, column=1, sticky="e", pady=(4, 0))

        # ── Layout Preview card ──────────────────────────────────────────────
        preview_card, preview_body = self._make_card(self.main_shell, title="Layout Preview")
        preview_card.pack(fill="x", pady=(0, gap))

        self.preview_canvas = tk.Canvas(
            preview_body,
            width=400,
            height=125,
            bg=self.ui["preview_bg"],
            highlightthickness=1,
            highlightbackground="#3A3A37",
            bd=0
        )
        self.preview_canvas.pack(fill="x")
        self.preview_canvas.bind(
            "<Configure>",
            lambda _e: self._draw_layout_preview(self._selected_user, self._current_loading_status)
        )

        # ── Status bar ───────────────────────────────────────────────────────
        self.status_var = tk.StringVar(value="Select your name to get started.")
        self.status_label = tk.Label(
            self.main_shell,
            textvariable=self.status_var,
            font=("Segoe UI", 9),
            bg=CLR_BG, fg=CLR_TEXT_MUTED,
            wraplength=475,
            justify="left", anchor="w"
        )
        self.status_label.pack(fill="x", pady=(0, 0))

    # ── Selection logic ──────────────────────────────────────────────────────

    def _apply_selection(self, name):
        """Deselect previous, highlight new, update buttons and status."""
        if self._selected_user and self._selected_user in self._all_buttons:
            self._all_buttons[self._selected_user].set_selected(False)

        self._selected_user = name
        set_last_user(name)

        if name in self._all_buttons:
            self._all_buttons[name].set_selected(True)

        has = profile_exists(name)
        self.btn_restore.config(state="normal" if has else "disabled")
        self.btn_save.config(state="normal")
        self.btn_delete.config(state="normal" if has else "disabled")

        if has:
            self._set_status(f"Profile found for {name}. Ready to restore.",
                             CLR_STATUS_OK)
            self.status_dot.config(fg=CLR_STATUS_OK)
        else:
            self._set_status(
                f"No saved layout for {name} yet. "
                "Arrange your windows, then press Save.",
                CLR_STATUS_WARN
            )
            self.status_dot.config(fg=CLR_STATUS_WARN)

        self._draw_layout_preview(self._selected_user)

    def _restore_last_user(self):
        """Pre-select last-used name and switch to the correct tab."""
        last = get_last_user()
        if not last or last not in self._all_buttons:
            return

        crews_data = load_users()
        for tab_label, crew_letters in TAB_CREWS:
            for crew_letter in crew_letters:
                if last in crews_data.get(crew_letter, []):
                    tab_idx = self._tab_indices.get(tab_label)
                    if tab_idx is not None:
                        self.notebook.select(tab_idx)
                    break

        self._apply_selection(last)

    def _handle_restore_step(self, title, status):
        """Receive live restore progress from restore_layout and redraw preview."""
        if status == "init":
            self._current_loading_status = {}
        elif title:
            self._current_loading_status[title] = status

        self._draw_layout_preview(self._selected_user, self._current_loading_status)
        try:
            self.root.update_idletasks()
            self.root.update()
        except Exception:
            pass

    def _draw_startup_preview(self):
        """Draw the saved layout preview after startup UI geometry has settled."""
        if not self._selected_user:
            return

        self._current_loading_status = {}
        self._draw_layout_preview(self._selected_user)

    # ── Event handlers ───────────────────────────────────────────────────────

    def _on_save(self):
        if not self._selected_user:
            return

        if profile_exists(self._selected_user):
            confirm = messagebox.askyesno(
                "Overwrite Layout",
                f"A layout already exists for {self._selected_user}.\n\nOverwrite it?"
            )
            if not confirm:
                return

        self._set_status("Saving...", CLR_TEXT_MUTED)
        self.root.update()
        ok, msg = save_layout(self._selected_user)
        colour = CLR_STATUS_OK if ok else CLR_STATUS_ERR
        self._set_status(msg, colour)
        self.status_dot.config(fg=colour)
        if self._selected_user in self._all_buttons:
            self._all_buttons[self._selected_user].refresh()
        self._populate_user_list()
        self._apply_selection(self._selected_user)
        self._draw_layout_preview(self._selected_user)

    def _on_restore(self):
        if not self._selected_user:
            return
        if not profile_exists(self._selected_user):
            self._set_status(
                f"No profile for {self._selected_user}. Save one first.",
                CLR_STATUS_ERR
            )
            return
        self._current_loading_status = {}
        self._draw_layout_preview(self._selected_user)
        self.btn_restore.config(state="disabled")
        self.btn_save.config(state="disabled")
        self.btn_delete.config(state="disabled")
        self._countdown(RESTORE_DELAY_SECS)

    def _on_delete(self):
        if not self._selected_user:
            return
        confirmed = tk.messagebox.askyesno(
            title="Delete layout?",
            message=(
                f"Delete the saved layout for {self._selected_user}?\n\n"
                "They will need to save a new one before they can restore."
            ),
            icon="warning"
        )
        if not confirmed:
            return
        ok, msg = delete_profile(self._selected_user)
        colour = CLR_STATUS_OK if ok else CLR_STATUS_ERR
        self._set_status(msg, colour)
        self.status_dot.config(fg=colour)
        if self._selected_user in self._all_buttons:
            self._all_buttons[self._selected_user].refresh()
        self._populate_user_list()
        self._apply_selection(self._selected_user)
        self._draw_layout_preview(self._selected_user)

    def _countdown(self, remaining):
        if remaining > 0:
            self._set_status(
                f"Restoring layout for {self._selected_user} in {remaining}s...",
                CLR_TEXT_MUTED
            )
            self.root.after(1000, lambda: self._countdown(remaining - 1))
        else:
            self._set_status("Moving windows...", CLR_TEXT_MUTED)
            self.root.update()
            ok, msg = restore_layout(
                self._selected_user,
                delay_secs=0,
                step_callback=self._handle_restore_step
            )
            colour = CLR_STATUS_OK if ok else CLR_STATUS_ERR
            self._set_status(msg, colour)
            self.status_dot.config(fg=colour)
            self.btn_restore.config(state="normal")
            self.btn_save.config(state="normal")
            self.btn_delete.config(
                state="normal" if profile_exists(self._selected_user) else "disabled"
            )

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _set_status(self, msg, colour=None):
        self.status_var.set(msg)
        if colour:
            self.status_label.config(fg=colour)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    root = tk.Tk()
    app = LayoutApp(root)
    root.mainloop()