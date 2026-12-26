"""GPU-side direct Bezier SDF compute shader and source-segment packing."""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
from struct import pack, unpack

from .sdf import DistanceField

from .path import ClosePath, CubicTo, LineTo, MoveTo, QuadraticTo, VectorPath
from .primitives import Vector2


@dataclass(frozen=True, slots=True)
class GPUSegment:
    """One original path segment encoded without tessellation."""
    kind: int
    p0: Vector2
    p1: Vector2
    p2: Vector2
    p3: Vector2
    closed: bool = False

    def to_std430(self) -> bytes:
        """Pack the 48-byte std430 record consumed by the compute shader."""
        return pack("<8f4i", self.p0.x, self.p0.y, self.p1.x, self.p1.y,
                    self.p2.x, self.p2.y, self.p3.x, self.p3.y,
                    self.kind, int(self.closed), 0, 0)


def pack_path_segments(path: VectorPath) -> tuple[GPUSegment, ...]:
    """Preserve source lines/Bezier curves; explicitly encode close edges."""
    result: list[GPUSegment] = []
    current: Vector2 | None = None
    start: Vector2 | None = None
    contour_start = 0
    for command in path.commands:
        if isinstance(command, MoveTo):
            current = start = command.point
            contour_start = len(result)
        elif isinstance(command, ClosePath):
            if current is not None and start is not None and current != start:
                zero = Vector2(0.0, 0.0)
                result.append(GPUSegment(1, current, start, zero, zero))
            for index in range(contour_start, len(result)):
                result[index] = replace(result[index], closed=True)
            contour_start = len(result)
            current = start
        elif isinstance(command, LineTo):
            assert current is not None
            zero = Vector2(0.0, 0.0)
            result.append(GPUSegment(1, current, command.point, zero, zero))
            current = command.point
        elif isinstance(command, QuadraticTo):
            assert current is not None
            zero = Vector2(0.0, 0.0)
            result.append(GPUSegment(2, current, command.control, command.end, zero))
            current = command.end
        elif isinstance(command, CubicTo):
            assert current is not None
            result.append(GPUSegment(3, current, command.control1, command.control2, command.end))
            current = command.end
    return tuple(result)


GPU_CURVE_SDF_COMPUTE_GLSL = r'''#version 430 core
layout(local_size_x=8, local_size_y=8) in;
struct Segment { vec4 p01; vec4 p23; ivec4 meta; };
layout(std430,binding=0) readonly buffer SegmentBuffer { Segment segments[]; };
layout(std430,binding=1) writeonly buffer DistanceBuffer { float result[]; };
uniform ivec2 u_size;
uniform int u_segment_count;
uniform vec2 u_origin;
uniform float u_scale;
uniform int u_fill_rule; // 0 non_zero, 1 even_odd
vec2 curve(Segment s,float t) {
 vec2 p0=s.p01.xy,p1=s.p01.zw,p2=s.p23.xy,p3=s.p23.zw; float q=1.0-t;
 if(s.meta.x==1) return mix(p0,p1,t);
 if(s.meta.x==2) return q*q*p0+2.0*q*t*p1+t*t*p2;
 return q*q*q*p0+3.0*q*q*t*p1+3.0*q*t*t*p2+t*t*t*p3;
}
vec2 deriv(Segment s,float t) {
 vec2 p0=s.p01.xy,p1=s.p01.zw,p2=s.p23.xy,p3=s.p23.zw; float q=1.0-t;
 if(s.meta.x==1) return p1-p0;
 if(s.meta.x==2) return 2.0*(q*(p1-p0)+t*(p2-p1));
 return 3.0*(q*q*(p1-p0)+2.0*q*t*(p2-p1)+t*t*(p3-p2));
}
vec2 deriv2(Segment s,float t) {
 vec2 p0=s.p01.xy,p1=s.p01.zw,p2=s.p23.xy,p3=s.p23.zw;
 if(s.meta.x==1) return vec2(0);
 if(s.meta.x==2) return 2.0*(p2-2.0*p1+p0);
 return 6.0*((1.0-t)*(p2-2.0*p1+p0)+t*(p3-2.0*p2+p1));
}
float distanceToCurve(vec2 p,Segment s) {
 float best=1e30,tBest=0.0;
 for(int i=0;i<=32;i++){ float t=float(i)/32.0; vec2 d=p-curve(s,t); float d2=dot(d,d); if(d2<best){best=d2;tBest=t;} }
 float t=tBest;
 for(int i=0;i<8;i++){vec2 c=curve(s,t),d=deriv(s,t);float den=dot(d,d)+dot(c-p,deriv2(s,t));if(abs(den)<1e-9)break;t=clamp(t-dot(c-p,d)/den,0.0,1.0);}
 vec2 d=p-curve(s,t);best=min(best,dot(d,d)); d=p-curve(s,0.0);best=min(best,dot(d,d));d=p-curve(s,1.0);best=min(best,dot(d,d));return sqrt(max(best,0.0));
}
int crossings(vec2 p,Segment s) {
 int w=0; float ta=0.0; vec2 a=curve(s,0.0);
 // Bounded interval subdivision; half-open intervals handle shared endpoints.
 for(int i=1;i<=64;i++){float tb=float(i)/64.0;vec2 b=curve(s,tb);bool span=(a.y<=p.y&&p.y<b.y)||(b.y<=p.y&&p.y<a.y);
 if(span){float lo=ta,hi=tb;bool up=b.y>a.y;for(int j=0;j<20;j++){float m=(lo+hi)*0.5;if((curve(s,m).y<p.y)==up)lo=m;else hi=m;}if(curve(s,(lo+hi)*0.5).x>p.x)w+=up?1:-1;}
 ta=tb;a=b;}return w;
}
void main(){ivec2 px=ivec2(gl_GlobalInvocationID.xy);if(any(greaterThanEqual(px,u_size)))return;
 vec2 p=u_origin+(vec2(px)+vec2(0.5))/u_scale;float d=1e30;int w=0;
 for(int i=0;i<u_segment_count;i++){d=min(d,distanceToCurve(p,segments[i]));if(segments[i].meta.y!=0)w+=crossings(p,segments[i]);}
 bool inside=u_fill_rule==0?(w!=0):((abs(w)&1)!=0);result[px.y*u_size.x+px.x]=(inside?-d:d)*u_scale;}
'''

