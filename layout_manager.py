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
import queue
import re
import shutil
import threading
import time
from collections import defaultdict
from datetime import datetime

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

VERSION = "4.5"

# Preset slots available per controller.
# "Layout 1" maps to the legacy layout_{username}_{scale}.json filename for full backwards compatibility.
DEFAULT_PRESET = "Layout 1"
PRESET_SLOTS = ["Layout 1", "Layout 2", "Layout 3"]
LEGACY_PRESET_ALIASES = {
    "primary": "Layout 1",
    "alt": "Layout 2",
    "investigation": "Layout 3",
    "1": "Layout 1",
    "2": "Layout 2",
    "3": "Layout 3",
}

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
CLR_ACCENT             = "#534AB7"   # purple - selected name / active preset
CLR_BTN_RESTORE        = "#E1F5EE"   # teal tint
CLR_BTN_RESTORE_ACTIVE = "#9FE1CB"
CLR_BTN_SAVE           = "#FAEEDA"   # amber tint
CLR_BTN_SAVE_ACTIVE    = "#FAC775"
CLR_BTN_CANCEL         = "#F8E6E2"   # soft red - abort active restore
CLR_BTN_CANCEL_ACTIVE  = "#F2C9C1"
CLR_BTN_RETRY          = "#FFF0D6"   # warm amber - retry failed modules
CLR_BTN_RETRY_ACTIVE   = "#FAC775"
CLR_BTN_SUBTLE         = "#F1EFEA"   # soft neutral pill
CLR_BTN_SUBTLE_ACTIVE  = "#E4E1D8"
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

# Tolerance (px) for Windows invisible DWM resize borders when checking monitor bounds.
MONITOR_BOUNDS_TOLERANCE_PX = 24

# Virtual-key code for global Esc abort via GetAsyncKeyState.
VK_ESCAPE = 0x1B

# Close loose CMS-owned module windows before restoring a profile (default for UI checkbox).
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


INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*]')


def validate_controller_name(name):
    """Validate controller display name so it maps safely to profile filenames."""
    cleaned = (name or "").strip()
    if not cleaned:
        return False, "Please enter a name."
    if "__" in cleaned:
        return False, "Names cannot contain double underscores ('__')."
    if INVALID_FILENAME_CHARS_RE.search(cleaned):
        return False, 'Names cannot contain characters: < > : " / \\ | ? *'
    return True, cleaned


def add_user_record(name, crew):
    """Adds a user to users.json. Returns (ok, message)."""
    ok_name, name_or_err = validate_controller_name(name)
    if not ok_name:
        return False, name_or_err
    name = name_or_err
    crew = (crew or "").strip().upper()

    if crew not in {"A", "B", "C", "D"}:
        return False, "Please choose Crew A, B, C, or D."

    users = load_users_raw()
    if any(u["name"].casefold() == name.casefold() for u in users):
        return False, f"{name} already exists."

    users.append({"name": name, "crew": crew})
    save_users_raw(users)
    return True, f"Added {name} to Crew {crew}."


def update_user_record(old_name, new_name, new_crew):
    """
    Rename a controller and/or move them to a different crew in users.json.
    Automatically renames matching layout_{username}_{scale}.json, preset, and .bak files.
    Returns (ok, message).
    """
    old_name = (old_name or "").strip()
    ok_name, name_or_err = validate_controller_name(new_name)
    if not ok_name:
        return False, name_or_err
    new_name = name_or_err
    new_crew = (new_crew or "").strip().upper()

    if new_crew not in {"A", "B", "C", "D"}:
        return False, "Please choose Crew A, B, C, or D."

    users = load_users_raw()
    target_idx = None
    for idx, user in enumerate(users):
        if user["name"].casefold() == old_name.casefold():
            target_idx = idx
            break

    if target_idx is None:
        return False, f"Could not find {old_name}."

    actual_old_name = users[target_idx]["name"]
    old_crew = users[target_idx]["crew"]

    # Disallow colliding with any OTHER existing controller
    for idx, user in enumerate(users):
        if idx != target_idx and user["name"].casefold() == new_name.casefold():
            return False, f"{new_name} already exists."

    if actual_old_name == new_name and old_crew == new_crew:
        return True, f"No changes made to {actual_old_name}."

    renamed_count = 0
    rename_warnings = []
    if actual_old_name != new_name:
        renamed_count, rename_warnings = rename_user_profile_files(actual_old_name, new_name)

    users[target_idx]["name"] = new_name
    users[target_idx]["crew"] = new_crew
    save_users_raw(users)

    # Keep last_user state aligned if the renamed controller was active
    last_user = get_last_user()
    if last_user and last_user.casefold() == actual_old_name.casefold():
        set_last_user(new_name)

    parts = []
    if actual_old_name != new_name:
        parts.append(f"Renamed {actual_old_name} to {new_name}")
    else:
        parts.append(f"Updated {new_name}")
    if old_crew != new_crew:
        parts.append(f"moved to Crew {new_crew}")
    msg = ", ".join(parts) + "."
    if renamed_count:
        msg += f" Renamed {renamed_count} layout file(s)."
    if rename_warnings:
        msg += " Warnings: " + "; ".join(rename_warnings)
    return True, msg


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


def is_opener_skipped(opener_value):
    """Return True if a module_openers entry is missing, empty, or marked SKIPPED."""
    if not opener_value:
        return True
    if isinstance(opener_value, str):
        return opener_value.strip().upper() == "SKIPPED" or not opener_value.strip()
    if isinstance(opener_value, list):
        if len(opener_value) == 0:
            return True
        if any(isinstance(step, str) and step.strip().upper() == "SKIPPED" for step in opener_value):
            return True
        return False
    return True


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


def normalize_preset(preset=None):
    """Return canonical preset name, defaulting to Layout 1."""
    raw = (preset or "").strip()
    if not raw or raw.casefold() == DEFAULT_PRESET.casefold():
        return DEFAULT_PRESET
    alias = LEGACY_PRESET_ALIASES.get(raw.casefold())
    if alias:
        return alias
    for slot in PRESET_SLOTS:
        if slot.casefold() == raw.casefold():
            return slot
    return raw


def sanitize_filename_part(value):
    cleaned = INVALID_FILENAME_CHARS_RE.sub("_", (value or "").strip())
    return cleaned.replace("__", "_")


def profile_path(username, scale=None, preset=None):
    """
    Path to a user's scale-specific layout profile.
    Layout 1 uses layout_{username}_{scale}.json for backward compatibility.
    Additional presets use layout_{username}__{preset}_{scale}.json.
    """
    os.makedirs(PROFILES_DIR, exist_ok=True)
    scale_str = str(scale) if scale is not None else active_scale_tag()
    preset_norm = normalize_preset(preset)
    if preset_norm == DEFAULT_PRESET:
        return os.path.join(PROFILES_DIR, f"layout_{username}_{scale_str}.json")
    safe_preset = sanitize_filename_part(preset_norm)
    return os.path.join(PROFILES_DIR, f"layout_{username}__{safe_preset}_{scale_str}.json")


def backup_path(username, scale=None, preset=None):
    """Path to the .bak backup created before overwriting a layout profile."""
    return profile_path(username, scale=scale, preset=preset) + ".bak"


def profile_exists(username, scale=None, preset=None):
    """Return True if a profile exists for the given user, preset, and scale."""
    return os.path.exists(profile_path(username, scale=scale, preset=preset))


def backup_exists(username, scale=None, preset=None):
    """Return True if an undo .bak backup exists for the given user, preset, and scale."""
    return os.path.exists(backup_path(username, scale=scale, preset=preset))


def saved_presets_for_user(username, scale=None):
    """Return list of preset names saved for a user at the specified (or active) scale."""
    scale_str = str(scale) if scale is not None else active_scale_tag()
    saved = []
    for preset in PRESET_SLOTS:
        if profile_exists(username, scale=scale_str, preset=preset):
            saved.append(preset)
    # Include any extra custom preset files found on disk
    for item in list_user_profile_files(username):
        if item["is_backup"] or item["scale"] != scale_str:
            continue
        p = normalize_preset(item["preset"])
        if p not in saved:
            saved.append(p)
    return saved


def user_has_any_profile(username, scale=None):
    """Return True if the user has at least one saved preset at the current scale."""
    return bool(saved_presets_for_user(username, scale=scale))


def list_user_profile_files(username):
    """
    Find all layout profile files (and .bak files) belonging to a user across all scales and presets.
    Uses exact regex anchoring so e.g. 'Dan' never matches 'Dan two'.
    """
    if not username or not os.path.isdir(PROFILES_DIR):
        return []

    pattern = re.compile(
        r"^layout_" + re.escape(username) + r"(?:__(?P<preset>.+?))?_(?P<scale>\d+)\.json(?P<bak>\.bak)?$",
        re.IGNORECASE,
    )
    matches = []
    try:
        entries = os.listdir(PROFILES_DIR)
    except Exception:
        return []

    for fname in entries:
        m = pattern.match(fname)
        if not m:
            continue
        preset = normalize_preset(m.group("preset"))
        matches.append({
            "filename": fname,
            "path": os.path.join(PROFILES_DIR, fname),
            "preset": preset,
            "scale": m.group("scale"),
            "is_backup": bool(m.group("bak")),
        })
    return matches


def rename_user_profile_files(old_name, new_name):
    """
    Rename all scale/preset/backup profile files from old_name to new_name.
    Safely handles Windows case-only renames via a temporary filename.
    Returns (renamed_count, warnings_list).
    """
    files = list_user_profile_files(old_name)
    renamed = 0
    warnings = []

    for item in files:
        src = item["path"]
        dst = profile_path(new_name, scale=item["scale"], preset=item["preset"])
        if item["is_backup"]:
            dst += ".bak"

        if src == dst:
            continue

        try:
            if src.casefold() == dst.casefold():
                # Case-only rename on Windows requires an intermediate path
                tmp = src + ".renametmp"
                os.replace(src, tmp)
                os.replace(tmp, dst)
                renamed += 1
            elif os.path.exists(dst):
                warnings.append(f"Skipped {item['filename']} (destination already exists)")
            else:
                os.replace(src, dst)
                renamed += 1
        except Exception as e:
            warnings.append(f"Could not rename {item['filename']}: {e}")

    return renamed, warnings


def delete_all_user_profiles(username):
    """Delete all saved layout files (all presets, scales, and .bak) for a controller."""
    files = list_user_profile_files(username)
    deleted = 0
    errors = []
    for item in files:
        try:
            if os.path.exists(item["path"]):
                os.remove(item["path"])
                deleted += 1
        except Exception as e:
            errors.append(f"{item['filename']}: {e}")
    return deleted, errors


def create_profile_backup(ppath):
    """Copy an existing profile JSON file to <path>.bak before overwriting."""
    if not ppath or not os.path.exists(ppath):
        return False
    try:
        shutil.copy2(ppath, ppath + ".bak")
        return True
    except Exception:
        return False


def list_all_saved_layouts(scale=None, exclude=None):
    """
    Return a sorted list of all saved layouts for the active (or specified) scale.
    exclude: optional (username, preset) tuple to omit from results.
    """
    scale_str = str(scale) if scale is not None else active_scale_tag()
    excl_user = exclude[0].casefold() if exclude and exclude[0] else None
    excl_preset = normalize_preset(exclude[1]).casefold() if exclude and len(exclude) > 1 else None

    results = []
    for user in load_users_raw():
        uname = user["name"]
        crew = user["crew"]
        for preset in saved_presets_for_user(uname, scale=scale_str):
            if excl_user and uname.casefold() == excl_user and preset.casefold() == excl_preset:
                continue
            ppath = profile_path(uname, scale=scale_str, preset=preset)
            if not os.path.exists(ppath):
                continue
            win_count = 0
            try:
                with open(ppath, "r") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    win_count = len(data)
            except Exception:
                win_count = 0
            try:
                mtime = os.path.getmtime(ppath)
            except Exception:
                mtime = 0
            results.append({
                "username": uname,
                "crew": crew,
                "preset": preset,
                "path": ppath,
                "window_count": win_count,
                "mtime": mtime,
            })

    preset_order = {p: i for i, p in enumerate(PRESET_SLOTS)}
    results.sort(key=lambda r: (r["crew"], r["username"].casefold(), preset_order.get(r["preset"], 99), r["preset"].casefold()))
    return results


