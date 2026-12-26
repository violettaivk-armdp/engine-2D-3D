"""Lossless float32 instance serialization, with an optional compiled loop."""

from __future__ import annotations

import os
from array import array

MODES = {"none": 0, "wave_y": 1, "wave_x": 2, "radial_pulse": 3}


def pack_render_instances_python(instances, rows, variants):
    payload = array("f")
    extend = payload.extend
    runs = []
    for index, instance in enumerate(instances):
        t, d = instance.transform, instance.deformation
        variant = variants[instance.asset_id] if d.mode == "none" else "general"
        if runs and runs[-1][0] == variant:
            runs[-1][2] += 1
        else:
            runs.append([variant, index, 1])
        extend(
            (
                t.a,
                t.c,
                t.tx,
                t.b,
                t.d,
                t.ty,
                instance.opacity,
                MODES[d.mode],
                d.amplitude,
                d.frequency,
                d.phase,
                d.time,
                d.origin.x,
                d.origin.y,
                rows[instance.asset_id],
            )
        )
    return payload.tobytes(), runs


def select_instance_packer():
    # Older prebuilt extensions remain usable: absence of the new optional loop
    # selects the byte-identical Python serializer, not a lower-quality renderer.
    if (
        os.environ.get("TRUEVIOLET_BACKEND", "auto").strip().lower() == "python"
        or os.environ.get("TRUEVIOLET_DISABLE_NATIVE") == "1"
    ):
        return pack_render_instances_python
    try:
        from . import vector_geometry_core
    except ImportError:
        return pack_render_instances_python
    return getattr(
        vector_geometry_core, "pack_render_instances_native", pack_render_instances_python
    )
