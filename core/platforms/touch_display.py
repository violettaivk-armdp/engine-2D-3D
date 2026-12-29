"""Optional Android display metrics with no mandatory Java bridge dependency."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TouchDisplay:
    density: float | None = None
    safe_area: tuple[float, float, float, float] = (0, 0, 0, 0)
    source: str = "adaptive-fallback"


def android_touch_display():
    """Best effort. Pydroid/custom hosts may lack PythonActivity or PyJNIus.

    Fallback uses adaptive sizing; the application also exposes explicit density
    and inset overrides. Insets are physical pixels in left/top/right/bottom order.
    """
    try:
        from jnius import autoclass
    except ImportError:
        return TouchDisplay()
    for name in ("org.kivy.android.PythonActivity", "org.renpy.android.PythonActivity"):
        try:
            activity = autoclass(name).mActivity
            density = float(activity.getResources().getDisplayMetrics().density)
            safe = (0, 0, 0, 0)
            try:
                window_insets = activity.getWindow().getDecorView().getRootWindowInsets()
                if window_insets is not None:
                    safe = tuple(
                        float(getattr(window_insets, "getSystemWindowInset" + side)())
                        for side in ("Left", "Top", "Right", "Bottom")
                    )
            except Exception:
                pass  # old Android API; density is still usable
            if 0.5 <= density <= 8:
                return TouchDisplay(density, safe, "android-display-metrics")
        except Exception:
            continue
    return TouchDisplay()
