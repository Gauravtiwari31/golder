"""Everything that differs between Windows and macOS. Both modules offer the same names:

Mount                                   the drive: check(), places(), default_place(), start(), stop(), alive
save_key, load_key, forget_key          the vault key, readable only by this user on this computer
autostart_on, set_autostart             start at login
lock_file, message, open_folder         small helpers
prepare, start_tray, start_window       the desktop shell
NFC_NAMES, keep_local(path)             how the system's file manager treats file names and its own files
"""
import sys

if sys.platform == "win32":
    from .windows import *  # noqa: F401,F403
elif hasattr(sys, "getandroidapilevel"):
    from .android import *  # noqa: F401,F403
else:
    from .mac import *      # noqa: F401,F403