def clone_layout(src_user, src_preset, dst_user, dst_preset, scale=None):
    """
    Duplicate a saved layout JSON from (src_user, src_preset) to (dst_user, dst_preset).
    Automatically creates a .bak backup if the destination already exists.
    """
    scale_str = str(scale) if scale is not None else active_scale_tag()
    src_preset = normalize_preset(src_preset)
    dst_preset = normalize_preset(dst_preset)
    src_path = profile_path(src_user, scale=scale_str, preset=src_preset)
    dst_path = profile_path(dst_user, scale=scale_str, preset=dst_preset)

    if not os.path.exists(src_path):
        return False, f"Source layout ({src_user} · {src_preset}) was not found."

    try:
        with open(src_path, "r") as f:
            layout = json.load(f)
        if not isinstance(layout, dict) or not layout:
            return False, "Source layout file is empty or invalid."
    except Exception as e:
        return False, f"Could not read source layout: {e}"

    backed_up = create_profile_backup(dst_path)
    try:
        shutil.copy2(src_path, dst_path)
    except Exception as e:
        return False, f"Could not copy layout: {e}"

    msg = f"Copied {len(layout)} window(s) from {src_user} ({src_preset}) to {dst_user} ({dst_preset}) at {scale_str}% scale."
    if backed_up:
        msg += "\nPrevious layout backed up (.bak) — use Undo Save to revert."
    return True, msg


def undo_last_save(username, preset=None, scale=None):
    """Restore the .bak backup created before the last save/overwrite for this profile."""
    scale_str = str(scale) if scale is not None else active_scale_tag()
    preset_norm = normalize_preset(preset)
    ppath = profile_path(username, scale=scale_str, preset=preset_norm)
    bak = backup_path(username, scale=scale_str, preset=preset_norm)

    if not os.path.exists(bak):
        return False, f"No backup available to undo for {username} ({preset_norm})."

    try:
        with open(bak, "r") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not data:
            return False, "Backup file is empty or corrupted."
    except Exception as e:
        return False, f"Backup file could not be read: {e}"

    try:
        shutil.copy2(bak, ppath)
        os.remove(bak)
    except Exception as e:
        return False, f"Could not restore backup: {e}"

    return True, f"Restored previous layout ({len(data)} window(s)) for {username} ({preset_norm}) from backup."


def format_profile_label(username, preset=None):
    preset_norm = normalize_preset(preset)
    return f"{username} · {preset_norm}"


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


def get_last_preset():
    return normalize_preset(load_state().get("last_preset", DEFAULT_PRESET))


def set_last_preset(preset):
    state = load_state()
    state["last_preset"] = normalize_preset(preset)
    save_state(state)


def get_close_extra_pref():
    state = load_state()
    val = state.get("close_extra_windows")
    if isinstance(val, bool):
        return val
    return bool(CLOSE_EXTRA_CMS_PID_WINDOWS_BEFORE_RESTORE)


def set_close_extra_pref(enabled):
    state = load_state()
    state["close_extra_windows"] = bool(enabled)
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


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


def get_monitor_rects():
    """
    Return a list of dicts {"monitor": (x, y, w, h), "work": (x, y, w, h)}
    for all currently connected monitors, falling back to get_virtual_screen_rect().
    """
    monitors = []
    try:
        user32 = ctypes.windll.user32
        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(_RECT),
            ctypes.c_ssize_t,
        )

        def _enum_cb(hmonitor, _hdc, _lprect, _lparam):
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if user32.GetMonitorInfoW(ctypes.c_void_p(hmonitor), ctypes.byref(info)):
                m = info.rcMonitor
                w = info.rcWork
                monitors.append({
                    "monitor": (
                        int(m.left),
                        int(m.top),
                        max(1, int(m.right - m.left)),
                        max(1, int(m.bottom - m.top)),
                    ),
                    "work": (
                        int(w.left),
                        int(w.top),
                        max(1, int(w.right - w.left)),
                        max(1, int(w.bottom - w.top)),
                    ),
                })
            return 1

        user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_enum_cb), 0)
    except Exception:
        monitors = []

    if not monitors:
        vx, vy, vw, vh = get_virtual_screen_rect()
        if vw > 0 and vh > 0:
            monitors.append({"monitor": (vx, vy, vw, vh), "work": (vx, vy, vw, vh)})
    return monitors


def _titlebar_visible_on_monitors(x, y, w, h, monitors):
    """Return True if a usable strip of the window's title bar intersects at least one monitor."""
    if not monitors:
        return True
    need_w = min(max(1, w), 80)
    need_h = min(max(1, h), 24)
    bar_h = min(max(1, h), 40)
    for entry in monitors:
        mx, my, mw, mh = entry["monitor"]
        ox = max(0, min(x + w, mx + mw) - max(x, mx))
        oy = max(0, min(y + bar_h, my + mh) - max(y, my))
        if ox >= need_w and oy >= need_h:
            return True
    return False


def check_and_clamp_coords(coords, virtual_rect=None, monitor_rects=None, tolerance=MONITOR_BOUNDS_TOLERANCE_PX):
    """
    Validate saved coordinates against current virtual screen and connected monitors.
    Returns (adjusted_coords, was_out_of_bounds, reason_str).
    Accounts for Windows DWM invisible borders via `tolerance`.
    """
    try:
        x = int(coords["x"])
        y = int(coords["y"])
        w = max(1, int(coords["w"]))
        h = max(1, int(coords["h"]))
    except Exception:
        return dict(coords), False, ""

    vx, vy, vw, vh = virtual_rect if virtual_rect is not None else get_virtual_screen_rect()
    if vw <= 0 or vh <= 0:
        return {"x": x, "y": y, "w": w, "h": h}, False, ""

    monitors = monitor_rects if monitor_rects is not None else get_monitor_rects()

    too_wide = w > vw + (tolerance * 2)
    too_tall = h > vh + (tolerance * 2)
    out_left = x < vx - tolerance
    out_top = y < vy - tolerance
    out_right = (x + w) > (vx + vw + tolerance)
    out_bottom = (y + h) > (vy + vh + tolerance)
    bar_visible = _titlebar_visible_on_monitors(x, y, w, h, monitors)

    reasons = []
    if too_wide or too_tall:
        reasons.append("larger than current desktop")
    if out_left or out_right or out_top or out_bottom:
        reasons.append("outside virtual screen")
    elif not bar_visible:
        reasons.append("title bar off visible monitors")

    if not reasons:
        return {"x": x, "y": y, "w": w, "h": h}, False, ""

    # Clamp into virtual screen first
    cw = min(w, vw)
    ch = min(h, vh)
    cx = max(vx, min(x, vx + vw - cw))
    cy = max(vy, min(y, vy + vh - ch))

    # If the title bar still lands in a dead zone between mismatched monitors, snap to nearest monitor work area
    if monitors and not _titlebar_visible_on_monitors(cx, cy, cw, ch, monitors):
        orig_cx = x + w / 2.0
        orig_cy = y + h / 2.0

        def _monitor_dist(entry):
            mx, my, mw, mh = entry["monitor"]
            return abs((mx + mw / 2.0) - orig_cx) + abs((my + mh / 2.0) - orig_cy)

        nearest = min(monitors, key=_monitor_dist)
        wx, wy, ww, wh = nearest["work"]
        cw = min(w, ww)
        ch = min(h, wh)
        cx = max(wx, min(x, wx + ww - cw))
        cy = max(wy, min(y, wy + wh - ch))

    return {"x": int(cx), "y": int(cy), "w": int(cw), "h": int(ch)}, True, "; ".join(reasons)


def find_out_of_bounds_windows(layout, only_titles=None):
    """
    Inspect a saved layout dict against current monitor bounds.
    Returns list of dicts: [{"title", "original", "clamped", "reason"}].
    """
    if not isinstance(layout, dict) or not layout:
        return []
    only_set = set(only_titles) if only_titles is not None else None
    vrect = get_virtual_screen_rect()
    mrects = get_monitor_rects()
    issues = []
    for title, coords in layout.items():
        if only_set is not None and title not in only_set:
            continue
        if not isinstance(coords, dict):
            continue
        clamped, out, reason = check_and_clamp_coords(coords, virtual_rect=vrect, monitor_rects=mrects)
        if out:
            issues.append({
                "title": title,
                "original": coords,
                "clamped": clamped,
                "reason": reason,
            })
    return issues


class RestoreCancelledError(Exception):
    """Raised when the operator cancels an active restore via Esc or the Cancel button."""


def is_vk_pressed(vk_code):
    """Return True if a Windows virtual key is currently held down."""
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(int(vk_code)) & 0x8000)
    except Exception:
        return False


def flush_vk_state(vk_code):
    """Clear any prior latched GetAsyncKeyState bit before monitoring a hotkey."""
    try:
        ctypes.windll.user32.GetAsyncKeyState(int(vk_code))
    except Exception:
        pass


def check_cancelled(cancel_event=None, check_escape=False):
    """Raise RestoreCancelledError if cancel_event is set or Esc is pressed."""
    if cancel_event is not None and cancel_event.is_set():
        raise RestoreCancelledError("Restore cancelled.")
    if check_escape and is_vk_pressed(VK_ESCAPE):
        if cancel_event is not None:
            cancel_event.set()
        raise RestoreCancelledError("Restore cancelled (Esc).")


def sleep_interruptible(seconds, cancel_event=None, check_escape=True):
    """Sleep in short slices so Esc / Cancel aborts promptly."""
    if seconds <= 0:
        check_cancelled(cancel_event, check_escape=check_escape)
        return
    end_time = time.time() + seconds
    while True:
        check_cancelled(cancel_event, check_escape=check_escape)
        remaining = end_time - time.time()
        if remaining <= 0:
            break
        time.sleep(min(0.03, remaining))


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


def wait_for_window(title_contains, timeout=MODULE_OPEN_TIMEOUT_SECS, poll_interval=0.05, cancel_event=None):
    """Wait for a module window using fast polling instead of fixed sleeps."""
    end_time = time.time() + timeout
    while time.time() < end_time:
        check_cancelled(cancel_event, check_escape=cancel_event is not None)
        win = find_module_window(title_contains)
        if win:
            return win
        sleep_interruptible(poll_interval, cancel_event=cancel_event, check_escape=cancel_event is not None)
    return None


def early_find_opened_module_window(module_title, cancel_event=None):
    """
    Briefly check whether a module has appeared during an opener sequence.
    """
    if module_title == "Fast Access(Map Forms)":
        end_time = time.time() + EARLY_OPEN_CHECK_TIMEOUT_SECS
        while time.time() < end_time:
            check_cancelled(cancel_event, check_escape=cancel_event is not None)
            win = find_fast_access_map_forms_window()
            if win:
                return win
            sleep_interruptible(
                EARLY_OPEN_CHECK_POLL_SECS,
                cancel_event=cancel_event,
                check_escape=cancel_event is not None,
            )
        return None

    return wait_for_window(
        module_title,
        timeout=EARLY_OPEN_CHECK_TIMEOUT_SECS,
        poll_interval=EARLY_OPEN_CHECK_POLL_SECS,
        cancel_event=cancel_event,
    )


def activate_window(win, cancel_event=None):
    check_cancelled(cancel_event, check_escape=cancel_event is not None)
    try:
        if win.isMinimized:
            win.restore()
        win.activate()
        sleep_interruptible(0.1, cancel_event=cancel_event, check_escape=cancel_event is not None)
    except RestoreCancelledError:
        raise
    except Exception:
        pass


def move_window_to_layout(win, coords, timeout=1.6, clamp_to_bounds=False, cancel_event=None):
    """
    Move/resize a window, then poll until Windows confirms the new position.
    When clamp_to_bounds is True, coordinates outside visible monitors are clamped before SetWindowPos.
    """
    check_cancelled(cancel_event, check_escape=cancel_event is not None)
    last_error = None
    effective_coords = coords
    if clamp_to_bounds:
        effective_coords, _, _ = check_and_clamp_coords(coords)

    target_x = int(effective_coords["x"])
    target_y = int(effective_coords["y"])
    target_w = int(effective_coords["w"])
    target_h = int(effective_coords["h"])

    for attempt in range(WINDOW_MOVE_RETRY_COUNT):
        check_cancelled(cancel_event, check_escape=cancel_event is not None)
        try:
            if win.isMinimized or win.isMaximized:
                win.restore()
                sleep_interruptible(0.15, cancel_event=cancel_event, check_escape=cancel_event is not None)

            activate_window(win, cancel_event=cancel_event)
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
                check_cancelled(cancel_event, check_escape=cancel_event is not None)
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
                sleep_interruptible(0.05, cancel_event=cancel_event, check_escape=cancel_event is not None)

        except RestoreCancelledError:
            raise
        except Exception as e:
            last_error = e
            sleep_interruptible(0.12, cancel_event=cancel_event, check_escape=cancel_event is not None)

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


