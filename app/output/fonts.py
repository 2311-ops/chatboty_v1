"""Font availability check for the PDF export template (Times New Roman with
a documented Liberation Serif fallback, since proprietary fonts are never
bundled into the repository)."""

import shutil
import subprocess


def check_font_status() -> dict:
    fc_list = shutil.which("fc-list")
    if not fc_list:
        return {
            "fontconfig_available": False,
            "times_new_roman_available": False,
            "fallback_font": "Liberation Serif",
            "using_fallback": True,
        }
    try:
        result = subprocess.run([fc_list], capture_output=True, text=True, timeout=10)
        output = result.stdout
        has_times = "Times New Roman" in output
        has_liberation = "Liberation Serif" in output
        return {
            "fontconfig_available": True,
            "times_new_roman_available": has_times,
            "fallback_font": "Liberation Serif",
            "using_fallback": (not has_times) and has_liberation,
        }
    except Exception:
        return {
            "fontconfig_available": False,
            "times_new_roman_available": False,
            "fallback_font": "Liberation Serif",
            "using_fallback": True,
        }
