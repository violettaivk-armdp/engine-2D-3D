"""Painter-ordered heterogeneous vector instancing, OpenGL 3.3 / GLES 3.0.

A float data texture holds ORIGINAL Bezier controls, not rasterized shapes or
polylines. Each instance addresses its own row. Each adjacent shader-family run is one
instanced draw and retains painter order across different assets.
Original curve equations are shared with the single-asset driver. Strict identity
guards select algebraically equivalent primitive evaluators; arbitrary paths
retain the original general shader. Only adjacent shader-family runs are grouped.
"""

from __future__ import annotations

import ctypes
from array import array
from typing import Any


def rectangle_bounds(segments):
    """Recognize ONLY an actual four-edge axis-aligned rectangular contour."""
    if len(segments) != 4 or any(s.kind != 1 or not s.closed for s in segments):
        return None
    points = [(s.p0.x, s.p0.y) for s in segments]
    if any(s.p1 != segments[(i + 1) % 4].p0 for i, s in enumerate(segments)):
        return None
    xs, ys = sorted({p[0] for p in points}), sorted({p[1] for p in points})
    if len(xs) != 2 or len(ys) != 2 or len(set(points)) != 4:
        return None
    if any(s.p0.x != s.p1.x and s.p0.y != s.p1.y for s in segments):
        return None
    return xs[0], ys[0], xs[1], ys[1]


def symmetric_cubic_disc(segments):
    """Strict identity test for the four original symmetric cubic quadrants.

    This is NOT a circle test: the kappa Bezier shape is retained, including its
    deviation from a mathematical circle. Any edited control disables the path.
    """
    k = 0.5522847498
    controls = (
        (1, 0, 1, k, k, 1, 0, 1),
        (0, 1, -k, 1, -1, k, -1, 0),
        (-1, 0, -1, -k, -k, -1, 0, -1),
        (0, -1, k, -1, 1, -k, 1, 0),
    )
    return len(segments) == 4 and all(
        s.kind == 3
        and s.closed
        and (s.p0.x, s.p0.y, s.p1.x, s.p1.y, s.p2.x, s.p2.y, s.p3.x, s.p3.y) == p
        for s, p in zip(segments, controls)
    )


def rectangular_contours(segments):
    """Recognize separate ORIGINAL four-line contours; never merge their edges."""
    return (
        bool(segments)
        and len(segments) % 4 == 0
        and all(
            rectangle_bounds(segments[i : i + 4]) is not None for i in range(0, len(segments), 4)
        )
    )


ATLAS_WIDTH = 256  # 4 style/bounds texels + 3 * 64 original-segment texels