def click_cms_relative(cms_win, label, rel_x, rel_y, cancel_event=None):
    check_cancelled(cancel_event, check_escape=cancel_event is not None)
    screen_x, screen_y = resolve_window_relative_point(cms_win, rel_x, rel_y)
    pyautogui.click(screen_x, screen_y)
    sleep_interruptible(MENU_CLICK_DELAY_SECS, cancel_event=cancel_event, check_escape=cancel_event is not None)


def drag_cms_relative(cms_win, start_coords, end_coords, cancel_event=None):
    """Drag from one CMS-relative point to another. Used by Mine Map detaching."""
    check_cancelled(cancel_event, check_escape=cancel_event is not None)
    start_x, start_y = resolve_window_relative_point(cms_win, start_coords[0], start_coords[1])
    end_x, end_y = resolve_window_relative_point(cms_win, end_coords[0], end_coords[1])

    factor = MINE_MAP_DRAG_SPEED_FACTOR
    pyautogui.moveTo(start_x, start_y, duration=0.2 * factor)
    check_cancelled(cancel_event, check_escape=cancel_event is not None)
    pyautogui.mouseDown(button="left")
    try:
        sleep_interruptible(0.2 * factor, cancel_event=cancel_event, check_escape=cancel_event is not None)
        pyautogui.moveTo(end_x, end_y, duration=0.6 * factor)
        sleep_interruptible(0.2 * factor, cancel_event=cancel_event, check_escape=cancel_event is not None)
    finally:
        try:
            pyautogui.mouseUp(button="left")
        except Exception:
            pass
    sleep_interruptible(0.5 * factor, cancel_event=cancel_event, check_escape=cancel_event is not None)


def drag_new_blank_window(cms_win, start_coords, end_coords, timeout=MODULE_OPEN_TIMEOUT_SECS, cancel_event=None):
    """Drag-detach Mine Map and capture the new blank CMS-owned window."""
    check_cancelled(cancel_event, check_escape=cancel_event is not None)
    cms_pid = get_window_pid(get_hwnd(cms_win))
    before_handles = get_blank_window_handles(target_pid=cms_pid)

    drag_cms_relative(cms_win, start_coords, end_coords, cancel_event=cancel_event)

    end_time = time.time() + timeout
    while time.time() < end_time:
        check_cancelled(cancel_event, check_escape=cancel_event is not None)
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
        sleep_interruptible(0.05, cancel_event=cancel_event, check_escape=cancel_event is not None)
    return find_blank_mine_map_window()


def ensure_mine_map_window(cancel_event=None):
    """Return the detached blank-title Mine Map window, opening it if required."""
    check_cancelled(cancel_event, check_escape=cancel_event is not None)
    mine_map = find_blank_mine_map_window()
    if mine_map:
        return True, mine_map, "Mine Map already open."

    ok, msg = open_module_window("Mine Map", cancel_event=cancel_event)
    if not ok:
        return False, None, msg

    mine_map = find_blank_mine_map_window()
    if not mine_map:
        return False, None, "Mine Map opener ran but blank Mine Map window was not found."

    return True, mine_map, "Mine Map opened."


def click_mine_map_relative(label, rel_x, rel_y, cancel_event=None):
    """Click inside the detached Mine Map window using Mine Map toolbar-aware coordinate rules."""
    check_cancelled(cancel_event, check_escape=cancel_event is not None)
    ok, mine_map, msg = ensure_mine_map_window(cancel_event=cancel_event)
    if not ok:
        return False, msg

    screen_x, screen_y = resolve_window_relative_point(
        mine_map,
        rel_x,
        rel_y,
        right_anchor_width=globals().get("MINE_MAP_TOOLBAR_MAX_WIDTH", 1700)
    )

    pyautogui.click(screen_x, screen_y)
    sleep_interruptible(MENU_CLICK_DELAY_SECS, cancel_event=cancel_event, check_escape=cancel_event is not None)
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


def open_module_window(module_title, saved_coords=None, clamp_to_bounds=False, cancel_event=None):
    """Open configured CMS module."""
    check_cancelled(cancel_event, check_escape=cancel_event is not None)

    if module_title == "Mine Map":
        existing = find_module_window(module_title, preferred_coords=saved_coords)
        if existing:
            if saved_coords:
                move_window_to_layout(
                    existing,
                    saved_coords,
                    clamp_to_bounds=clamp_to_bounds,
                    cancel_event=cancel_event,
                )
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
            move_window_to_layout(
                existing,
                saved_coords,
                clamp_to_bounds=clamp_to_bounds,
                cancel_event=cancel_event,
            )
        return True, f"{module_title} already open."

    opener_steps = load_module_openers().get(module_title)
    if is_opener_skipped(opener_steps):
        return False, f"No opener configured (or marked SKIPPED) for {module_title} in {os.path.basename(active_windows_file())}."

    cms_win = find_window(get_cms_window_title())
    if not cms_win:
        return False, f"Could not find {get_cms_window_title()}."

    activate_window(cms_win, cancel_event=cancel_event)
    opened_win = None

    for step in opener_steps:
        check_cancelled(cancel_event, check_escape=cancel_event is not None)
        if not isinstance(step, (list, tuple)) or len(step) < 1:
            continue

        action = step[0]

        if action == "require_mine_map":
            ok, mine_map, msg = ensure_mine_map_window(cancel_event=cancel_event)
            if not ok:
                return False, msg
            continue

        if action == "drag_new_blank_window" and len(step) == 3:
            opened_win = drag_new_blank_window(cms_win, step[1], step[2], cancel_event=cancel_event)
            continue

        if action == "mine_map_click" and len(step) == 3:
            label = step[1]
            coords = step[2]
            if isinstance(coords, (list, tuple)) and len(coords) == 2:
                ok, msg = click_mine_map_relative(label, coords[0], coords[1], cancel_event=cancel_event)
                if not ok:
                    return False, msg
            continue

        if len(step) >= 2:
            coords = step[1]
            if isinstance(coords, (list, tuple)) and len(coords) == 2:
                click_cms_relative(cms_win, action, coords[0], coords[1], cancel_event=cancel_event)

                early_win = early_find_opened_module_window(module_title, cancel_event=cancel_event)
                if early_win:
                    opened_win = early_win
                    break

    if not opened_win:
        if module_title == "Fast Access(Map Forms)":
            end_time = time.time() + MODULE_OPEN_TIMEOUT_SECS
            while time.time() < end_time:
                check_cancelled(cancel_event, check_escape=cancel_event is not None)
                opened_win = find_fast_access_map_forms_window()
                if opened_win:
                    break
                sleep_interruptible(0.05, cancel_event=cancel_event, check_escape=cancel_event is not None)
        else:
            opened_win = wait_for_window(module_title, cancel_event=cancel_event)

    if not opened_win:
        return False, f"Clicked opener but {module_title} did not appear."

    if saved_coords:
        move_window_to_layout(
            opened_win,
            saved_coords,
            clamp_to_bounds=clamp_to_bounds,
            cancel_event=cancel_event,
        )

    return True, f"Opened {module_title}."


# ── Core logic ───────────────────────────────────────────────────────────────

def save_layout(username, preset=None):
    """
    Capture current window positions and write to the user's scale/preset-specific profile.
    Automatically creates a .bak copy of any existing profile before overwriting.
    """
    preset_norm = normalize_preset(preset)
    targets = load_target_windows()
    if not targets:
        return False, f"{os.path.basename(active_windows_file())} is missing or empty."

    layout = {}
    missing = []

    previous_layout = {}
    ppath = profile_path(username, preset=preset_norm)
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

    backed_up = create_profile_backup(ppath)

    with open(ppath, "w") as f:
        json.dump(layout, f, indent=4)

    msg = f"Saved {len(layout)} window(s) for {format_profile_label(username, preset_norm)} ({active_scale_tag()}%)."
    msg += f"\nProfile: {os.path.basename(ppath)}  •  Config: {os.path.basename(active_windows_file())}"
    if backed_up:
        msg += "  •  Backup (.bak) saved"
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


def close_extra_cms_pid_windows_before_restore(layout, enabled=None, cancel_event=None):
    """
    Close CMS-PID top-level windows that are not part of the selected layout.
    """
    global MINE_MAP_HWND

    should_close = CLOSE_EXTRA_CMS_PID_WINDOWS_BEFORE_RESTORE if enabled is None else bool(enabled)
    if not should_close:
        return []
    if not isinstance(layout, dict) or not layout:
        return []

    check_cancelled(cancel_event, check_escape=cancel_event is not None)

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
        check_cancelled(cancel_event, check_escape=cancel_event is not None)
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

            sleep_interruptible(
                CLOSE_EXTRA_WINDOW_SETTLE_SECS,
                cancel_event=cancel_event,
                check_escape=cancel_event is not None,
            )
        except RestoreCancelledError:
            raise
        except Exception:
            pass

    return closed


def restore_layout(
    username,
    delay_secs=RESTORE_DELAY_SECS,
    step_callback=None,
    preset=None,
    close_extra_windows=None,
    only_titles=None,
    clamp_to_bounds=False,
    cancel_event=None,
    result_info=None,
):
    """
    Read the user's scale/preset-specific profile and move/open windows into saved positions.
    Supports subset restore (only_titles), optional extra-window cleanup, monitor bounds clamping,
    and cooperative cancellation via cancel_event / Esc key.
    """
    preset_norm = normalize_preset(preset)

    def notify(title, status):
        if step_callback:
            try:
                step_callback(title, status)
            except Exception:
                pass

    ppath = profile_path(username, preset=preset_norm)
    if not os.path.exists(ppath):
        return False, f"No {active_scale_tag()}% saved layout for {format_profile_label(username, preset_norm)}. Save one first."

    with open(ppath, "r") as f:
        layout = json.load(f)

    if not isinstance(layout, dict) or not layout:
        return False, f"Saved layout for {format_profile_label(username, preset_norm)} is empty."

    only_set = set(only_titles) if only_titles is not None else None
    is_partial_request = only_set is not None

    moved = []
    opened = []
    failed_titles = []
    missing = []
    clamped = []
    closed_extra = []
    cancelled = False
    cancel_reason = ""

    def _populate_info():
        if isinstance(result_info, dict):
            result_info.update({
                "moved": list(moved),
                "opened": list(opened),
                "failed_titles": list(failed_titles),
                "failed_details": list(missing),
                "closed_extra": list(closed_extra),
                "clamped": list(clamped),
                "cancelled": cancelled,
                "profile_path": ppath,
            })

    try:
        if delay_secs > 0:
            sleep_interruptible(delay_secs, cancel_event=cancel_event, check_escape=cancel_event is not None)

        should_close_extra = (
            False
            if (is_partial_request and close_extra_windows is None)
            else close_extra_windows
        )
        closed_extra = close_extra_cms_pid_windows_before_restore(
            layout,
            enabled=should_close_extra,
            cancel_event=cancel_event,
        )

        if not is_partial_request:
            notify(None, "init")

        items = ordered_restore_items(layout)
        if only_set is not None:
            items = [(t, c) for t, c in items if t in only_set]

        if not items:
            _populate_info()
            return False, "No matching windows found in the selected profile."

        vrect = get_virtual_screen_rect() if clamp_to_bounds else None
        mrects = get_monitor_rects() if clamp_to_bounds else None

        for title, coords in items:
            check_cancelled(cancel_event, check_escape=cancel_event is not None)
            notify(title, "running")
            try:
                target_coords = coords
                if clamp_to_bounds:
                    adjusted, was_clamped, _ = check_and_clamp_coords(
                        coords,
                        virtual_rect=vrect,
                        monitor_rects=mrects,
                    )
                    target_coords = adjusted
                    if was_clamped:
                        clamped.append(title)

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
                    ok, msg = open_module_window(
                        title,
                        saved_coords=target_coords,
                        clamp_to_bounds=False,  # already clamped above if requested
                        cancel_event=cancel_event,
                    )
                    if ok:
                        opened.append(title)
                        moved.append(title)
                        notify(title, "done")
                    else:
                        failed_titles.append(title)
                        missing.append(f"{title} ({msg})")
                        notify(title, "failed")
                    continue

                moved_win = move_window_to_layout(
                    win,
                    target_coords,
                    clamp_to_bounds=False,
                    cancel_event=cancel_event,
                )

                if title == "Mine Map":
                    global MINE_MAP_HWND
                    MINE_MAP_HWND = get_hwnd(moved_win or win)

                moved.append(title)
                notify(title, "done")
            except (RestoreCancelledError, pyautogui.FailSafeException):
                raise
            except Exception as e:
                failed_titles.append(title)
                missing.append(f"{title} ({e})")
                notify(title, "failed")

    except RestoreCancelledError as e:
        cancelled = True
        cancel_reason = str(e) or "Restore cancelled."
    except pyautogui.FailSafeException:
        cancelled = True
        cancel_reason = "Restore aborted (mouse corner failsafe triggered)."

    _populate_info()

    if cancelled:
        summary = f"{cancel_reason} ({len(moved)} window(s) restored before stopping.)"
        if missing:
            summary += "\nFailed before cancel: " + ", ".join(missing)
        return False, summary

    if not moved:
        if missing:
            return False, "Could not restore window(s): " + "; ".join(missing)
        return False, "No windows were moved or opened. Check CMS is open and the correct scale config exists."

    if is_partial_request and len(items) == 1:
        single_title = items[0][0]
        msg = f"Restored '{single_title}' for {format_profile_label(username, preset_norm)} ({active_scale_tag()}%)."
    else:
        msg = f"Restored {len(moved)} window(s) for {format_profile_label(username, preset_norm)} ({active_scale_tag()}%)."
    msg += f"\nProfile: {os.path.basename(ppath)}  •  Config: {os.path.basename(active_windows_file())}"
    details = []
    if closed_extra:
        details.append("Closed extra: " + ", ".join(closed_extra))
    if clamped:
        details.append("Clamped: " + ", ".join(clamped))
    if opened:
        details.append("Opened: " + ", ".join(opened))
    if missing:
        details.append("Failed: " + ", ".join(missing))
    if details:
        msg += "\n" + "  |  ".join(details)
    return len(missing) == 0, msg


