"""Offline Windows checks. The browser suite is separate and runs under Playwright."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Run this check on Windows.")
    names = ["test_win_provider", "test_windows", "test_windows_documents", "test_core", "test_import_history", "test_provider_failure"]
    names.extend(["test_windows_update", "test_live_run", "test_action_facts", "test_tool_timing"])
    # WebKit is exercised in the macOS suite. The Windows application uses WebView2.
    names.extend("test_schedules.LocalSchedules.test_" + name for name in (
        "create_confirm_repeat_and_reopen", "pause_resume_interval_busy_and_wake",
        "concurrent_confirmation_and_timer", "daily_wall_clock", "invalid_and_disappearing_folder"))
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