def batch_shader_sources(
    vertex: str, fragment: str, uniform_vectors: int = 0, variant: str = "general"
) -> tuple[str, str]:
    """Share curve solvers; specialize strictly recognized original geometry."""
    vertex = vertex.replace(
        "uniform vec4 uBounds;",
        """
layout(location=6) in float iAssetRow;
uniform highp sampler2D uAssetData;
flat out int vAssetRow;
flat out vec4 vStyle;
flat out vec4 vFillColor;
flat out vec4 vStrokeColor;
flat out vec4 vRectangle;
""",
    )
    vertex = vertex.replace(
        "    vec2 uv=aPosition*0.5+0.5;",
        """
    int row=int(iAssetRow+0.5);
    vAssetRow=row;
    vec4 uBounds=texelFetch(uAssetData,ivec2(0,row),0);
    vFillColor=texelFetch(uAssetData,ivec2(1,row),0);
    vStrokeColor=texelFetch(uAssetData,ivec2(2,row),0);
    vStyle=texelFetch(uAssetData,ivec2(3,row),0);
    vRectangle=texelFetch(uAssetData,ivec2(255,row),0);
    vec2 uv=aPosition*0.5+0.5;""",
    )
    start = fragment.index("uniform vec4 uBounds;")
    end = fragment.index("vec2 pointAt(")
    fragment = (
        fragment[:start]
        + """
uniform highp sampler2D uAssetData;
flat in int vAssetRow;
flat in vec4 vStyle;
flat in vec4 vFillColor;
flat in vec4 vStrokeColor;
flat in vec4 vRectangle;
#define uSegmentCount int(vStyle.x+0.5)
#define uFillRule int(vStyle.y+0.5)
#define uStrokeWidth vStyle.z
#define uHasFill (int(vStyle.w+0.5)&1)
#define uHasStroke ((int(vStyle.w+0.5)>>1)&1)
#define uFillColor vFillColor
#define uGradientGeometry texelFetch(uAssetData,ivec2(250,vAssetRow),0)
#define uGradientLight texelFetch(uAssetData,ivec2(251,vAssetRow),0)
#define uGradientDark texelFetch(uAssetData,ivec2(252,vAssetRow),0)
#define uGradientMeta texelFetch(uAssetData,ivec2(253,vAssetRow),0)
#define uStrokeColor vStrokeColor
vec4 segmentP01(int i) {return texelFetch(uAssetData,ivec2(4+3*i,vAssetRow),0);}
vec4 segmentP23(int i) {return texelFetch(uAssetData,ivec2(5+3*i,vAssetRow),0);}
int segmentKind(int i) {return int(texelFetch(uAssetData,ivec2(6+3*i,vAssetRow),0).x+0.5);}
"""
        + fragment[end:]
    )
    for source, target in [
        ("uP01[i]", "segmentP01(i)"),
        ("uP23[i]", "segmentP23(i)"),
        ("uKind[i]", "segmentKind(i)"),
    ]:
        fragment = fragment.replace(source, target)
    fragment = fragment.replace(
        "    if(int(vDeform.x+0.5)==0) {",
        """
    if(int(vDeform.x+0.5)==0 && (int(vStyle.w+0.5)&8)!=0) {
        // Reflection maps the nearest original quadrant to the first quadrant.
        // Evaluate the SAME cubic, not length(p)-radius (which changes the shape).
        vec2 p=abs(vPathPoint);
        vec2 p0=vec2(1.0,0.0), p1=vec2(1.0,0.5522847498);
        vec2 p2=vec2(0.5522847498,1.0), p3=vec2(0.0,1.0);
        d=sqrt(max(cubicDist2(p,p0,p1,p2,p3),0.0));
        winding=cubicCrossings(p,p0,p1,p2,p3);
    } else if(int(vDeform.x+0.5)==0 && (int(vStyle.w+0.5)&4)!=0) {
        // Algebraically identical distance to the original four line segments.
        vec2 center=(vRectangle.xy+vRectangle.zw)*0.5;
        vec2 halfSize=(vRectangle.zw-vRectangle.xy)*0.5;
        vec2 q=abs(vPathPoint-center)-halfSize;
        float sd=length(max(q,vec2(0.0)))+min(max(q.x,q.y),0.0);
        d=abs(sd); winding=sd<0.0?1:0;
    } else if(int(vDeform.x+0.5)==0) {""",
    )
    if variant != "general":
        main = fragment.index("void main()")
        coverage = fragment.index("    bool inside=", main)
        bodies = {
            "rect": """void main() {
    vec2 center=(vRectangle.xy+vRectangle.zw)*0.5;
    vec2 halfSize=(vRectangle.zw-vRectangle.xy)*0.5;
    vec2 q=abs(vPathPoint-center)-halfSize;
    float sd=length(max(q,vec2(0.0)))+min(max(q.x,q.y),0.0);
    float d=abs(sd); int winding=sd<0.0?1:0;
""",
            "disc": """void main() {
    vec2 p=abs(vPathPoint);
    vec2 p0=vec2(1.0,0.0), p1=vec2(1.0,0.5522847498);
    vec2 p2=vec2(0.5522847498,1.0), p3=vec2(0.0,1.0);
    float d=sqrt(max(cubicDist2(p,p0,p1,p2,p3),0.0));
    int winding=cubicCrossings(p,p0,p1,p2,p3);
""",
            "rects": """void main() {
    float d=1e30; int winding=0;
    for(int i=0;i<uSegmentCount;i+=4) {
        vec4 a=segmentP01(i), b=segmentP01(i+2);
        vec2 lo=min(min(a.xy,a.zw),min(b.xy,b.zw));
        vec2 hi=max(max(a.xy,a.zw),max(b.xy,b.zw));
        vec2 q=abs(vPathPoint-(lo+hi)*0.5)-(hi-lo)*0.5;
        float sd=length(max(q,vec2(0.0)))+min(max(q.x,q.y),0.0);
        d=min(d,abs(sd));
        vec2 e=a.zw-a.xy, f=b.xy-a.zw;
        if(sd<0.0) winding+=(e.x*f.y-e.y*f.x)>0.0?1:-1;
    }
""",
            "line": """void main() {
    float best=1e30; int winding=0;
    for(int i=0;i<uSegmentCount;i++) {
        vec4 a=segmentP01(i);
        best=min(best,lineDist2(vPathPoint,a.xy,a.zw));
        if(uHasFill!=0) winding+=lineCrossing(vPathPoint,a.xy,a.zw);
    }
    float d=sqrt(max(best,0.0));
""",
        }
        if variant == "simple":
            rect = (
                bodies["rect"]
                .split("void main() {", 1)[1]
                .replace("float d=", "d=")
                .replace("int winding=", "winding=")
            )
            disc = (
                bodies["disc"]
                .split("void main() {", 1)[1]
                .replace("float d=", "d=")
                .replace("int winding=", "winding=")
            )
            bodies["simple"] = (
                "void main() {\n    float d; int winding;\n"
                "    if((int(vStyle.w+0.5)&4)!=0) {" + rect + "\n    } else {" + disc + "\n    }\n"
            )
        fragment = fragment[:main] + bodies[variant] + fragment[coverage:]
    if uniform_vectors:
        vertex = vertex.replace(
            "flat out int vAssetRow;", "flat out int vAssetRow;\nflat out int vSegmentBase;"
        )
        vertex = vertex.replace(
            "    vAssetRow=row;",
            "    vAssetRow=row;\n    vSegmentBase=int(texelFetch(uAssetData,ivec2(254,row),0).x+0.5);",
        )
        fragment = fragment.replace(
            "flat in int vAssetRow;",
            "flat in int vAssetRow;\nflat in int vSegmentBase;\nlayout(std140) uniform BatchSegments { vec4 uBatchSegments["
            + str(uniform_vectors)
            + "]; };",
        )
        for old, new in (
            ("texelFetch(uAssetData,ivec2(4+3*i,vAssetRow),0)", "uBatchSegments[vSegmentBase+3*i]"),
            (
                "texelFetch(uAssetData,ivec2(5+3*i,vAssetRow),0)",
                "uBatchSegments[vSegmentBase+3*i+1]",
            ),
            (
                "texelFetch(uAssetData,ivec2(6+3*i,vAssetRow),0)",
                "uBatchSegments[vSegmentBase+3*i+2]",
            ),
        ):
            fragment = fragment.replace(old, new)
    return vertex, fragment