def rasterize_gpu(path: VectorPath, *, context, width: int, height: int,
                  scale: float = 1.0, origin: Vector2 = Vector2(0, 0)) -> DistanceField:
    """Dispatch the SDF compute shader and read distances back to engine values.

    Requires a caller-owned ModernGL context supporting OpenGL 4.3. The caller
    owns that context and reserves storage bindings 0/1 for this operation.
    Compilation/dispatch failures propagate; no silent CPU fallback occurs.
    Temporary programs and buffers are released even when dispatch fails.
    The numerical GPU approximation is not the CPU geometry oracle.
    """
    if not isinstance(width, int) or not isinstance(height, int) or width < 1 or height < 1:
        raise ValueError("width and height must be positive integers")
    if not isfinite(scale) or scale <= 0:
        raise ValueError("scale must be finite and positive")
    if context.version_code < 430:
        raise RuntimeError("SDF compute requires OpenGL 4.3 or newer")
    segments = pack_path_segments(path)
    if not segments:
        return DistanceField(width, height, 1, (float("inf"),) * (width*height), "sdf", scale)
    resources = []
    try:
        program = context.compute_shader(GPU_CURVE_SDF_COMPUTE_GLSL)
        resources.append(program)
        source = context.buffer(b"".join(segment.to_std430() for segment in segments))
        resources.append(source)
        output = context.buffer(reserve=width*height*4)
        resources.append(output)
        source.bind_to_storage_buffer(0)
        output.bind_to_storage_buffer(1)
        program["u_size"].value = (width, height)
        program["u_segment_count"].value = len(segments)
        program["u_origin"].value = (origin.x, origin.y)
        program["u_scale"].value = scale
        program["u_fill_rule"].value = int(path.fill_rule == "even_odd")
        program.run(group_x=(width+7)//8, group_y=(height+7)//8)
        context.memory_barrier()
        values = unpack(f"<{width*height}f", output.read())
        return DistanceField(width, height, 1, values, "sdf", scale)
    finally:
        for resource in reversed(resources):
            resource.release()


__all__ = ["GPUSegment", "GPU_CURVE_SDF_COMPUTE_GLSL", "pack_path_segments", "rasterize_gpu"]