def delete_profile(username, preset=None):
    """Remove a user's saved layout file for the current display scale and preset."""
    preset_norm = normalize_preset(preset)
    ppath = profile_path(username, preset=preset_norm)
    if not os.path.exists(ppath):
        return False, f"No {active_scale_tag()}% profile found for {format_profile_label(username, preset_norm)}."
    try:
        os.remove(ppath)
        return True, f"{active_scale_tag()}% profile deleted for {format_profile_label(username, preset_norm)}."
    except Exception as e:
        return False, f"Could not delete profile: {e}"


# ── Name button widget ────────────────────────────────────────────────────────

class NameButton(tk.Button):
    """
    A single selectable name button inside a crew column.
    Green tint = at least one preset saved. Amber tint = no profile yet.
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
        """Update colour and label to reflect current profile state across presets."""
        saved_presets = saved_presets_for_user(self.name)
        has = bool(saved_presets)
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
        extra = f" ({len(saved_presets)})" if len(saved_presets) > 1 else ""
        self.config(
            text=f"{marker}  {self.name}{extra}",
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


# ── Floating Tooltip & Shared Preview Renderer ────────────────────────────────

class CanvasTooltip:
    """Lightweight floating tooltip for interactive layout preview rectangles."""

    def __init__(self, root):
        self.root = root
        self._win = None
        self._label = None
        self._last_text = None

    def show(self, text, x_root, y_root):
        if not text:
            self.hide()
            return
        try:
            if self._win is None or not self._win.winfo_exists():
                self._win = tk.Toplevel(self.root)
                self._win.withdraw()
                self._win.overrideredirect(True)
                try:
                    self._win.wm_attributes("-topmost", True)
                except Exception:
                    pass
                frame = tk.Frame(
                    self._win,
                    bg="#252725",
                    highlightbackground="#6C6A63",
                    highlightthickness=1,
                    bd=0,
                )
                frame.pack(fill="both", expand=True)
                self._label = tk.Label(
                    frame,
                    text=text,
                    font=("Segoe UI", 8),
                    bg="#252725",
                    fg="#F8F7F4",
                    justify="left",
                    padx=8,
                    pady=5,
                )
                self._label.pack()
                self._last_text = text
            elif text != self._last_text and self._label is not None:
                self._label.config(text=text)
                self._last_text = text

            self._win.update_idletasks()
            tw = self._win.winfo_reqwidth()
            th = self._win.winfo_reqheight()
            vx, vy, vw, vh = get_virtual_screen_rect()
            px = int(x_root) + 14
            py = int(y_root) + 16
            if vw > 0 and vh > 0:
                if px + tw > vx + vw - 8:
                    px = max(vx + 8, int(x_root) - tw - 12)
                if py + th > vy + vh - 8:
                    py = max(vy + 8, int(y_root) - th - 12)
            self._win.geometry(f"+{px}+{py}")
            self._win.deiconify()
        except Exception:
            pass

    def hide(self):
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.withdraw()
            except Exception:
                pass

    def destroy(self):
        if self._win is not None:
            try:
                if self._win.winfo_exists():
                    self._win.destroy()
            except Exception:
                pass
        self._win = None
        self._label = None
        self._last_text = None


def render_layout_preview_on_canvas(canvas, layout, highlight_statuses=None, check_bounds=True):
    """
    Draw an aspect-correct preview of a saved layout onto a Tkinter Canvas.
    Returns (drawn_rects, oob_titles) for interactive hover tooltips and single-window click restore.
    """
    canvas.delete("all")
    if not isinstance(layout, dict) or not layout:
        return [], []

    windows = []
    for title, coords in layout.items():
        try:
            x = int(coords["x"])
            y = int(coords["y"])
            w = max(1, int(coords["w"]))
            h = max(1, int(coords["h"]))
        except Exception:
            continue
        windows.append((title, x, y, w, h, coords))

    if not windows:
        return [], []

    min_x = min(x for _, x, _, _, _, _ in windows)
    min_y = min(y for _, _, y, _, _, _ in windows)
    max_x = max(x + w for _, x, _, w, _, _ in windows)
    max_y = max(y + h for _, _, y, _, h, _ in windows)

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

    canvas.create_rectangle(
        offset_x, offset_y, offset_x + draw_w, offset_y + draw_h,
        outline="#555555", width=1,
    )

    if bounds_w / bounds_h >= 3.0:
        mid_x = offset_x + draw_w / 2
        canvas.create_line(
            mid_x, offset_y, mid_x, offset_y + draw_h,
            fill="#3a3a3a", dash=(3, 3),
        )

    status_colours = {
        "running": "#FAC775",
        "done": "#0F9D75",
        "failed": "#D94A2B",
    }
    highlight_statuses = highlight_statuses or {}
    vrect = get_virtual_screen_rect() if check_bounds else None
    mrects = get_monitor_rects() if check_bounds else None

    drawn_rects = []
    oob_titles = []

    for title, x, y, w, h, raw_coords in windows:
        x1 = sx(x)
        y1 = sy(y)
        x2 = sx(x + w)
        y2 = sy(y + h)

        if x2 - x1 < 4:
            x2 = x1 + 4
        if y2 - y1 < 4:
            y2 = y1 + 4

        out_of_bounds = False
        bounds_reason = ""
        if check_bounds:
            _, out_of_bounds, bounds_reason = check_and_clamp_coords(
                raw_coords,
                virtual_rect=vrect,
                monitor_rects=mrects,
            )
            if out_of_bounds:
                oob_titles.append(title)

        status = highlight_statuses.get(title)
        if status in status_colours:
            colour = status_colours[status]
        elif title == "Control for Miners System":
            colour = "#4A90E2"
        elif title == "Mine Map":
            colour = "#E94E4E"
        else:
            colour = "#888888"

        if status == "running":
            outline = "#FFFFFF"
            width = 2
            dash = ()
        elif out_of_bounds and not status:
            outline = "#F59E0B"
            width = 2
            dash = (3, 2)
        else:
            outline = "#111111"
            width = 1
            dash = ()

        rect_kwargs = {"fill": colour, "outline": outline, "width": width}
        if dash:
            rect_kwargs["dash"] = dash
        rect_id = canvas.create_rectangle(int(x1), int(y1), int(x2), int(y2), **rect_kwargs)

        rect_w = x2 - x1
        rect_h = y2 - y1
        label = title[:12]
        if status == "running":
            label = "▶ " + label[:10]
        elif status == "done":
            label = "✓ " + label[:10]
        elif status == "failed":
            label = "! " + label[:10]
        elif out_of_bounds:
            label = "⚠ " + label[:10]

        if rect_w > 34 and rect_h > 14:
            canvas.create_text(
                int((x1 + x2) / 2),
                int((y1 + y2) / 2),
                text=label,
                fill="white",
                font=("Segoe UI", 6),
            )

        drawn_rects.append({
            "title": title,
            "coords": {"x": x, "y": y, "w": w, "h": h},
            "rect_id": rect_id,
            "x1": x1,
            "y1": y1,
            "x2": x2,
            "y2": y2,
            "outline": outline,
            "width": width,
            "out_of_bounds": out_of_bounds,
            "bounds_reason": bounds_reason,
            "status": status,
        })

    return drawn_rects, oob_titles


def center_dialog_on_parent(dialog, parent, width, height):
    """Place a Toplevel dialog neatly centered over its parent window."""
    try:
        parent.update_idletasks()
        px = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        vx, vy, vw, vh = get_virtual_screen_rect()
        if vw > 0 and vh > 0:
            px = max(vx + 10, min(px, vx + vw - width - 10))
            py = max(vy + 10, min(py, vy + vh - height - 10))
        dialog.geometry(f"{width}x{height}+{px}+{py}")
    except Exception:
        dialog.geometry(f"{width}x{height}")


# ── Modal Dialogs (Clone Layout & Edit/Move User) ────────────────────────────

class CloneLayoutDialog(tk.Toplevel):
    """Modal dialog to clone another controller's or preset's saved layout."""

    def __init__(self, parent, dst_user, dst_preset, on_cloned_cb):
        super().__init__(parent)
        self.parent = parent
        self.dst_user = dst_user
        self.dst_preset = normalize_preset(dst_preset)
        self.on_cloned_cb = on_cloned_cb
        self._items = list_all_saved_layouts(exclude=(dst_user, self.dst_preset))

        self.title("Copy Layout From...")
        self.configure(bg=CLR_BG)
        self.resizable(True, True)
        self.minsize(430, 410)
        self.transient(parent)
        self.grab_set()

        self._build_ui()
        center_dialog_on_parent(self, parent, 470, 460)
        self.bind("<Escape>", lambda _e: self.destroy())

    def _build_ui(self):
        shell = tk.Frame(self, bg=CLR_BG)
        shell.pack(fill="both", expand=True, padx=12, pady=12)

        tk.Label(
            shell,
            text=f"Copy into:  {format_profile_label(self.dst_user, self.dst_preset)}  ({active_scale_tag()}% scale)",
            font=("Segoe UI", 10, "bold"),
            bg=CLR_BG,
            fg=CLR_TEXT,
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        tk.Label(
            shell,
            text="Select an existing saved layout below to use as a baseline.",
            font=("Segoe UI", 8),
            bg=CLR_BG,
            fg=CLR_TEXT_MUTED,
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        list_frame = tk.Frame(
            shell,
            bg=CLR_SURFACE,
            highlightbackground=CLR_BORDER,
            highlightthickness=1,
            bd=0,
        )
        list_frame.pack(fill="both", expand=True, pady=(0, 8))
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)

        self.tree = ttk.Treeview(
            list_frame,
            columns=("name", "crew", "preset", "windows"),
            show="headings",
            selectmode="browse",
            style="Users.Treeview",
            height=7,
        )
        self.tree.heading("name", text="Controller", anchor="w")
        self.tree.heading("crew", text="Crew", anchor="center")
        self.tree.heading("preset", text="Preset", anchor="w")
        self.tree.heading("windows", text="Windows", anchor="center")

        self.tree.column("name", width=140, anchor="w", stretch=True)
        self.tree.column("crew", width=60, anchor="center", stretch=False)
        self.tree.column("preset", width=95, anchor="w", stretch=False)
        self.tree.column("windows", width=75, anchor="center", stretch=False)

        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)

        for idx, item in enumerate(self._items):
            self.tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(item["username"], f"Crew {item['crew']}", item["preset"], f"{item['window_count']} win"),
            )

        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", lambda _e: self._on_copy())

        # Mini preview canvas
        prev_card = tk.Frame(
            shell,
            bg=CLR_SURFACE,
            highlightbackground=CLR_BORDER,
            highlightthickness=1,
            bd=0,
        )
        prev_card.pack(fill="x", pady=(0, 10))
        tk.Label(
            prev_card,
            text="Selected Layout Preview",
            font=("Segoe UI", 8, "bold"),
            bg=CLR_SURFACE,
            fg=CLR_TEXT_MUTED,
            anchor="w",
        ).pack(fill="x", padx=8, pady=(5, 2))
        self.mini_canvas = tk.Canvas(
            prev_card,
            width=400,
            height=105,
            bg="#1F211F",
            highlightthickness=1,
            highlightbackground="#3A3A37",
            bd=0,
        )
        self.mini_canvas.pack(fill="x", padx=8, pady=(0, 8))
        self.mini_canvas.bind("<Configure>", lambda _e: self._draw_selected_preview())

        btn_row = tk.Frame(shell, bg=CLR_BG)
        btn_row.pack(fill="x")

        self.btn_copy = tk.Button(
            btn_row,
            text="Copy Layout",
            font=("Segoe UI", 9, "bold"),
            bg=CLR_BTN_RESTORE,
            fg=CLR_TEXT,
            activebackground=CLR_BTN_RESTORE_ACTIVE,
            relief="flat",
            bd=0,
            padx=14,
            pady=6,
            cursor="hand2",
            state="disabled",
            command=self._on_copy,
        )
        self.btn_copy.pack(side="right", padx=(6, 0))

        tk.Button(
            btn_row,
            text="Cancel",
            font=("Segoe UI", 9),
            bg=CLR_BTN_SUBTLE,
            fg=CLR_TEXT,
            activebackground=CLR_BTN_SUBTLE_ACTIVE,
            relief="flat",
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=self.destroy,
        ).pack(side="right")

        if self._items:
            self.tree.selection_set("0")
            self.after(60, self._on_select)

    def _selected_item(self):
        sel = self.tree.selection()
        if not sel:
            return None
        try:
            idx = int(sel[0])
            return self._items[idx]
        except Exception:
            return None

    def _on_select(self, _event=None):
        item = self._selected_item()
        self.btn_copy.config(state="normal" if item else "disabled")
        self._draw_selected_preview()

    def _draw_selected_preview(self):
        item = self._selected_item()
        if not item:
            self.mini_canvas.delete("all")
            return
        try:
            with open(item["path"], "r") as f:
                layout = json.load(f)
        except Exception:
            self.mini_canvas.delete("all")
            return
        render_layout_preview_on_canvas(self.mini_canvas, layout, check_bounds=True)

    def _on_copy(self):
        item = self._selected_item()
        if not item:
            return

        if profile_exists(self.dst_user, preset=self.dst_preset):
            confirmed = messagebox.askyesno(
                "Overwrite Layout",
                (
                    f"{format_profile_label(self.dst_user, self.dst_preset)} already has a saved layout.\n\n"
                    f"Overwrite it with {format_profile_label(item['username'], item['preset'])}?\n"
                    "(A .bak backup will be saved so you can Undo if needed.)"
                ),
                parent=self,
            )
            if not confirmed:
                return

        ok, msg = clone_layout(item["username"], item["preset"], self.dst_user, self.dst_preset)
        if not ok:
            messagebox.showerror("Copy Layout", msg, parent=self)
            return

        self.destroy()
        self.on_cloned_cb(msg)


class EditUserDialog(tk.Toplevel):
    """Modal dialog to rename a controller and/or move them to another crew in place."""

    def __init__(self, parent, user_dict, on_saved_cb):
        super().__init__(parent)
        self.parent = parent
        self.old_name = user_dict["name"]
        self.old_crew = user_dict["crew"]
        self.on_saved_cb = on_saved_cb

        self.title("Rename / Move Crew")
        self.configure(bg=CLR_BG)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self._build_ui()
        center_dialog_on_parent(self, parent, 370, 220)
        self.bind("<Escape>", lambda _e: self.destroy())

    def _build_ui(self):
        shell = tk.Frame(self, bg=CLR_BG)
        shell.pack(fill="both", expand=True, padx=14, pady=12)

        tk.Label(
            shell,
            text=f"Editing: {self.old_name} (Crew {self.old_crew})",
            font=("Segoe UI", 10, "bold"),
            bg=CLR_BG,
            fg=CLR_TEXT,
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        form = tk.Frame(
            shell,
            bg=CLR_SURFACE,
            highlightbackground=CLR_BORDER,
            highlightthickness=1,
            bd=0,
        )
        form.pack(fill="x", pady=(0, 8))
        form.columnconfigure(1, weight=1)

        tk.Label(
            form, text="Name", font=("Segoe UI", 9, "bold"), bg=CLR_SURFACE, fg=CLR_TEXT_MUTED
        ).grid(row=0, column=0, sticky="w", padx=(10, 8), pady=(10, 6))

        self.name_var = tk.StringVar(value=self.old_name)
        name_entry = tk.Entry(
            form,
            textvariable=self.name_var,
            font=("Segoe UI", 10),
            relief="flat",
            bg="#FAFAF8",
            fg=CLR_TEXT,
            highlightthickness=1,
            highlightbackground=CLR_BORDER,
        )
        name_entry.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=(10, 6), ipady=3)
        name_entry.select_range(0, "end")
        name_entry.focus_set()
        name_entry.bind("<Return>", lambda _e: self._on_save())

        tk.Label(
            form, text="Crew", font=("Segoe UI", 9, "bold"), bg=CLR_SURFACE, fg=CLR_TEXT_MUTED
        ).grid(row=1, column=0, sticky="w", padx=(10, 8), pady=(0, 10))

        self.crew_var = tk.StringVar(value=f"Crew {self.old_crew}")
        ttk.Combobox(
            form,
            textvariable=self.crew_var,
            values=["Crew A", "Crew B", "Crew C", "Crew D"],
            state="readonly",
            style="Soft.TCombobox",
        ).grid(row=1, column=1, sticky="ew", padx=(0, 10), pady=(0, 10))

        file_count = len(list_user_profile_files(self.old_name))
        note = (
            f"{file_count} saved layout / backup file(s) will be renamed automatically if the name changes."
            if file_count
            else "No saved layout files exist for this controller yet."
        )
        tk.Label(
            shell,
            text=note,
            font=("Segoe UI", 8),
            bg=CLR_BG,
            fg=CLR_TEXT_MUTED,
            wraplength=340,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        btn_row = tk.Frame(shell, bg=CLR_BG)
        btn_row.pack(fill="x")

        tk.Button(
            btn_row,
            text="Save Changes",
            font=("Segoe UI", 9, "bold"),
            bg=CLR_BTN_RESTORE,
            fg=CLR_TEXT,
            activebackground=CLR_BTN_RESTORE_ACTIVE,
            relief="flat",
            bd=0,
            padx=14,
            pady=6,
            cursor="hand2",
            command=self._on_save,
        ).pack(side="right", padx=(6, 0))

        tk.Button(
            btn_row,
            text="Cancel",
            font=("Segoe UI", 9),
            bg=CLR_BTN_SUBTLE,
            fg=CLR_TEXT,
            activebackground=CLR_BTN_SUBTLE_ACTIVE,
            relief="flat",
            bd=0,
            padx=12,
            pady=6,
            cursor="hand2",
            command=self.destroy,
        ).pack(side="right")

    def _on_save(self):
        new_name = self.name_var.get().strip()
        crew_raw = self.crew_var.get().strip().upper()
        new_crew = crew_raw.replace("CREW", "").strip()

        ok, msg = update_user_record(self.old_name, new_name, new_crew)
        if not ok:
            messagebox.showwarning("Rename / Move Crew", msg, parent=self)
            return

        self.destroy()
        self.on_saved_cb(self.old_name, new_name, msg)


# ── GUI ──────────────────────────────────────────────────────────────────────

class LayoutApp:

    def __init__(self, root):
        self.root = root
        self.root.title(f"Layout Manager - {active_scale_tag()}%")
        self.root.geometry("540x810")
        self.root.minsize(490, 720)
        self.root.resizable(True, True)
        self.root.configure(bg=CLR_BG)

        self._selected_user = None
        self._selected_preset = get_last_preset()
        self._all_buttons = {}              # name -> NameButton, across all tabs
        self._preset_buttons = {}           # preset -> tk.Button
        self._current_loading_status = {}   # title -> restore progress state
        self._preview_rects = []            # drawn preview rectangles for hover/click
        self._hovered_rect = None
        self._preview_tooltip = CanvasTooltip(self.root)

        self.close_extra_var = tk.BooleanVar(value=get_close_extra_pref())

        # Background restore state
        self._restore_in_progress = False
        self._restore_cancel_event = None
        self._restore_queue = queue.Queue()
        self._restore_thread = None
        self._restore_poll_after = None
        self._countdown_after = None
        self._restore_mode = "full"
        self._restore_target_user = None
        self._restore_target_preset = DEFAULT_PRESET
        self._last_failed_modules = []
        self._last_failed_context = None    # (username, preset)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close_app)
        self._configure_soft_industrial_theme()
        self._build_ui()
        self._restore_last_user()

        # Redraw the preview after Tkinter has finished laying out the startup UI.
        self.root.after(150, self._draw_startup_preview)

    # ── UI construction ──────────────────────────────────────────────────────

    def _rebuild_ui(self, select_tab=None, select_user=None, select_preset=None):
        """Rebuilds the main interface after users.json changes without closing tool windows."""
        self._preview_tooltip.hide()
        self._hovered_rect = None
        self._preview_rects = []

        if hasattr(self, "main_shell") and self.main_shell.winfo_exists():
            self.main_shell.destroy()

        prev_user = select_user if select_user is not None else self._selected_user
        prev_preset = normalize_preset(select_preset if select_preset is not None else self._selected_preset)

        self._selected_user = None
        self._selected_preset = prev_preset
        self._all_buttons = {}
        self._preset_buttons = {}
        self._build_ui()

        if prev_user and prev_user in self._all_buttons:
            self._switch_to_user_tab(prev_user)
            self._apply_selection(prev_user, preset=prev_preset)
        else:
            self._restore_last_user()

        if select_tab and select_tab in self._tab_indices:
            self.notebook.select(self._tab_indices[select_tab])

    def _switch_to_user_tab(self, username):
        crews_data = load_users()
        for tab_label, crew_letters in TAB_CREWS:
            for crew_letter in crew_letters:
                if username in crews_data.get(crew_letter, []):
                    tab_idx = self._tab_indices.get(tab_label)
                    if tab_idx is not None:
                        self.notebook.select(tab_idx)
                    return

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
            saved = saved_presets_for_user(name)
            if not saved:
                status_text = "○ Not saved"
                tag = "unsaved"
            elif len(saved) == 1:
                slot_note = scale_label if saved[0] == DEFAULT_PRESET else f"{saved[0]}, {scale_label}"
                status_text = f"● Saved ({slot_note})"
                tag = "saved"
            else:
                status_text = f"● Saved ({len(saved)} presets)"
                tag = "saved"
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
        """Updates Edit / Move and Remove Selected button states when a row is picked."""
        if not hasattr(self, "btn_remove_user"):
            return
        user = self._selected_manager_user()
        busy = self._restore_in_progress
        if user and not busy:
            self.btn_edit_user.config(state="normal")
            self.btn_remove_user.config(
                state="normal",
                text=f"Remove {user['name']}"
            )
        else:
            if hasattr(self, "btn_edit_user"):
                self.btn_edit_user.config(state="disabled")
            self.btn_remove_user.config(
                state="disabled",
                text="Remove Selected"
            )

    def _on_add_user(self, _event=None):
        if self._restore_in_progress:
            return
        name = self.user_name_var.get().strip()
        crew_raw = self.user_crew_var.get().strip().upper()
        crew = crew_raw.replace("CREW", "").strip()

        ok, msg = add_user_record(name, crew)
        if not ok:
            messagebox.showwarning("Add Profile", msg)
            return

        self.user_name_var.set("")
        self._rebuild_ui(select_tab="Users")
        self._set_status(msg, CLR_STATUS_OK)
        self.status_dot.config(fg=CLR_STATUS_OK)

    def _on_edit_user(self, _event=None):
        if self._restore_in_progress:
            return
        user = self._selected_manager_user()
        if not user:
            messagebox.showwarning("Rename / Move Crew", "Select a controller from the list first.")
            return

        def _after_edit(old_name, new_name, msg):
            next_user = new_name if (self._selected_user and self._selected_user.casefold() == old_name.casefold()) else self._selected_user
            if self._last_failed_context and self._last_failed_context[0].casefold() == old_name.casefold():
                self._last_failed_context = (new_name, self._last_failed_context[1])
            self._rebuild_ui(select_tab="Users", select_user=next_user, select_preset=self._selected_preset)
            self._set_status(msg, CLR_STATUS_OK)
            self.status_dot.config(fg=CLR_STATUS_OK)

        EditUserDialog(self.root, user, on_saved_cb=_after_edit)

    def _on_delete_user(self):
        if self._restore_in_progress:
            return
        user = self._selected_manager_user()
        if not user:
            messagebox.showwarning("Remove Profile", "Select a profile from the list first.")
            return

        name = user["name"]
        delete_profile_too = bool(self.delete_profile_var.get())
        matching_files = list_user_profile_files(name) if delete_profile_too else []
        if delete_profile_too and matching_files:
            extra = f"\n\n{len(matching_files)} saved layout / backup file(s) will also be deleted."
        elif delete_profile_too:
            extra = "\n\nNo saved layout files were found to delete."
        else:
            extra = ""

        if not messagebox.askyesno("Remove Profile", f"Remove {name} (Crew {user['crew']})?{extra}"):
            return

        ok, msg = delete_user_record(name)
        if not ok:
            messagebox.showerror("Remove Profile", msg)
            return

        if delete_profile_too and matching_files:
            deleted_count, _ = delete_all_user_profiles(name)
            if deleted_count:
                msg += f" Deleted {deleted_count} layout file(s)."

        if self._selected_user and self._selected_user.casefold() == name.casefold():
            set_last_user("")
            self._selected_user = None
            self._clear_failed_modules()

        self._rebuild_ui(select_tab="Users")
        self._set_status(msg, CLR_STATUS_OK)
        self.status_dot.config(fg=CLR_STATUS_OK)

    # ── Interactive Layout Preview ───────────────────────────────────────────

    def _draw_layout_preview(self, username, highlight_statuses=None, preset=None):
        """Draw an interactive, aspect-correct preview of the saved virtual desktop layout."""
        if not hasattr(self, "preview_canvas"):
            return

        canvas = self.preview_canvas
        self._hovered_rect = None
        self._preview_rects = []
        self._preview_tooltip.hide()
        canvas.config(cursor="")

        preset_norm = normalize_preset(preset if preset is not None else self._selected_preset)

        if not username:
            canvas.delete("all")
            return

        ppath = profile_path(username, preset=preset_norm)
        if not os.path.exists(ppath):
            canvas.delete("all")
            return

        try:
            with open(ppath, "r") as f:
                layout = json.load(f)
        except Exception:
            canvas.delete("all")
            return

        drawn, _oob_titles = render_layout_preview_on_canvas(
            canvas,
            layout,
            highlight_statuses=highlight_statuses,
            check_bounds=True,
        )
        self._preview_rects = drawn

    def _find_preview_rect_at(self, x, y):
        """Hit-test drawn preview rectangles top-down so overlapping windows select cleanly."""
        for rect in reversed(self._preview_rects):
            if rect["x1"] <= x <= rect["x2"] and rect["y1"] <= y <= rect["y2"]:
                return rect
        return None

    def _restore_rect_outline(self, rect):
        if not rect or not hasattr(self, "preview_canvas"):
            return
        try:
            self.preview_canvas.itemconfig(
                rect["rect_id"],
                outline=rect["outline"],
                width=rect["width"],
            )
        except Exception:
            pass

    def _on_preview_motion(self, event):
        rect = self._find_preview_rect_at(event.x, event.y)
        if rect is not self._hovered_rect:
            if self._hovered_rect is not None:
                self._restore_rect_outline(self._hovered_rect)
            self._hovered_rect = rect
            if rect is not None:
                try:
                    self.preview_canvas.itemconfig(rect["rect_id"], outline="#FFFFFF", width=2)
                except Exception:
                    pass
                self.preview_canvas.config(cursor="" if self._restore_in_progress else "hand2")
            else:
                self.preview_canvas.config(cursor="")

        if rect is None:
            self._preview_tooltip.hide()
            return

        c = rect["coords"]
        lines = [
            rect["title"],
            f"Pos: ({c['x']}, {c['y']})  •  Size: {c['w']}×{c['h']}",
        ]
        status = rect.get("status")
        if status == "running":
            lines.append("Status: Restoring now...")
        elif status == "done":
            lines.append("Status: Restored")
        elif status == "failed":
            lines.append("Status: Failed — click to retry alone")
        if rect.get("out_of_bounds"):
            lines.append(f"⚠ Off-screen ({rect.get('bounds_reason', 'outside monitors')})")
        if not self._restore_in_progress:
            lines.append("Click to restore just this window")
        self._preview_tooltip.show("\n".join(lines), event.x_root, event.y_root)

    def _on_preview_leave(self, _event=None):
        if self._hovered_rect is not None:
            self._restore_rect_outline(self._hovered_rect)
            self._hovered_rect = None
        if hasattr(self, "preview_canvas"):
            self.preview_canvas.config(cursor="")
        self._preview_tooltip.hide()

    def _on_preview_click(self, event):
        if self._restore_in_progress or not self._selected_user:
            return
        rect = self._find_preview_rect_at(event.x, event.y)
        if not rect:
            return
        self._preview_tooltip.hide()
        self._start_restore_job(only_titles=[rect["title"]], mode="single")

    # ── UI helpers ───────────────────────────────────────────────────────────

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
                             width=14,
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

        # Clean Treeview styling for the Users tab and dialogs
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

    def _make_card(self, parent, title=None, right_text=None):
        card = tk.Frame(parent, bg=CLR_SURFACE,
                        highlightbackground=CLR_BORDER,
                        highlightcolor=CLR_BORDER,
                        highlightthickness=1,
                        bd=0)
        card.header_right_label = None
        if title:
            head = tk.Frame(card, bg=CLR_SURFACE)
            head.pack(fill="x", padx=10, pady=(6, 0))
            tk.Label(head, text=title,
                     font=("Segoe UI", 10, "bold"),
                     bg=CLR_SURFACE, fg=CLR_TEXT,
                     anchor="w").pack(side="left", anchor="w")
            if right_text is not None:
                lbl = tk.Label(head, text=right_text,
                               font=("Segoe UI", 8),
                               bg=CLR_SURFACE, fg=CLR_TEXT_MUTED,
                               anchor="e")
                lbl.pack(side="right", anchor="e")
                card.header_right_label = lbl
        content = tk.Frame(card, bg=CLR_SURFACE)
        content.pack(fill="both", expand=True, padx=10, pady=((5 if title else 8), 8))
        return card, content

    def _soft_button(self, parent, text, bg, active_bg, fg=CLR_TEXT,
                     font=("Segoe UI", 10, "bold"), command=None,
                     padx=10, pady=6, **kwargs):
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
                         padx=padx,
                         pady=pady,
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

        hdr_right = tk.Frame(hdr, bg=CLR_SURFACE)
        hdr_right.grid(row=0, column=1, sticky="e", padx=12, pady=7)

        ver_row = tk.Frame(hdr_right, bg=CLR_SURFACE)
        ver_row.pack(anchor="e")
        self.status_dot = tk.Label(ver_row, text="●",
                                   font=("Segoe UI", 9),
                                   bg=CLR_SURFACE, fg=CLR_TEXT_MUTED)
        self.status_dot.pack(side="left", padx=(0, 4))
        tk.Label(ver_row, text=self._display_version(),
                 font=("Segoe UI", 8, "bold"),
                 bg=CLR_SURFACE, fg=CLR_TEXT_MUTED).pack(side="left")

        # ── Operator selection card ──────────────────────────────────────────
        operator_card, operator_body = self._make_card(self.main_shell, title="Select Operator")
        operator_card.pack(fill="both", expand=True, pady=(0, gap))

        # ── Crew tabs ────────────────────────────────────────────────────────
        self.notebook = ttk.Notebook(operator_body, style="Soft.TNotebook")
        self.notebook.pack(fill="both", expand=True)
        self.notebook.configure(height=275)

        crews_data = load_users()
        self._tab_indices = {}   # tab_label -> notebook tab index

        for tab_label, crew_letters in TAB_CREWS:
            tab_frame = tk.Frame(self.notebook, bg=CLR_SURFACE,
                                 highlightbackground=CLR_BORDER,
                                 highlightcolor=CLR_BORDER,
                                 highlightthickness=1,
                                 bd=0)
            self.notebook.add(tab_frame, text=tab_label)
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
                        btn = NameButton(scroll_col.inner, name, on_select_cb=self._on_name_clicked)
                        btn.pack(fill="x", pady=2)
                        self._all_buttons[name] = btn
                else:
                    tk.Label(scroll_col.inner,
                             text="No members",
                             font=("Segoe UI", 9),
                             bg=self.ui["panel_bg"],
                             fg=CLR_TEXT_MUTED).pack(pady=12)

        # ── User management tab (Add, Directory, Edit/Move, Remove) ──────────
        users_tab = tk.Frame(self.notebook, bg=CLR_SURFACE,
                             highlightbackground=CLR_BORDER,
                             highlightcolor=CLR_BORDER,
                             highlightthickness=1,
                             bd=0)
        self.notebook.add(users_tab, text="Manage Users")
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

        self.btn_add_user = self._soft_button(
            add_box,
            text="+ Add",
            font=("Segoe UI", 9, "bold"),
            bg=CLR_BTN_SAVE,
            active_bg=CLR_BTN_SAVE_ACTIVE,
            fg=CLR_STATUS_WARN,
            padx=12,
            pady=4,
            command=self._on_add_user
        )
        self.btn_add_user.grid(row=1, column=3, sticky="e", padx=(0, 8), pady=(0, 7))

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
        self.user_tree.column("crew", width=70, anchor="center", stretch=False)
        self.user_tree.column("status", width=140, anchor="w", stretch=False)

        self.user_tree.tag_configure("saved", foreground=CLR_STATUS_OK)
        self.user_tree.tag_configure("unsaved", foreground=CLR_TEXT_MUTED)

        self.user_tree.grid(row=0, column=0, sticky="nsew")
        self.user_tree.bind("<<TreeviewSelect>>", self._on_manager_select)
        self.user_tree.bind("<Double-1>", self._on_edit_user)

        user_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.user_tree.yview)
        user_scroll.grid(row=0, column=1, sticky="ns")
        self.user_tree.configure(yscrollcommand=user_scroll.set)

        # 3. Bottom Bar: Edit/Move & Remove Selected Controls
        remove_bar = tk.Frame(users_tab, bg=CLR_SURFACE)
        remove_bar.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 7))
        remove_bar.columnconfigure(0, weight=1)

        self.delete_profile_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            remove_bar,
            text="Also delete saved layouts",
            variable=self.delete_profile_var,
            font=("Segoe UI", 8),
            bg=CLR_SURFACE,
            fg=CLR_TEXT_MUTED,
            activebackground=CLR_SURFACE,
            selectcolor=CLR_SURFACE,
            anchor="w"
        ).grid(row=0, column=0, sticky="w")

        self.btn_edit_user = self._soft_button(
            remove_bar,
            text="Edit / Move",
            font=("Segoe UI", 9, "bold"),
            bg=CLR_BTN_SUBTLE,
            active_bg=CLR_BTN_SUBTLE_ACTIVE,
            fg=CLR_TEXT,
            padx=10,
            pady=4,
            state="disabled",
            command=self._on_edit_user
        )
        self.btn_edit_user.grid(row=0, column=1, sticky="e", padx=(0, 6))

        self.btn_remove_user = self._soft_button(
            remove_bar,
            text="Remove Selected",
            font=("Segoe UI", 9, "bold"),
            bg=self.ui["danger_soft"],
            active_bg="#F2C9C1",
            fg=CLR_STATUS_ERR,
            padx=10,
            pady=4,
            state="disabled",
            command=self._on_delete_user
        )
        self.btn_remove_user.grid(row=0, column=2, sticky="e")

        self._populate_user_list()

        # ── Actions card ─────────────────────────────────────────────────────
        actions_card, actions_body = self._make_card(self.main_shell)
        actions_card.pack(fill="x", pady=(0, gap))

        actions_body.columnconfigure(0, weight=1)
        actions_body.columnconfigure(1, weight=0)

        # Row 0: Preset Slot Selector (fixed height so switching presets never shifts layout)
        preset_bar = tk.Frame(actions_body, bg=CLR_SURFACE, height=28)
        preset_bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 7))
        preset_bar.pack_propagate(False)

        tk.Label(
            preset_bar,
            text="Layout:",
            font=("Segoe UI", 8, "bold"),
            bg=CLR_SURFACE,
            fg=CLR_TEXT_MUTED,
        ).pack(side="left", padx=(0, 6))

        for slot in PRESET_SLOTS:
            pbtn = self._soft_button(
                preset_bar,
                text=f"○  {slot}",
                font=("Segoe UI", 8, "bold"),
                bg=CLR_BTN_SUBTLE,
                active_bg=CLR_BTN_SUBTLE_ACTIVE,
                fg=CLR_TEXT_MUTED,
                width=10,
                padx=8,
                pady=3,
                state="disabled",
                command=lambda p=slot: self._on_preset_clicked(p),
            )
            pbtn.pack(side="left", padx=(0, 5))
            self._preset_buttons[slot] = pbtn

        # Row 1: Primary Restore / Save Buttons
        self.btn_restore = self._soft_button(
            actions_body,
            text="⟳  Restore Layout",
            font=("Segoe UI", 11, "bold"),
            bg=CLR_BTN_RESTORE,
            active_bg=CLR_BTN_RESTORE_ACTIVE,
            fg=CLR_TEXT,
            state="disabled",
            command=self._on_restore
        )
        self.btn_restore.grid(row=1, column=0, sticky="ew", padx=(0, 8), ipady=0)

        self.btn_save = self._soft_button(
            actions_body,
            text="Save Layout",
            font=("Segoe UI", 10, "bold"),
            bg=CLR_BTN_SAVE,
            active_bg=CLR_BTN_SAVE_ACTIVE,
            fg=CLR_TEXT,
            width=12,
            state="disabled",
            command=self._on_save
        )
        self.btn_save.grid(row=1, column=1, sticky="ew", ipady=0)

        # Row 2: Dynamic Retry Failed Bar (shown only after partial restore failure)
        self.retry_frame = tk.Frame(
            actions_body,
            bg="#FFF5E4",
            highlightbackground="#F0C987",
            highlightthickness=1,
            bd=0,
        )
        self.retry_frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.retry_frame.columnconfigure(0, weight=1)

        self.retry_lbl = tk.Label(
            self.retry_frame,
            text="",
            font=("Segoe UI", 8, "bold"),
            bg="#FFF5E4",
            fg=CLR_STATUS_WARN,
            anchor="w",
        )
        self.retry_lbl.grid(row=0, column=0, sticky="w", padx=8, pady=4)

        self.btn_retry_failed = self._soft_button(
            self.retry_frame,
            text="↻  Retry Failed Only",
            font=("Segoe UI", 8, "bold"),
            bg=CLR_BTN_RETRY,
            active_bg=CLR_BTN_RETRY_ACTIVE,
            fg=CLR_STATUS_WARN,
            padx=10,
            pady=3,
            command=self._on_retry_failed,
        )
        self.btn_retry_failed.grid(row=0, column=1, sticky="e", padx=6, pady=3)
        self.retry_frame.grid_remove()

        # Row 3: Close Extra Windows Checkbox + Clone / Undo / Delete
        opts_row = tk.Frame(actions_body, bg=CLR_SURFACE)
        opts_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        opts_row.columnconfigure(0, weight=1)

        self.chk_close_extra = tk.Checkbutton(
            opts_row,
            text="Close extra CMS windows",
            variable=self.close_extra_var,
            font=("Segoe UI", 8),
            bg=CLR_SURFACE,
            fg=CLR_TEXT_MUTED,
            activebackground=CLR_SURFACE,
            selectcolor=CLR_SURFACE,
            anchor="w",
            command=self._on_toggle_close_extra,
        )
        self.chk_close_extra.grid(row=0, column=0, sticky="w")

        secondary_btns = tk.Frame(opts_row, bg=CLR_SURFACE)
        secondary_btns.grid(row=0, column=1, sticky="e")

        self.btn_copy_from = tk.Button(
            secondary_btns,
            text="Copy From...",
            font=("Segoe UI", 8, "bold"),
            bg=CLR_BTN_SUBTLE,
            activebackground=CLR_BTN_SUBTLE_ACTIVE,
            fg=CLR_TEXT,
            activeforeground=CLR_TEXT,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=7,
            pady=2,
            cursor="hand2",
            state="disabled",
            command=self._on_copy_from,
        )
        self.btn_copy_from.pack(side="left", padx=(0, 5))

        self.btn_undo = tk.Button(
            secondary_btns,
            text="Undo Save",
            font=("Segoe UI", 8, "bold"),
            bg=CLR_BTN_SUBTLE,
            activebackground=CLR_BTN_SUBTLE_ACTIVE,
            fg=CLR_STATUS_WARN,
            activeforeground=CLR_STATUS_WARN,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=7,
            pady=2,
            cursor="hand2",
            state="disabled",
            command=self._on_undo_save,
        )
        self.btn_undo.pack(side="left", padx=(0, 5))

        self.btn_delete = tk.Button(
            secondary_btns,
            text="Delete",
            font=("Segoe UI", 8),
            bg=CLR_SURFACE,
            activebackground=CLR_SURFACE,
            fg=CLR_STATUS_ERR,
            activeforeground=CLR_STATUS_ERR,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=4,
            pady=2,
            cursor="hand2",
            state="disabled",
            command=self._on_delete,
        )
        self.btn_delete.pack(side="left")

        # ── Layout Preview card ──────────────────────────────────────────────
        preview_card, preview_body = self._make_card(self.main_shell)
        preview_card.pack(fill="x", pady=(0, gap))

        self.preview_canvas = tk.Canvas(
            preview_body,
            width=400,
            height=120,
            bg=self.ui["preview_bg"],
            highlightthickness=1,
            highlightbackground="#3A3A37",
            bd=0
        )
        self.preview_canvas.pack(fill="x")
        self.preview_canvas.bind(
            "<Configure>",
            lambda _e: self._draw_layout_preview(
                self._selected_user,
                self._current_loading_status,
                preset=self._selected_preset,
            ),
        )
        self.preview_canvas.bind("<Motion>", self._on_preview_motion)
        self.preview_canvas.bind("<Leave>", self._on_preview_leave)
        self.preview_canvas.bind("<Button-1>", self._on_preview_click)

        # ── Status bar (fixed height so 1- vs 2-line messages never resize cards above) ──
        self.status_bar_frame = tk.Frame(self.main_shell, bg=CLR_BG, height=56)
        self.status_bar_frame.pack(fill="x", pady=(0, 0))
        self.status_bar_frame.pack_propagate(False)

        self.status_var = tk.StringVar(value="Select your name to get started.")
        self.status_label = tk.Label(
            self.status_bar_frame,
            textvariable=self.status_var,
            font=("Segoe UI", 9),
            bg=CLR_BG, fg=CLR_TEXT_MUTED,
            wraplength=505,
            justify="left", anchor="nw"
        )
        self.status_label.pack(fill="both", expand=True)
        self.status_bar_frame.bind(
            "<Configure>",
            lambda e: self.status_label.config(wraplength=max(260, e.width - 4)),
        )

    # ── Selection & Preset logic ─────────────────────────────────────────────

    def _on_name_clicked(self, name):
        if self._restore_in_progress:
            return
        # When switching to a different operator, start on Layout 1 to avoid accidental edits to other slots
        target_preset = self._selected_preset if (self._selected_user == name) else DEFAULT_PRESET
        self._apply_selection(name, preset=target_preset)

    def _on_preset_clicked(self, preset):
        if self._restore_in_progress or not self._selected_user:
            return
        self._apply_selection(self._selected_user, preset=preset)

    def _refresh_preset_buttons(self):
        busy = self._restore_in_progress
        user = self._selected_user
        for slot, btn in self._preset_buttons.items():
            if not user:
                btn.config(
                    text=f"○  {slot}",
                    bg=CLR_BTN_SUBTLE,
                    fg=CLR_TEXT_MUTED,
                    activebackground=CLR_BTN_SUBTLE,
                    activeforeground=CLR_TEXT_MUTED,
                    state="disabled",
                )
                continue

            has = profile_exists(user, preset=slot)
            marker = "●" if has else "○"
            selected = (slot == self._selected_preset)
            if selected:
                bg = CLR_ACCENT
                fg = "#FFFFFF"
            elif has:
                bg = CLR_BTN_RESTORE
                fg = CLR_STATUS_OK
            else:
                bg = CLR_BTN_SUBTLE
                fg = CLR_TEXT_MUTED

            btn.config(
                text=f"{marker}  {slot}",
                bg=bg,
                fg=fg,
                activebackground=bg,
                activeforeground=fg,
                state="disabled" if busy else "normal",
            )

    def _clear_failed_modules(self):
        self._last_failed_modules = []
        self._last_failed_context = None
        self._refresh_retry_bar()

    def _refresh_retry_bar(self):
        if not hasattr(self, "retry_frame"):
            return
        matches_active = (
            self._last_failed_context == (self._selected_user, self._selected_preset)
            and bool(self._last_failed_modules)
            and not self._restore_in_progress
        )
        if matches_active:
            count = len(self._last_failed_modules)
            preview_names = ", ".join(self._last_failed_modules[:2])
            if count > 2:
                preview_names += f" +{count - 2} more"
            self.retry_lbl.config(text=f"⚠ {count} failed: {preview_names}")
            self.btn_retry_failed.config(text=f"↻  Retry Failed ({count})", state="normal")
            self.retry_frame.grid()
        else:
            self.retry_frame.grid_remove()

    def _refresh_action_buttons(self):
        if self._restore_in_progress:
            return
        user = self._selected_user
        preset = self._selected_preset
        has = bool(user and profile_exists(user, preset=preset))
        has_bak = bool(user and backup_exists(user, preset=preset))

        self.btn_restore.config(
            text="⟳  Restore Layout",
            bg=CLR_BTN_RESTORE,
            activebackground=CLR_BTN_RESTORE_ACTIVE,
            fg=CLR_TEXT,
            activeforeground=CLR_TEXT,
            command=self._on_restore,
            state="normal" if has else "disabled",
        )
        self.btn_save.config(state="normal" if user else "disabled")
        self.btn_delete.config(state="normal" if has else "disabled")
        self.btn_copy_from.config(state="normal" if user else "disabled")
        self.btn_undo.config(state="normal" if has_bak else "disabled")
        self.chk_close_extra.config(state="normal")
        self._refresh_preset_buttons()
        self._refresh_retry_bar()

    def _apply_selection(self, name, preset=None, status_override=None):
        """Deselect previous, highlight new operator & preset, update buttons and preview."""
        if self._selected_user and self._selected_user in self._all_buttons:
            self._all_buttons[self._selected_user].set_selected(False)

        self._selected_user = name
        self._selected_preset = normalize_preset(preset if preset is not None else self._selected_preset)
        set_last_user(name)
        set_last_preset(self._selected_preset)

        if name in self._all_buttons:
            self._all_buttons[name].set_selected(True)

        if self._last_failed_context != (self._selected_user, self._selected_preset):
            self._current_loading_status = {}

        has = profile_exists(name, preset=self._selected_preset)
        self._refresh_action_buttons()

        if status_override:
            msg, colour = status_override
            self._set_status(msg, colour)
            self.status_dot.config(fg=colour)
        elif has:
            self._set_status(
                f"Profile found for {format_profile_label(name, self._selected_preset)}. Ready to restore.",
                CLR_STATUS_OK,
            )
            self.status_dot.config(fg=CLR_STATUS_OK)
        else:
            self._set_status(
                f"No saved layout for {format_profile_label(name, self._selected_preset)} yet. "
                "Arrange your windows and press Save, or use Copy From...",
                CLR_STATUS_WARN,
            )
            self.status_dot.config(fg=CLR_STATUS_WARN)

        self._draw_layout_preview(
            self._selected_user,
            self._current_loading_status,
            preset=self._selected_preset,
        )

    def _restore_last_user(self):
        """Pre-select last-used operator + preset and switch to the correct tab."""
        last = get_last_user()
        if not last or last not in self._all_buttons:
            return

        self._switch_to_user_tab(last)
        self._apply_selection(last, preset=get_last_preset())

    def _draw_startup_preview(self):
        """Draw the saved layout preview after startup UI geometry has settled."""
        if not self._selected_user:
            return

        self._current_loading_status = {}
        self._draw_layout_preview(self._selected_user, preset=self._selected_preset)

    # ── Event handlers ───────────────────────────────────────────────────────

    def _on_toggle_close_extra(self):
        set_close_extra_pref(bool(self.close_extra_var.get()))

    def _on_save(self):
        if self._restore_in_progress or not self._selected_user:
            return

        user = self._selected_user
        preset = self._selected_preset
        label = format_profile_label(user, preset)

        if profile_exists(user, preset=preset):
            confirm = messagebox.askyesno(
                "Overwrite Layout",
                f"A layout already exists for {label}.\n\nOverwrite it?\n"
                "(A .bak backup will be created automatically so you can Undo if needed.)"
            )
            if not confirm:
                return

        self._set_status("Saving...", CLR_TEXT_MUTED)
        self.root.update()
        ok, msg = save_layout(user, preset=preset)
        colour = CLR_STATUS_OK if ok else CLR_STATUS_ERR
        if user in self._all_buttons:
            self._all_buttons[user].refresh()
        self._populate_user_list()
        self._clear_failed_modules()
        self._apply_selection(user, preset=preset, status_override=(msg, colour))

    def _on_undo_save(self):
        if self._restore_in_progress or not self._selected_user:
            return

        user = self._selected_user
        preset = self._selected_preset
        bak = backup_path(user, preset=preset)
        if not os.path.exists(bak):
            self._set_status(f"No .bak backup available for {format_profile_label(user, preset)}.", CLR_STATUS_WARN)
            self._refresh_action_buttons()
            return

        try:
            ts = datetime.fromtimestamp(os.path.getmtime(bak)).strftime("%Y-%m-%d %H:%M:%S")
            ts_note = f"\nBackup saved: {ts}"
        except Exception:
            ts_note = ""

        if not messagebox.askyesno(
            "Undo Last Save",
            f"Revert {format_profile_label(user, preset)} back to its previous .bak backup?{ts_note}",
        ):
            return

        ok, msg = undo_last_save(user, preset=preset)
        colour = CLR_STATUS_OK if ok else CLR_STATUS_ERR
        if user in self._all_buttons:
            self._all_buttons[user].refresh()
        self._populate_user_list()
        self._clear_failed_modules()
        self._apply_selection(user, preset=preset, status_override=(msg, colour))

    def _on_copy_from(self):
        if self._restore_in_progress or not self._selected_user:
            return

        user = self._selected_user
        preset = self._selected_preset
        available = list_all_saved_layouts(exclude=(user, preset))
        if not available:
            messagebox.showinfo(
                "Copy From...",
                f"No other saved layouts exist at {active_scale_tag()}% scale yet.",
            )
            return

        def _after_clone(msg):
            if user in self._all_buttons:
                self._all_buttons[user].refresh()
            self._populate_user_list()
            self._clear_failed_modules()
            self._apply_selection(user, preset=preset, status_override=(msg, CLR_STATUS_OK))

        CloneLayoutDialog(self.root, user, preset, on_cloned_cb=_after_clone)

    def _on_delete(self):
        if self._restore_in_progress or not self._selected_user:
            return

        user = self._selected_user
        preset = self._selected_preset
        label = format_profile_label(user, preset)
        confirmed = messagebox.askyesno(
            title="Delete layout?",
            message=(
                f"Delete the saved layout for {label}?\n\n"
                "They will need to save a new one before they can restore."
            ),
            icon="warning"
        )
        if not confirmed:
            return

        ok, msg = delete_profile(user, preset=preset)
        colour = CLR_STATUS_OK if ok else CLR_STATUS_ERR
        if user in self._all_buttons:
            self._all_buttons[user].refresh()
        self._populate_user_list()
        self._clear_failed_modules()
        self._apply_selection(user, preset=preset, status_override=(msg, colour))

    def _on_restore(self):
        self._start_restore_job(only_titles=None, mode="full")

    def _on_retry_failed(self):
        if (
            self._restore_in_progress
            or not self._last_failed_modules
            or self._last_failed_context != (self._selected_user, self._selected_preset)
        ):
            return
        self._start_restore_job(only_titles=list(self._last_failed_modules), mode="retry")

    # ── Background Thread Restore + Esc Abort + Monitor Bounds Check ─────────

    def _set_controls_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        for btn in self._all_buttons.values():
            btn.config(state=state)
        for pbtn in self._preset_buttons.values():
            pbtn.config(state=state)
        self.btn_save.config(state=state)
        self.btn_delete.config(state=state)
        self.btn_copy_from.config(state=state)
        self.btn_undo.config(state=state)
        self.chk_close_extra.config(state=state)
        if hasattr(self, "btn_add_user"):
            self.btn_add_user.config(state=state)
        if hasattr(self, "btn_edit_user"):
            self.btn_edit_user.config(state="disabled" if busy else ("normal" if self._selected_manager_user() else "disabled"))
        if hasattr(self, "btn_remove_user"):
            self.btn_remove_user.config(state="disabled" if busy else ("normal" if self._selected_manager_user() else "disabled"))

        if busy:
            self.retry_frame.grid_remove()
            self.btn_restore.config(
                text="■  Cancel Restore (Esc)",
                bg=CLR_BTN_CANCEL,
                activebackground=CLR_BTN_CANCEL_ACTIVE,
                fg=CLR_STATUS_ERR,
                activeforeground=CLR_STATUS_ERR,
                command=self._on_cancel_restore,
                state="normal",
            )
        else:
            self._refresh_action_buttons()

    def _start_restore_job(self, only_titles=None, mode="full"):
        if self._restore_in_progress or not self._selected_user:
            return

        user = self._selected_user
        preset = self._selected_preset
        ppath = profile_path(user, preset=preset)
        if not os.path.exists(ppath):
            self._set_status(
                f"No profile for {format_profile_label(user, preset)}. Save one first.",
                CLR_STATUS_ERR,
            )
            return

        try:
            with open(ppath, "r") as f:
                layout = json.load(f)
        except Exception as e:
            self._set_status(f"Could not read saved layout: {e}", CLR_STATUS_ERR)
            return

        # Monitor bounds check before starting restore
        clamp_to_bounds = False
        oob_issues = find_out_of_bounds_windows(layout, only_titles=only_titles)
        if oob_issues:
            vx, vy, vw, vh = get_virtual_screen_rect()
            sample = "\n".join(
                f"  • {item['title']} ({item['reason']})"
                for item in oob_issues[:6]
            )
            if len(oob_issues) > 6:
                sample += f"\n  • ...and {len(oob_issues) - 6} more"

            choice = messagebox.askyesnocancel(
                "Monitor Bounds Warning",
                (
                    f"{len(oob_issues)} window(s) in {format_profile_label(user, preset)} fall outside "
                    f"the current virtual desktop ({vw}×{vh} at {vx},{vy}):\n\n"
                    f"{sample}\n\n"
                    "Clamp these windows back onto visible monitors before restoring?\n\n"
                    "• Yes — Clamp into view and restore\n"
                    "• No — Restore using original saved coordinates\n"
                    "• Cancel — Abort restore"
                ),
                icon="warning",
            )
            if choice is None:
                self._set_status("Restore cancelled before moving windows.", CLR_TEXT_MUTED)
                return
            clamp_to_bounds = bool(choice)

        self._preview_tooltip.hide()
        self._restore_in_progress = True
        self._restore_mode = mode
        self._restore_target_user = user
        self._restore_target_preset = preset
        self._restore_cancel_event = threading.Event()
        flush_vk_state(VK_ESCAPE)

        if mode == "full":
            self._current_loading_status = {}
        elif mode == "retry":
            for t in (only_titles or []):
                self._current_loading_status.pop(t, None)
        elif mode == "single":
            for t in (only_titles or []):
                self._current_loading_status.pop(t, None)

        self._draw_layout_preview(user, self._current_loading_status, preset=preset)
        self._set_controls_busy(True)
        self.root.bind("<Escape>", self._on_cancel_restore)

        # Drain any stale queue items from an earlier run
        while True:
            try:
                self._restore_queue.get_nowait()
            except queue.Empty:
                break

        close_extra = False if only_titles is not None else bool(self.close_extra_var.get())
        delay = RESTORE_DELAY_SECS if mode == "full" else 0
        self._run_countdown_then_launch(
            deadline=time.time() + max(0, delay),
            user=user,
            preset=preset,
            close_extra=close_extra,
            only_titles=only_titles,
            clamp_to_bounds=clamp_to_bounds,
        )

    def _run_countdown_then_launch(self, deadline, user, preset, close_extra, only_titles, clamp_to_bounds):
        if not self.root.winfo_exists():
            return
        if is_vk_pressed(VK_ESCAPE) and self._restore_cancel_event is not None:
            self._restore_cancel_event.set()
        if self._restore_cancel_event is not None and self._restore_cancel_event.is_set():
            self._finish_restore(False, "Restore cancelled.", {"failed_titles": [], "cancelled": True})
            return

        remaining_secs = deadline - time.time()
        if remaining_secs > 0:
            shown = int(remaining_secs) + 1
            self._set_status(
                f"Restoring {format_profile_label(user, preset)} in {shown}s... (press Esc to cancel)",
                CLR_TEXT_MUTED,
            )
            self._countdown_after = self.root.after(
                100,
                lambda: self._run_countdown_then_launch(
                    deadline, user, preset, close_extra, only_titles, clamp_to_bounds
                ),
            )
            return

        if only_titles and len(only_titles) == 1:
            self._set_status(f"Restoring '{only_titles[0]}'... (press Esc to cancel)", CLR_TEXT_MUTED)
        elif self._restore_mode == "retry":
            self._set_status(f"Retrying {len(only_titles)} failed window(s)... (press Esc to cancel)", CLR_TEXT_MUTED)
        else:
            self._set_status("Restoring windows... (press Esc to cancel)", CLR_TEXT_MUTED)

        cancel_evt = self._restore_cancel_event

        def _worker():
            info = {}

            def _step_cb(title, status):
                self._restore_queue.put(("step", title, status))

            try:
                ok, msg = restore_layout(
                    user,
                    delay_secs=0,
                    step_callback=_step_cb,
                    preset=preset,
                    close_extra_windows=close_extra,
                    only_titles=only_titles,
                    clamp_to_bounds=clamp_to_bounds,
                    cancel_event=cancel_evt,
                    result_info=info,
                )
            except Exception as e:
                ok = False
                msg = f"Unexpected restore error: {e}"
            self._restore_queue.put(("done", ok, msg, info))

        self._restore_thread = threading.Thread(target=_worker, daemon=True)
        self._restore_thread.start()
        self._poll_restore_queue()

    def _poll_restore_queue(self):
        if not self._restore_in_progress or not self.root.winfo_exists():
            return

        # Poll global Esc key so abort works even while CMS / Java holds window focus
        if is_vk_pressed(VK_ESCAPE) and self._restore_cancel_event and not self._restore_cancel_event.is_set():
            self._on_cancel_restore()

        finished_payload = None
        preview_dirty = False

        while True:
            try:
                event = self._restore_queue.get_nowait()
            except queue.Empty:
                break

            kind = event[0]
            if kind == "step":
                _, title, status = event
                if status == "init":
                    self._current_loading_status = {}
                elif title:
                    self._current_loading_status[title] = status
                    if status == "running":
                        self._set_status(f"Restoring '{title}'... (press Esc to cancel)", CLR_TEXT_MUTED)
                preview_dirty = True
            elif kind == "done":
                finished_payload = event[1:]
                break

        if preview_dirty and self._restore_target_user:
            self._draw_layout_preview(
                self._restore_target_user,
                self._current_loading_status,
                preset=self._restore_target_preset,
            )

        if finished_payload is not None:
            ok, msg, info = finished_payload
            self._finish_restore(ok, msg, info)
            return

        self._restore_poll_after = self.root.after(40, self._poll_restore_queue)

    def _on_cancel_restore(self, _event=None):
        if not self._restore_in_progress:
            return
        if self._restore_cancel_event is not None:
            self._restore_cancel_event.set()
        self._set_status("Cancelling restore...", CLR_STATUS_WARN)
        self.btn_restore.config(text="Cancelling...", state="disabled")

    def _finish_restore(self, ok, msg, info):
        if self._restore_poll_after is not None:
            try:
                self.root.after_cancel(self._restore_poll_after)
            except Exception:
                pass
            self._restore_poll_after = None

        if self._countdown_after is not None:
            try:
                self.root.after_cancel(self._countdown_after)
            except Exception:
                pass
            self._countdown_after = None

        try:
            self.root.unbind("<Escape>")
        except Exception:
            pass

        self._restore_in_progress = False
        info = info or {}
        failed_titles = list(info.get("failed_titles") or [])
        moved_titles = set(info.get("moved") or [])
        cancelled = bool(info.get("cancelled"))
        context = (self._restore_target_user, self._restore_target_preset)

        if self._restore_mode == "full":
            self._last_failed_modules = failed_titles
            self._last_failed_context = context if failed_titles else None
        elif self._restore_mode == "retry":
            self._last_failed_modules = failed_titles
            self._last_failed_context = context if failed_titles else None
        elif self._restore_mode == "single":
            if self._last_failed_context == context:
                remaining = [t for t in self._last_failed_modules if t not in moved_titles]
                for t in failed_titles:
                    if t not in remaining:
                        remaining.append(t)
                self._last_failed_modules = remaining
                if not remaining:
                    self._last_failed_context = None
            elif failed_titles:
                self._last_failed_modules = failed_titles
                self._last_failed_context = context

        colour = CLR_STATUS_OK if ok else (CLR_STATUS_WARN if cancelled else CLR_STATUS_ERR)
        self._set_status(msg, colour)
        self.status_dot.config(fg=colour)
        self._set_controls_busy(False)
        self._draw_layout_preview(
            self._selected_user,
            self._current_loading_status,
            preset=self._selected_preset,
        )

    def _on_close_app(self):
        if self._restore_cancel_event is not None:
            self._restore_cancel_event.set()
        self._preview_tooltip.destroy()
        self.root.destroy()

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