class OrderedVectorBatchGPU:
    """Context-local resources. No GL imports or native binary dependency."""

    def __init__(self, gl: Any, vertex: str, fragment: str, profile: str, resources) -> None:
        self.gl = gl
        version = gl.glGetString(gl.GL_VERSION).decode() if profile == "desktop330" else "0.0"
        self.base_instance = (
            profile == "desktop330"
            and tuple(int(v) for v in version.split()[0].split(".")[:2]) >= (4, 2)
            and bool(getattr(gl, "glDrawArraysInstancedBaseInstance", None))
        )
        self.program = self.vao = self.quad = self.instances = self.texture = (
            self.segment_buffer
        ) = 0
        vectors = 3 * sum(len(s) for s in {r.segment_data for r in resources.values()})
        limit = int(gl.glGetIntegerv(gl.GL_MAX_UNIFORM_BLOCK_SIZE)) // 16
        self.uniform_vectors = vectors if vectors <= limit else 0
        self.resource_key = tuple((name, id(r)) for name, r in resources.items())
        from .instance_stream import select_instance_packer

        self._pack_instances = select_instance_packer()
        self._schedule_instances = None
        from .instance_stream import pack_render_instances_python
        if self._pack_instances is not pack_render_instances_python:
            from . import vector_geometry_core
            self._schedule_instances = getattr(vector_geometry_core, "schedule_render_instances_native", None)
        self._stream_cache = []
        self._last_instances = None
        self._last_stream = None
        self._asset_key: tuple = ()
        self.rows: dict[str, int] = {}
        self.locations: dict[str, dict[str, int]] = {}
        self.programs: dict[str, int] = {}
        self.variants: dict[str, str] = {}
        from fuse.vector_core.glsl_library import compile_program

        try:
            for variant in ("general", "simple", "line", "rects"):
                vs, fs = batch_shader_sources(vertex, fragment, self.uniform_vectors, variant)
                if profile == "desktop330":

                    def desktop(source):
                        return (
                            source.replace("#version 300 es", "#version 330 core")
                            .replace("precision highp float;\n", "")
                            .replace("precision highp int;\n", "")
                            .replace("uniform highp sampler2D", "uniform sampler2D")
                        )

                    vs, fs = desktop(vs), desktop(fs)
                program = int(compile_program(vs, fs, "aPosition", gl))
                self.programs[variant] = program
                self.locations[variant] = {
                    name: int(gl.glGetUniformLocation(program, name))
                    for name in ("uViewport", "uPan", "uZoom", "uAssetData")
                }
                if self.uniform_vectors:
                    block = int(gl.glGetUniformBlockIndex(program, "BatchSegments"))
                    if block != int(gl.GL_INVALID_INDEX):
                        gl.glUniformBlockBinding(program, block, 0)
            self.program = self.programs["general"]
            self.vao = self._gen(gl.glGenVertexArrays)
            self.quad = self._gen(gl.glGenBuffers)
            self.instances = self._gen(gl.glGenBuffers)
            self.texture = self._gen(gl.glGenTextures)
            if self.uniform_vectors:
                self.segment_buffer = self._gen(gl.glGenBuffers)
            gl.glBindVertexArray(self.vao)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.quad)
            quad = array("f", (-1, -1, 1, -1, -1, 1, 1, 1)).tobytes()
            gl.glBufferData(gl.GL_ARRAY_BUFFER, len(quad), quad, gl.GL_STATIC_DRAW)
            gl.glEnableVertexAttribArray(0)
            gl.glVertexAttribPointer(0, 2, gl.GL_FLOAT, gl.GL_FALSE, 0, None)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.instances)
            gl.glBufferData(gl.GL_ARRAY_BUFFER, 0, None, gl.GL_STREAM_DRAW)
            for loc, size, offset in (
                (1, 3, 0),
                (2, 3, 12),
                (3, 1, 24),
                (4, 4, 28),
                (5, 3, 44),
                (6, 1, 56),
            ):
                gl.glEnableVertexAttribArray(loc)
                gl.glVertexAttribPointer(
                    loc, size, gl.GL_FLOAT, gl.GL_FALSE, 60, ctypes.c_void_p(offset)
                )
                gl.glVertexAttribDivisor(loc, 1)
            gl.glBindVertexArray(0)
        except Exception:
            self.close()
            raise

    @staticmethod
    def _gen(function):
        value = function(1)
        if hasattr(value, "__len__"):
            value = value[0]
        return int(value)

    def _upload_assets(self, resources):
        key = tuple((name, id(resource)) for name, resource in resources.items())
        if key == self._asset_key:
            return
        self._stream_cache.clear()
        gl = self.gl
        max_size = int(gl.glGetIntegerv(gl.GL_MAX_TEXTURE_SIZE))
        if len(key) > max_size or ATLAS_WIDTH > max_size:
            raise ValueError("vector asset data texture exceeds GL_MAX_TEXTURE_SIZE")
        data = array("f")
        geometry_data = array("f")
        geometry_offsets = {}
        rows = {}
        for row, (name, resource) in enumerate(resources.items()):
            rows[name] = row
            b = resource.bounds
            rect = rectangle_bounds(resource.segment_data)
            disc = symmetric_cubic_disc(resource.segment_data)
            rects = rectangular_contours(resource.segment_data)
            self.variants[name] = (
                "simple"
                if rect is not None or disc
                else "rects"
                if rects
                else "line"
                if all(s.kind == 1 for s in resource.segment_data)
                else "general"
            )
            values = [
                b.min_x,
                b.min_y,
                b.max_x,
                b.max_y,
                *(resource.fill or (0, 0, 0, 0)),
                *(resource.stroke or (0, 0, 0, 0)),
                len(resource.segment_data),
                int(resource.fill_rule != "non_zero"),
                resource.stroke_width,
                int(resource.fill is not None)
                + 2 * int(resource.stroke is not None)
                + 4 * int(rect is not None)
                + 8 * int(disc)
                + 16 * int(rects),
            ]
            for segment in resource.segment_data:
                values.extend(
                    (
                        segment.p0.x,
                        segment.p0.y,
                        segment.p1.x,
                        segment.p1.y,
                        segment.p2.x,
                        segment.p2.y,
                        segment.p3.x,
                        segment.p3.y,
                        segment.kind,
                        0,
                        0,
                        0,
                    )
                )
            values.extend([0.0] * (ATLAS_WIDTH * 4 - len(values)))
            g = resource.gradient
            if g:
                values[1000:1016] = [*g.geometry, *g.light, *g.dark,
                    1. if g.kind == "linear" else 2., g.midpoint, 0., 0.]
            values[-4:] = rect or (0, 0, 0, 0)
            if resource.segment_data not in geometry_offsets:
                geometry_offsets[resource.segment_data] = len(geometry_data) // 4
                for segment in resource.segment_data:
                    geometry_data.extend(
                        (
                            segment.p0.x,
                            segment.p0.y,
                            segment.p1.x,
                            segment.p1.y,
                            segment.p2.x,
                            segment.p2.y,
                            segment.p3.x,
                            segment.p3.y,
                            segment.kind,
                            0,
                            0,
                            0,
                        )
                    )
            values[-8] = geometry_offsets[resource.segment_data]
            data.extend(values)
        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_NEAREST)
        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_NEAREST)
        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE)
        gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)
        gl.glTexImage2D(
            gl.GL_TEXTURE_2D,
            0,
            gl.GL_RGBA32F,
            ATLAS_WIDTH,
            len(key),
            0,
            gl.GL_RGBA,
            gl.GL_FLOAT,
            data.tobytes(),
        )
        if self.uniform_vectors:
            gl.glBindBuffer(gl.GL_UNIFORM_BUFFER, self.segment_buffer)
            gl.glBufferData(
                gl.GL_UNIFORM_BUFFER,
                len(geometry_data) * 4,
                geometry_data.tobytes(),
                gl.GL_STATIC_DRAW,
            )
        self.rows = rows
        self._asset_key = key

    def draw(self, resources, ordered, viewport, pan, zoom, *, schedule=False):
        if not ordered:
            return
        gl = self.gl
        active = int(gl.glGetIntegerv(gl.GL_ACTIVE_TEXTURE))
        gl.glActiveTexture(gl.GL_TEXTURE0)
        old_texture = int(gl.glGetIntegerv(gl.GL_TEXTURE_BINDING_2D))
        try:
            gl.glBindTexture(gl.GL_TEXTURE_2D, self.texture)
            self._upload_assets(resources)
            if not schedule:
                # Strict painter order: used when the driver's dependency_batches
                # switch is off (TRUEVIOLET_DEPENDENCY_BATCHES=0) or for a caller
                # that passes schedule=False.
                if ordered is not self._last_instances:
                    self._last_stream = self._pack_instances(ordered, self.rows, self.variants)
                    self._last_instances = ordered
                payload, runs = self._last_stream
            else:
                # Retained UI and dynamic world are separate immutable streams.
                # A single last-stream slot made them evict one another every pass.
                projection = (viewport, pan, zoom, schedule)
                stream = None
                for cache_index, (previous, previous_projection, packed) in enumerate(self._stream_cache):
                    if ordered is previous and projection == previous_projection:
                        stream = packed
                        self._stream_cache.append(self._stream_cache.pop(cache_index))
                        break
                if stream is None:
                    scheduled = (self._schedule_instances(ordered, resources, self.variants, viewport, pan, zoom)
                                 if schedule and self._schedule_instances is not None else ordered)
                    stream = self._pack_instances(scheduled, self.rows, self.variants)
                    self._stream_cache.append((ordered, projection, stream))
                    if len(self._stream_cache) > 4:
                        del self._stream_cache[0]
                payload, runs = stream
            if self.uniform_vectors:
                gl.glBindBufferBase(gl.GL_UNIFORM_BUFFER, 0, self.segment_buffer)
            gl.glBindVertexArray(self.vao)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.instances)
            # Without base-instance drawing (every ES 3.0 device) a run that does
            # not start at instance 0 cannot be drawn from one shared buffer
            # without re-pointing six attributes, i.e. six extra driver calls per
            # run. Uploading each run to the front of an orphaned buffer keeps the
            # pointers fixed at VAO creation and costs one call per run instead.
            per_run_upload = not self.base_instance and len(runs) > 1
            if not per_run_upload:
                gl.glBufferData(gl.GL_ARRAY_BUFFER, len(payload), payload, gl.GL_STREAM_DRAW)
            configured = set()
            for variant, start, count in runs:
                gl.glUseProgram(self.programs[variant])
                if variant not in configured:
                    loc = self.locations[variant]
                    gl.glUniform2f(loc["uViewport"], *viewport)
                    gl.glUniform2f(loc["uPan"], *pan)
                    gl.glUniform1f(loc["uZoom"], zoom)
                    gl.glUniform1i(loc["uAssetData"], 0)
                    configured.add(variant)
                if self.base_instance:
                    gl.glDrawArraysInstancedBaseInstance(gl.GL_TRIANGLE_STRIP, 0, 4, count, start)
                else:
                    if per_run_upload:
                        gl.glBufferData(
                            gl.GL_ARRAY_BUFFER, count * 60,
                            payload[start * 60:(start + count) * 60], gl.GL_STREAM_DRAW,
                        )
                    gl.glDrawArraysInstanced(gl.GL_TRIANGLE_STRIP, 0, 4, count)
            return len(runs)
        finally:
            gl.glBindTexture(gl.GL_TEXTURE_2D, old_texture)
            gl.glActiveTexture(active)

    def close(self):
        gl = self.gl
        if self.texture:
            gl.glDeleteTextures(1, [self.texture])
        for buffer in (self.quad, self.instances, self.segment_buffer):
            if buffer:
                gl.glDeleteBuffers(1, [buffer])
        if self.vao:
            gl.glDeleteVertexArrays(1, [self.vao])
        for program in self.programs.values():
            gl.glDeleteProgram(program)
        self.programs.clear()
        self.program = self.vao = self.quad = self.instances = self.texture = (
            self.segment_buffer
        ) = 0
        self.rows.clear()
        self._asset_key = ()
        self._last_instances = self._last_stream = None
        self._stream_cache.clear()
