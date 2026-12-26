"""Instanced OpenGL 3.3 / OpenGL ES 3.0 driver for VectorBatchRenderer.

The driver evaluates the original line/quadratic/cubic segments in a fragment
shader over one bounds quad per asset. Geometry is shared; affine transforms and
opacity are streamed per instance. It intentionally caps one asset at 64 segments
so uniform limits are predictable on ES 3.0-class devices.
"""
from __future__ import annotations

import os
from array import array
from dataclasses import dataclass
from math import isfinite
from time import perf_counter_ns
from typing import Any

from .assets import VectorAsset
from .gpu_sdf import GPUSegment
from .path import Bounds2D
from .procedural_system import VectorInstance

MAX_VECTOR_SEGMENTS = 64
_DEFORM_MODES = {"none": 0.0, "wave_y": 1.0, "wave_x": 2.0, "radial_pulse": 3.0}

_VECTOR_VERTEX_ES = r"""#version 300 es
precision highp float;
layout(location=0) in vec2 aPosition;
layout(location=1) in vec3 iACtx;
layout(location=2) in vec3 iBdty;
layout(location=3) in float iOpacity;
layout(location=4) in vec4 iDeform;
layout(location=5) in vec3 iDeformExtra;
uniform vec4 uBounds;
uniform vec2 uViewport;
uniform vec2 uPan;
uniform float uZoom;
out vec2 vPathPoint;
out float vOpacity;
flat out vec4 vDeform;
flat out vec3 vDeformExtra;
void main() {
    vec2 uv=aPosition*0.5+0.5;
    vec2 local=mix(uBounds.xy,uBounds.zw,uv);
    float amp=abs(iDeform.y);
    local += vec2(aPosition.x<0.0?-amp:amp,aPosition.y<0.0?-amp:amp);
    vec2 world = vec2(local.x*iACtx.x + local.y*iACtx.y + iACtx.z,
                      local.x*iBdty.x + local.y*iBdty.y + iBdty.z);
    vec2 screen = world*uZoom + uPan;
    vec2 ndc = vec2(2.0*screen.x/uViewport.x-1.0, 1.0-2.0*screen.y/uViewport.y);
    gl_Position = vec4(ndc, 0.0, 1.0);
    vPathPoint = local;
    vOpacity = iOpacity;
    vDeform = iDeform;
    vDeformExtra = iDeformExtra;
}
"""

_VECTOR_FRAGMENT_ES = r"""#version 300 es
precision highp float;
precision highp int;
#define MAX_SEGMENTS 64
// Coarse samples + Newton; keeps original Bezier segments (no polyline tessellation).
#define CURVE_SAMPLES 8
#define CURVE_NEWTON 3
#define WIND_SAMPLES 8
#define WIND_REFINE 4
in vec2 vPathPoint;
in float vOpacity;
flat in vec4 vDeform;
flat in vec3 vDeformExtra;
out vec4 fragColor;
uniform vec4 uBounds;
uniform int uSegmentCount;
layout(std140) uniform SegmentData {
    vec4 uP01[MAX_SEGMENTS];
    vec4 uP23[MAX_SEGMENTS];
    int uKind[MAX_SEGMENTS];
};
uniform int uFillRule;
uniform int uHasFill;
uniform int uHasStroke;
uniform vec4 uFillColor;
uniform vec4 uGradientGeometry, uGradientLight, uGradientDark, uGradientMeta;
uniform vec4 uStrokeColor;
uniform float uStrokeWidth;
vec2 pointAt(int i, float t) {
    vec4 a=uP01[i], b=uP23[i]; float q=1.0-t;
    if(uKind[i]==1) return mix(a.xy,a.zw,t);
    if(uKind[i]==2) return q*q*a.xy+2.0*q*t*a.zw+t*t*b.xy;
    return q*q*q*a.xy+3.0*q*q*t*a.zw+3.0*q*t*t*b.xy+t*t*t*b.zw;
}
vec2 derivAt(int i, float t) {
    vec4 a=uP01[i], b=uP23[i]; float q=1.0-t;
    if(uKind[i]==1) return a.zw-a.xy;
    if(uKind[i]==2) return 2.0*(q*(a.zw-a.xy)+t*(b.xy-a.zw));
    return 3.0*(q*q*(a.zw-a.xy)+2.0*q*t*(b.xy-a.zw)+t*t*(b.zw-b.xy));
}
vec2 deriv2At(int i, float t) {
    vec4 a=uP01[i], b=uP23[i];
    if(uKind[i]==1) return vec2(0.0);
    if(uKind[i]==2) return 2.0*(b.xy-2.0*a.zw+a.xy);
    return 6.0*((1.0-t)*(b.xy-2.0*a.zw+a.xy)+t*(b.zw-2.0*b.xy+a.zw));
}
vec2 deformPoint(vec2 p) {
    int mode=int(vDeform.x+0.5);
    float amp=vDeform.y, freq=vDeform.z, phase=vDeform.w+vDeformExtra.x;
    vec2 origin=vDeformExtra.yz;
    if(mode==1) p.y += amp*sin((p.x-origin.x)*freq+phase);
    else if(mode==2) p.x += amp*sin((p.y-origin.y)*freq+phase);
    else if(mode==3) {
        vec2 delta=p-origin; float radius=length(delta);
        if(radius>1e-6) p += normalize(delta)*(amp*sin(radius*freq+phase));
    }
    return p;
}
vec2 deformedPointAt(int i, float t) { return deformPoint(pointAt(i,t)); }
float distanceToLine(int i, vec2 p) {
    vec2 a=deformPoint(uP01[i].xy), b=deformPoint(uP01[i].zw);
    vec2 ab=b-a; float den=dot(ab,ab);
    float t=den>1e-12?clamp(dot(p-a,ab)/den,0.0,1.0):0.0;
    vec2 d=p-(a+ab*t); return sqrt(max(dot(d,d),0.0));
}
float distanceToCurve(int i, vec2 p) {
    float best=1e20, tBest=0.0;
    for(int j=0;j<=CURVE_SAMPLES;j++) {
        float t=float(j)/float(CURVE_SAMPLES);
        vec2 d=p-deformedPointAt(i,t);
        float d2=dot(d,d);
        if(d2<best){best=d2;tBest=t;}
    }
    float t=tBest;
    for(int n=0;n<CURVE_NEWTON;n++) {
        vec2 c=deformedPointAt(i,t);
        // Newton on undeformed derivative (stable enough; deformation is low-frequency).
        vec2 d1=derivAt(i,t);
        float den=dot(d1,d1)+dot(c-p,deriv2At(i,t));
        if(abs(den)<1e-9) break;
        t=clamp(t-dot(c-p,d1)/den,0.0,1.0);
    }
    vec2 d=p-deformedPointAt(i,t);
    best=min(best,dot(d,d));
    d=p-deformedPointAt(i,0.0); best=min(best,dot(d,d));
    d=p-deformedPointAt(i,1.0); best=min(best,dot(d,d));
    return sqrt(max(best,0.0));
}
float distanceToSegment(int i, vec2 p) {
    if(uKind[i]==1) return distanceToLine(i,p);
    return distanceToCurve(i,p);
}
int segmentCrossings(int i, vec2 p) {
    int winding=0;
    if(uKind[i]==1) {
        vec2 a=deformPoint(uP01[i].xy), b=deformPoint(uP01[i].zw);
        bool crosses=(a.y<=p.y && p.y<b.y)||(b.y<=p.y && p.y<a.y);
        if(crosses) {
            float t=(p.y-a.y)/((b.y-a.y)+1e-20);
            if(mix(a.x,b.x,t)>p.x) winding+=(b.y>a.y)?1:-1;
        }
        return winding;
    }
    float ta=0.0; vec2 a=deformedPointAt(i,0.0);
    for(int j=1;j<=WIND_SAMPLES;j++) {
        float tb=float(j)/float(WIND_SAMPLES); vec2 b=deformedPointAt(i,tb);
        bool crosses=(a.y<=p.y && p.y<b.y)||(b.y<=p.y && p.y<a.y);
        if(crosses) {
            float lo=ta, hi=tb; bool upward=b.y>a.y;
            for(int k=0;k<WIND_REFINE;k++) {
                float mid=(lo+hi)*0.5;
                if((deformedPointAt(i,mid).y<p.y)==upward) lo=mid; else hi=mid;
            }
            if(deformedPointAt(i,(lo+hi)*0.5).x>p.x) winding+=upward?1:-1;
        }
        ta=tb; a=b;
    }
    return winding;
}
// ---------------------------------------------------------------------------
// Undeformed instances (all normal drawing): exact evaluation against the
// original segments. No polyline flattening and no tessellation:
//  * line      - exact point/segment projection and exact crossing;
//  * quadratic - exactly degree-elevated to a cubic (lossless);
//  * cubic     - 16-interval parameter scan to pick the basin, then Newton on
//                dot(B(t)-p, B'(t)) = 0 against the true polynomial;
//  * winding   - the curve is split at the roots of y'(t) into monotone pieces
//                and y(t)=p.y is solved on the true polynomial (bisection).
// Segments whose control-point box cannot improve the distance or cannot be
// hit by the +x ray are skipped (exact pruning, convex hull property).
// ---------------------------------------------------------------------------
float lineDist2(vec2 p, vec2 a, vec2 b) {
    vec2 ba=b-a; float den=dot(ba,ba);
    float t=den>1e-20?clamp(dot(p-a,ba)/den,0.0,1.0):0.0;
    vec2 d=p-a-ba*t;
    return dot(d,d);
}
float cubicDist2(vec2 p, vec2 p0, vec2 p1, vec2 p2, vec2 p3) {
    vec2 ca=-p0+3.0*p1-3.0*p2+p3;
    vec2 cb=3.0*(p0-2.0*p1+p2);
    vec2 cc=3.0*(p1-p0);
    float best=1e30; float bt=0.0;
    for(int i=0;i<=16;i++) {
        float t=float(i)*0.0625;
        vec2 d=((ca*t+cb)*t+cc)*t+p0-p;
        float d2=dot(d,d);
        if(d2<best) { best=d2; bt=t; }
    }
    float lo=max(bt-0.0625,0.0), hi=min(bt+0.0625,1.0);
    float t=bt;
    for(int k=0;k<4;k++) {
        vec2 q=((ca*t+cb)*t+cc)*t+p0-p;
        vec2 d1=(3.0*ca*t+2.0*cb)*t+cc;
        vec2 d2v=6.0*ca*t+2.0*cb;
        float f=dot(q,d1);
        float fp=dot(d1,d1)+dot(q,d2v);
        if(fp>1e-9) t=clamp(t-f/fp,lo,hi);
    }
    vec2 q=((ca*t+cb)*t+cc)*t+p0-p;
    return min(best,dot(q,q));
}
int lineCrossing(vec2 p, vec2 a, vec2 b) {
    bool up=(a.y<=p.y && p.y<b.y);
    bool dn=(b.y<=p.y && p.y<a.y);
    if(!(up||dn)) return 0;
    float x=a.x+(p.y-a.y)/(b.y-a.y)*(b.x-a.x);
    return x>p.x ? (up?1:-1) : 0;
}
int cubicCrossings(vec2 p, vec2 p0, vec2 p1, vec2 p2, vec2 p3) {
    vec2 ca=-p0+3.0*p1-3.0*p2+p3;
    vec2 cb=3.0*(p0-2.0*p1+p2);
    vec2 cc=3.0*(p1-p0);
    // Split points: roots of y'(t)=qa t^2+qb t+qc inside (0,1), ascending.
    float qa=3.0*ca.y, qb=2.0*cb.y, qc=cc.y;
    float r0=-1.0, r1=-1.0;
    if(abs(qa)>1e-9) {
        float disc=qb*qb-4.0*qa*qc;
        if(disc>0.0) {
            float s=sqrt(disc);
            float q=-0.5*(qb+(qb>=0.0?s:-s));
            float ra=q/qa;
            float rb=abs(q)>1e-20?qc/q:ra;
            r0=min(ra,rb); r1=max(ra,rb);
        }
    } else if(abs(qb)>1e-9) {
        r0=-qc/qb;
    }
    float ts[4];
    ts[0]=0.0; int m=0;
    if(r0>0.0 && r0<1.0) { m++; ts[m]=r0; }
    if(r1>0.0 && r1<1.0) { m++; ts[m]=r1; }
    ts[m+1]=1.0;
    int w=0;
    float ta=0.0, ya=p0.y;
    for(int i=1;i<=3;i++) {
        if(i>m+1) break;
        float tb=ts[i];
        float yb=(i==m+1)?p3.y:(((ca.y*tb+cb.y)*tb+cc.y)*tb+p0.y);
        bool up=(ya<=p.y && p.y<yb);
        bool dn=(yb<=p.y && p.y<ya);
        if(up||dn) {
            float lo=ta, hi=tb;
            for(int k=0;k<12;k++) {
                float mid=(lo+hi)*0.5;
                float ym=((ca.y*mid+cb.y)*mid+cc.y)*mid+p0.y;
                if((ym<p.y)==up) lo=mid; else hi=mid;
            }
            float t=(lo+hi)*0.5;
            float x=((ca.x*t+cb.x)*t+cc.x)*t+p0.x;
            if(x>p.x) w+=up?1:-1;
        }
        ta=tb; ya=yb;
    }
    return w;
}
void exactField(vec2 p, out float dist, out int winding) {
    float best=1e30; winding=0;
    for(int i=0;i<uSegmentCount;i++) {
        vec4 a=uP01[i]; vec4 b=uP23[i]; int kind=uKind[i];
        vec2 p0=a.xy, p1=a.zw, p2=b.xy, p3=b.zw;
        vec2 lo, hi;
        if(kind==1) {
            lo=min(p0,p1); hi=max(p0,p1);
        } else {
            if(kind==2) {
                vec2 q0=a.xy, q1=a.zw, q2=b.xy;
                p0=q0; p1=q0+(q1-q0)*(2.0/3.0); p2=q2+(q1-q2)*(2.0/3.0); p3=q2;
            }
            lo=min(min(p0,p1),min(p2,p3)); hi=max(max(p0,p1),max(p2,p3));
        }
        vec2 gap=max(max(lo-p,p-hi),vec2(0.0));
        if(dot(gap,gap)<best) {
            float d2=(kind==1)?lineDist2(p,p0,p1):cubicDist2(p,p0,p1,p2,p3);
            best=min(best,d2);
        }
        if(uHasFill!=0 && p.y>=lo.y && p.y<=hi.y && p.x<=hi.x) {
            winding+=(kind==1)?lineCrossing(p,p0,p1):cubicCrossings(p,p0,p1,p2,p3);
        }
    }
    dist=sqrt(max(best,0.0));
}

vec4 gradientColor(vec2 p) {
    if(uGradientMeta.x < .5) return uFillColor;
    vec2 v=uGradientGeometry.zw-uGradientGeometry.xy;
    float t = uGradientMeta.x < 1.5
        ? clamp(dot(p-uGradientGeometry.xy,v)/max(dot(v,v),1e-8),0.,1.)
        : clamp(length((p-uGradientGeometry.xy)/uGradientGeometry.zw),0.,1.);
    float m=uGradientMeta.y;
    return t < m ? mix(uGradientLight,uFillColor,t/m)
                 : mix(uFillColor,uGradientDark,(t-m)/(1.-m));
}
void main() {
    float d=1e20; int winding=0;
    if(int(vDeform.x+0.5)==0) {
        exactField(vPathPoint,d,winding);
    } else {
        for(int i=0;i<uSegmentCount;i++) {
            d=min(d,distanceToSegment(i,vPathPoint));
            if(uHasFill!=0) winding+=segmentCrossings(i,vPathPoint);
        }
    }
    bool inside=uHasFill!=0 && (uFillRule==0?(winding!=0):((abs(winding)%2)!=0));
    float aa=max(fwidth(d),1e-4);
    float signedDistance=inside?-d:d;
    float fillCoverage=uHasFill!=0 ? 1.0-smoothstep(-aa,aa,signedDistance) : 0.0;
    float strokeCoverage=uHasStroke!=0 ? 1.0-smoothstep(0.5*uStrokeWidth-aa,0.5*uStrokeWidth+aa,d) : 0.0;
    vec4 color=vec4(0.0);
    if(uHasFill!=0) {
        vec4 fill=gradientColor(vPathPoint);
        float fa=fillCoverage*fill.a;
        color=vec4(fill.rgb*fa,fa);
    }
    if(uHasStroke!=0) {
        float sa=strokeCoverage*uStrokeColor.a;
        color.rgb=uStrokeColor.rgb*sa+color.rgb*(1.0-sa);
        color.a=sa+color.a*(1.0-sa);
    }
    color*=vOpacity;
    if(color.a<=0.001) discard;
    fragColor=color;
}
"""

# Previous sampled shader of this build. Used only if a driver rejects the exact shader
# above, so a rendering path always exists.
_VECTOR_FRAGMENT_ES_SAMPLED = r"""#version 300 es
precision highp float;
precision highp int;
#define MAX_SEGMENTS 64
// Coarse samples + Newton; keeps original Bezier segments (no polyline tessellation).
#define CURVE_SAMPLES 8
#define CURVE_NEWTON 3
#define WIND_SAMPLES 8
#define WIND_REFINE 4
in vec2 vPathPoint;
in float vOpacity;
flat in vec4 vDeform;
flat in vec3 vDeformExtra;
out vec4 fragColor;
uniform vec4 uBounds;
uniform int uSegmentCount;
layout(std140) uniform SegmentData {
    vec4 uP01[MAX_SEGMENTS];
    vec4 uP23[MAX_SEGMENTS];
    int uKind[MAX_SEGMENTS];
};
uniform int uFillRule;
uniform int uHasFill;
uniform int uHasStroke;
uniform vec4 uFillColor;
uniform vec4 uGradientGeometry, uGradientLight, uGradientDark, uGradientMeta;
uniform vec4 uStrokeColor;
uniform float uStrokeWidth;
vec2 pointAt(int i, float t) {
    vec4 a=uP01[i], b=uP23[i]; float q=1.0-t;
    if(uKind[i]==1) return mix(a.xy,a.zw,t);
    if(uKind[i]==2) return q*q*a.xy+2.0*q*t*a.zw+t*t*b.xy;
    return q*q*q*a.xy+3.0*q*q*t*a.zw+3.0*q*t*t*b.xy+t*t*t*b.zw;
}
vec2 derivAt(int i, float t) {
    vec4 a=uP01[i], b=uP23[i]; float q=1.0-t;
    if(uKind[i]==1) return a.zw-a.xy;
    if(uKind[i]==2) return 2.0*(q*(a.zw-a.xy)+t*(b.xy-a.zw));
    return 3.0*(q*q*(a.zw-a.xy)+2.0*q*t*(b.xy-a.zw)+t*t*(b.zw-b.xy));
}
vec2 deriv2At(int i, float t) {
    vec4 a=uP01[i], b=uP23[i];
    if(uKind[i]==1) return vec2(0.0);
    if(uKind[i]==2) return 2.0*(b.xy-2.0*a.zw+a.xy);
    return 6.0*((1.0-t)*(b.xy-2.0*a.zw+a.xy)+t*(b.zw-2.0*b.xy+a.zw));
}
vec2 deformPoint(vec2 p) {
    int mode=int(vDeform.x+0.5);
    float amp=vDeform.y, freq=vDeform.z, phase=vDeform.w+vDeformExtra.x;
    vec2 origin=vDeformExtra.yz;
    if(mode==1) p.y += amp*sin((p.x-origin.x)*freq+phase);
    else if(mode==2) p.x += amp*sin((p.y-origin.y)*freq+phase);
    else if(mode==3) {
        vec2 delta=p-origin; float radius=length(delta);
        if(radius>1e-6) p += normalize(delta)*(amp*sin(radius*freq+phase));
    }
    return p;
}
vec2 deformedPointAt(int i, float t) { return deformPoint(pointAt(i,t)); }
float distanceToLine(int i, vec2 p) {
    vec2 a=deformPoint(uP01[i].xy), b=deformPoint(uP01[i].zw);
    vec2 ab=b-a; float den=dot(ab,ab);
    float t=den>1e-12?clamp(dot(p-a,ab)/den,0.0,1.0):0.0;
    vec2 d=p-(a+ab*t); return sqrt(max(dot(d,d),0.0));
}
float distanceToCurve(int i, vec2 p) {
    float best=1e20, tBest=0.0;
    for(int j=0;j<=CURVE_SAMPLES;j++) {
        float t=float(j)/float(CURVE_SAMPLES);
        vec2 d=p-deformedPointAt(i,t);
        float d2=dot(d,d);
        if(d2<best){best=d2;tBest=t;}
    }
    float t=tBest;
    for(int n=0;n<CURVE_NEWTON;n++) {
        vec2 c=deformedPointAt(i,t);
        // Newton on undeformed derivative (stable enough; deformation is low-frequency).
        vec2 d1=derivAt(i,t);
        float den=dot(d1,d1)+dot(c-p,deriv2At(i,t));
        if(abs(den)<1e-9) break;
        t=clamp(t-dot(c-p,d1)/den,0.0,1.0);
    }
    vec2 d=p-deformedPointAt(i,t);
    best=min(best,dot(d,d));
    d=p-deformedPointAt(i,0.0); best=min(best,dot(d,d));
    d=p-deformedPointAt(i,1.0); best=min(best,dot(d,d));
    return sqrt(max(best,0.0));
}
float distanceToSegment(int i, vec2 p) {
    if(uKind[i]==1) return distanceToLine(i,p);
    return distanceToCurve(i,p);
}
int segmentCrossings(int i, vec2 p) {
    int winding=0;
    if(uKind[i]==1) {
        vec2 a=deformPoint(uP01[i].xy), b=deformPoint(uP01[i].zw);
        bool crosses=(a.y<=p.y && p.y<b.y)||(b.y<=p.y && p.y<a.y);
        if(crosses) {
            float t=(p.y-a.y)/((b.y-a.y)+1e-20);
            if(mix(a.x,b.x,t)>p.x) winding+=(b.y>a.y)?1:-1;
        }
        return winding;
    }
    float ta=0.0; vec2 a=deformedPointAt(i,0.0);
    for(int j=1;j<=WIND_SAMPLES;j++) {
        float tb=float(j)/float(WIND_SAMPLES); vec2 b=deformedPointAt(i,tb);
        bool crosses=(a.y<=p.y && p.y<b.y)||(b.y<=p.y && p.y<a.y);
        if(crosses) {
            float lo=ta, hi=tb; bool upward=b.y>a.y;
            for(int k=0;k<WIND_REFINE;k++) {
                float mid=(lo+hi)*0.5;
                if((deformedPointAt(i,mid).y<p.y)==upward) lo=mid; else hi=mid;
            }
            if(deformedPointAt(i,(lo+hi)*0.5).x>p.x) winding+=upward?1:-1;
        }
        ta=tb; a=b;
    }
    return winding;
}

vec4 gradientColor(vec2 p) {
    if(uGradientMeta.x < .5) return uFillColor;
    vec2 v=uGradientGeometry.zw-uGradientGeometry.xy;
    float t = uGradientMeta.x < 1.5
        ? clamp(dot(p-uGradientGeometry.xy,v)/max(dot(v,v),1e-8),0.,1.)
        : clamp(length((p-uGradientGeometry.xy)/uGradientGeometry.zw),0.,1.);
    float m=uGradientMeta.y;
    return t < m ? mix(uGradientLight,uFillColor,t/m)
                 : mix(uFillColor,uGradientDark,(t-m)/(1.-m));
}
void main() {
    float d=1e20; int winding=0;
    for(int i=0;i<uSegmentCount;i++) {
        d=min(d,distanceToSegment(i,vPathPoint));
        if(uHasFill!=0) winding+=segmentCrossings(i,vPathPoint);
    }
    bool inside=uHasFill!=0 && (uFillRule==0?(winding!=0):((abs(winding)%2)!=0));
    float aa=max(fwidth(d),1e-4);
    float signedDistance=inside?-d:d;
    float fillCoverage=uHasFill!=0 ? 1.0-smoothstep(-aa,aa,signedDistance) : 0.0;
    float strokeCoverage=uHasStroke!=0 ? 1.0-smoothstep(0.5*uStrokeWidth-aa,0.5*uStrokeWidth+aa,d) : 0.0;
    vec4 color=vec4(0.0);
    if(uHasFill!=0) {
        vec4 fill=gradientColor(vPathPoint);
        float fa=fillCoverage*fill.a;
        color=vec4(fill.rgb*fa,fa);
    }
    if(uHasStroke!=0) {
        float sa=strokeCoverage*uStrokeColor.a;
        color.rgb=uStrokeColor.rgb*sa+color.rgb*(1.0-sa);
        color.a=sa+color.a*(1.0-sa);
    }
    color*=vOpacity;
    if(color.a<=0.001) discard;
    fragColor=color;
}
"""


@dataclass(slots=True)
class OpenGLVectorAsset:
    asset_id: str
    vao: int
    bounds_vbo: int
    instance_vbo: int
    segment_ubo: int
    segment_data: tuple[GPUSegment, ...]
    bounds: Bounds2D
    program: int
    fill: tuple[float, float, float, float] | None
    stroke: tuple[float, float, float, float] | None
    stroke_width: float
    fill_rule: str
    gradient: object = None


class PyOpenGLVectorDriver:
    """Concrete instanced vector driver sharing the renderer's current GL module."""

    def __init__(self, gl_module: Any = None, profile: str = "es300") -> None:
        if gl_module is None:
            try:
                from OpenGL import GL as gl_module
            except ImportError as exc:
                raise RuntimeError("PyOpenGL is required for the OpenGL vector driver") from exc
        self.gl = gl_module
        self.profiler = None
        if profile not in {"es300", "desktop330"}:
            raise ValueError("profile must be 'es300' or 'desktop330'")
        self.profile = profile
        self._program = 0
        self._locations: dict[str, int] = {}
        self._target = 0
        self._viewport = (1, 1)
        self._viewport_origin = (0, 0)
        self._pan = (0.0, 0.0)
        self._zoom = 1.0
        # Uniform values already set on the (single, driver-owned) program. The
        # same value is never sent twice; PyOpenGL calls are the dominant CPU
        # cost of a frame with many small draw groups.
        self._uniform_cache: dict[str, Any] = {}
        # Resource whose segment arrays currently sit in the program uniforms.
        self._segments_owner: Any = None
        # Immutable per-asset uniform tuples, built once instead of per draw.
        self._segment_cache: dict[int, tuple[Any, tuple, tuple, tuple]] = {}
        self._segment_binding = 0
        self._in_batch = False
        self._saved_blend: tuple[bool, tuple[int, ...] | None] = (False, None)
        self.fast_shader = True
        self.heterogeneous_batches = True
        # On by default: every extra program/draw run costs a fixed number of
        # PyOpenGL calls on the CPU. llvmpipe timing hides that cost because its
        # "GPU" work is the same CPU, so an llvmpipe A/B cannot judge this switch.
        # The scheduler only reorders fragments whose conservative screen bounds
        # are disjoint. TRUEVIOLET_DEPENDENCY_BATCHES=0 restores strict order.
        self.dependency_batches = os.environ.get("TRUEVIOLET_DEPENDENCY_BATCHES", "1") != "0"
        self._ordered_gpu = None
        # Optional opt-in timing buckets used by the frame-budget benchmark.
        # None keeps normal rendering free of per-stage clock reads.
        self._profile_draw_timings_ns: dict[str, int] | None = None

    def set_render_state(self, target: Any, viewport: tuple[int, int], pan: tuple[float, float], zoom: float, viewport_origin: tuple[int, int] = (0, 0)) -> None:
        if len(viewport) != 2 or viewport[0] < 1 or viewport[1] < 1:
            raise ValueError("viewport dimensions must be positive")
        if len(viewport_origin) != 2:
            raise ValueError("viewport origin must contain two coordinates")
        if not all(isfinite(v) for v in (*pan, zoom)) or zoom <= 0:
            raise ValueError("camera pan must be finite and zoom must be finite and positive")
        self._target = int(getattr(target, "framebuffer", target if isinstance(target, int) else 0))
        self._viewport = (int(viewport[0]), int(viewport[1]))
        self._viewport_origin = (int(viewport_origin[0]), int(viewport_origin[1]))
        self._pan = (float(pan[0]), float(pan[1]))
        self._zoom = float(zoom)

    def _ensure_program(self) -> int:
        if self._program:
            return self._program
        from fuse.vector_core.glsl_library import (
            OpenGLContextUnavailable,
            compile_program,
        )
        vertex, fragment = _VECTOR_VERTEX_ES, _VECTOR_FRAGMENT_ES
        sampled = _VECTOR_FRAGMENT_ES_SAMPLED
        if self.profile == "desktop330":
            def desktop(text: str) -> str:
                return (text.replace("#version 300 es", "#version 330 core")
                        .replace("precision highp float;\n", "")
                        .replace("precision highp int;\n", ""))
            vertex, fragment, sampled = desktop(vertex), desktop(fragment), desktop(sampled)
        try:
            self._program = int(compile_program(vertex, fragment, "aPos", self.gl))
            self.fast_shader = True
        except OpenGLContextUnavailable:
            # Retrying another shader cannot repair a missing/lost context.
            raise
        except Exception:
            # A compiler that rejects the exact shader must not leave the game
            # without rendering: fall back to the previous sampled shader.
            self._program = int(compile_program(vertex, sampled, "aPos", self.gl))
            self.fast_shader = False
        self._uniform_cache = {}
        self._segments_owner = None
        names = ("uBounds", "uViewport", "uPan", "uZoom", "uSegmentCount", "uP01[0]", "uP23[0]",
                 "uKind[0]", "uFillRule", "uHasFill", "uHasStroke", "uFillColor",
                 "uStrokeColor", "uStrokeWidth", "uGradientGeometry",
                 "uGradientLight", "uGradientDark", "uGradientMeta")
        self._locations = {name: int(self.gl.glGetUniformLocation(self._program, name)) for name in names}
        if hasattr(self.gl, "glGetUniformBlockIndex") and hasattr(self.gl, "glUniformBlockBinding"):
            block = int(self.gl.glGetUniformBlockIndex(self._program, "SegmentData"))
            invalid = int(getattr(self.gl, "GL_INVALID_INDEX", 0xFFFFFFFF))
            if block == invalid:
                raise RuntimeError("shader does not expose the SegmentData uniform block")
            self.gl.glUniformBlockBinding(self._program, block, self._segment_binding)
        return self._program

    def create_vector_asset(self, asset: VectorAsset, packed_segments: tuple[GPUSegment, ...]) -> OpenGLVectorAsset:
        gl = self.gl
        if not packed_segments:
            raise ValueError(f"vector asset {asset.asset_id!r} has no drawable segments")
        if len(packed_segments) > MAX_VECTOR_SEGMENTS:
            raise ValueError(f"vector asset {asset.asset_id!r} has {len(packed_segments)} segments; OpenGL driver limit is {MAX_VECTOR_SEGMENTS}")
        program = self._ensure_program()
        bounds = asset.bounds
        pad = (asset.stroke.width * 0.5 if asset.stroke else 0.0) + 0.01
        min_x, min_y = bounds.min_x-pad, bounds.min_y-pad
        max_x, max_y = bounds.max_x+pad, bounds.max_y+pad
        if max_x-min_x < 1e-5: min_x -= 5e-6; max_x += 5e-6
        if max_y-min_y < 1e-5: min_y -= 5e-6; max_y += 5e-6
        # Triangle strip ordered for a single bounds quad. Fragment coordinates stay in path space.
        vertices = array("f", (-1.0,-1.0, 1.0,-1.0, -1.0,1.0, 1.0,1.0)).tobytes()
        vao = bounds_vbo = instance_vbo = segment_ubo = 0
        try:
            vao = self._gen("glGenVertexArrays")
            gl.glBindVertexArray(vao)
            bounds_vbo = self._gen("glGenBuffers")
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, bounds_vbo)
            self._buffer_data(gl.GL_ARRAY_BUFFER, vertices, gl.GL_STATIC_DRAW)
            gl.glEnableVertexAttribArray(0)
            gl.glVertexAttribPointer(0, 2, gl.GL_FLOAT, gl.GL_FALSE, 0, None)
            instance_vbo = self._gen("glGenBuffers")
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, instance_vbo)
            self._buffer_data(gl.GL_ARRAY_BUFFER, b"", gl.GL_STREAM_DRAW)
            stride = 14 * 4
            import ctypes
            for location, size, offset in ((1,3,0),(2,3,12),(3,1,24),(4,4,28),(5,3,44)):
                gl.glEnableVertexAttribArray(location)
                gl.glVertexAttribPointer(location, size, gl.GL_FLOAT, gl.GL_FALSE, stride, ctypes.c_void_p(offset))
                gl.glVertexAttribDivisor(location, 1)
            segment_ubo = self._create_segment_buffer(tuple(packed_segments))
            gl.glBindVertexArray(0)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, 0)
            return OpenGLVectorAsset(asset.asset_id, vao, bounds_vbo, instance_vbo, segment_ubo,
                                     tuple(packed_segments), Bounds2D(min_x,min_y,max_x,max_y), program,
                                     asset.fill.color if asset.fill else None,
                                     asset.stroke.color if asset.stroke else None,
                                     asset.stroke.width if asset.stroke else 0.0, asset.path.fill_rule, asset.fill.gradient if asset.fill else None)
        except Exception:
            if segment_ubo: self._delete("glDeleteBuffers", segment_ubo)
            if instance_vbo: self._delete("glDeleteBuffers", instance_vbo)
            if bounds_vbo: self._delete("glDeleteBuffers", bounds_vbo)
            if vao: self._delete("glDeleteVertexArrays", vao)
            raise

    def destroy_vector_asset(self, resource: OpenGLVectorAsset) -> None:
        self._segment_cache.pop(id(resource.segment_data), None)
        if self._segments_owner is resource:
            self._segments_owner = None
        self._delete("glDeleteBuffers", resource.segment_ubo)
        self._delete("glDeleteBuffers", resource.instance_vbo)
        self._delete("glDeleteBuffers", resource.bounds_vbo)
        self._delete("glDeleteVertexArrays", resource.vao)

    def begin_batch(self) -> None:
        """Set per-pass GL state once; groups drawn until end_batch only bind and draw."""
        if self._in_batch:
            return
        gl = self.gl
        program = self._ensure_program()
        was_blend = bool(gl.glIsEnabled(gl.GL_BLEND))
        old_blend_factors = None
        if hasattr(gl, "glGetIntegerv") and all(hasattr(gl, n) for n in ("GL_BLEND_SRC_RGB", "GL_BLEND_DST_RGB", "GL_BLEND_SRC_ALPHA", "GL_BLEND_DST_ALPHA")):
            old_blend_factors = tuple(int(gl.glGetIntegerv(getattr(gl, n))) for n in ("GL_BLEND_SRC_RGB", "GL_BLEND_DST_RGB", "GL_BLEND_SRC_ALPHA", "GL_BLEND_DST_ALPHA"))
        self._saved_blend = (was_blend, old_blend_factors)
        self._in_batch = True
        gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, self._target)
        gl.glViewport(*self._viewport_origin, *self._viewport)
        gl.glUseProgram(program)
        self._u2f("uViewport", *self._viewport)
        self._u2f("uPan", *self._pan)
        self._u1f("uZoom", self._zoom)
        gl.glEnable(gl.GL_BLEND)
        gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)

    def end_batch(self) -> None:
        if not self._in_batch:
            return
        gl = self.gl
        was_blend, old_blend_factors = self._saved_blend
        self._in_batch = False
        try:
            if old_blend_factors is not None and hasattr(gl, "glBlendFuncSeparate"):
                gl.glBlendFuncSeparate(*old_blend_factors)
            if not was_blend:
                gl.glDisable(gl.GL_BLEND)
        finally:
            gl.glBindVertexArray(0)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, 0)

    @property
    def supports_ordered_batch(self) -> bool:
        return self.heterogeneous_batches and hasattr(self.gl, "glTexImage2D")

    def draw_vector_batch(self, resources, instances) -> None:
        """One draw in exact painter order, with original per-asset Bezier data."""
        if not instances:
            return
        if any(resources[i.asset_id].program != self._program for i in instances):
            raise RuntimeError("vector asset belongs to a stale OpenGL context")
        from .ordered_gpu_batch import OrderedVectorBatchGPU
        key = tuple((name,id(r)) for name,r in resources.items())
        if self._ordered_gpu is not None and self._ordered_gpu.resource_key != key:
            self._ordered_gpu.close()
            self._ordered_gpu = None
        if self._ordered_gpu is None:
            self._ordered_gpu = OrderedVectorBatchGPU(
                self.gl, _VECTOR_VERTEX_ES, _VECTOR_FRAGMENT_ES, self.profile, resources
            )
        try:
            return self._ordered_gpu.draw(resources, instances, self._viewport, self._pan, self._zoom,
                                          schedule=self.dependency_batches)
        finally:
            # Batch geometry shares the driver's documented binding zero.
            # A later stand-alone draw must rebind its own segment UBO.
            self._segments_owner = None

    def draw_vector_group(self, resource: OpenGLVectorAsset, instances: tuple[VectorInstance, ...]) -> None:
        if not instances:
            return
        if self._in_batch:
            self._draw_group(resource, instances)
            return
        # Stand-alone call (no renderer batch around it): same state handling as before.
        self.begin_batch()
        try:
            self._draw_group(resource, instances)
        finally:
            self.end_batch()

    def _draw_group(self, resource: OpenGLVectorAsset, instances: tuple[VectorInstance, ...]) -> None:
        gl = self.gl
        if resource.program != self._program:
            raise RuntimeError("vector asset belongs to a stale OpenGL context; restore the renderer first")
        timings = self._profile_draw_timings_ns
        started = perf_counter_ns() if timings is not None else 0
        payload = array("f")
        extend = payload.extend
        for instance in instances:
            t = instance.transform
            deform = instance.deformation
            mode = _DEFORM_MODES[deform.mode]
            extend((t.a, t.c, t.tx, t.b, t.d, t.ty, instance.opacity,
                    mode, deform.amplitude, deform.frequency, deform.phase,
                    deform.time, deform.origin.x, deform.origin.y))
        payload_bytes = payload.tobytes()
        if timings is not None:
            timings["instance_payload_preparation"] += perf_counter_ns() - started

        started = perf_counter_ns() if timings is not None else 0
        b = resource.bounds
        self._u4f("uBounds", (b.min_x, b.min_y, b.max_x, b.max_y))
        if timings is not None:
            timings["uniform_calls"] += perf_counter_ns() - started
        if self._segments_owner is not resource:
            bind_started = perf_counter_ns() if timings is not None else 0
            gl.glBindBufferBase(gl.GL_UNIFORM_BUFFER, self._segment_binding, resource.segment_ubo)
            if timings is not None:
                timings["segment_buffer_bind"] += perf_counter_ns() - bind_started
            self._segments_owner = resource
        started = perf_counter_ns() if timings is not None else 0
        self._u1i("uSegmentCount", len(resource.segment_data))
        self._u1i("uFillRule", 0 if resource.fill_rule == "non_zero" else 1)
        self._u1i("uHasFill", int(resource.fill is not None))
        self._u1i("uHasStroke", int(resource.stroke is not None))
        self._u4f("uFillColor", resource.fill or (0.0, 0.0, 0.0, 0.0))
        g = resource.gradient
        self._u4f("uGradientGeometry", g.geometry if g else (0.,0.,1.,1.))
        self._u4f("uGradientLight", g.light if g else (0.,0.,0.,0.))
        self._u4f("uGradientDark", g.dark if g else (0.,0.,0.,0.))
        self._u4f("uGradientMeta", ((1. if g.kind == "linear" else 2.),g.midpoint,0.,0.) if g else (0.,.5,0.,0.))
        self._u4f("uStrokeColor", resource.stroke or (0.0, 0.0, 0.0, 0.0))
        self._u1f("uStrokeWidth", resource.stroke_width)
        if timings is not None:
            timings["uniform_calls"] += perf_counter_ns() - started

        gl.glBindVertexArray(resource.vao)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, resource.instance_vbo)
        started = perf_counter_ns() if timings is not None else 0
        self._buffer_data(gl.GL_ARRAY_BUFFER, payload_bytes, gl.GL_STREAM_DRAW)
        if timings is not None:
            timings["instance_buffer_upload"] += perf_counter_ns() - started
        started = perf_counter_ns() if timings is not None else 0
        gl.glDrawArraysInstanced(gl.GL_TRIANGLE_STRIP, 0, 4, len(instances))
        if timings is not None:
            timings["draw_call"] += perf_counter_ns() - started

    def _reset_program_state(self) -> None:
        self._uniform_cache = {}
        self._segments_owner = None
        self._in_batch = False

    def context_lost(self) -> None:
        # Do not call GL deletion APIs after an unexpected context loss.
        self._ordered_gpu = None  # Lost-context names must never be deleted.
        self._program=0; self._locations.clear(); self._target=0
        self._reset_program_state()

    def context_restored(self) -> None:
        self._program=0; self._locations.clear()
        self._reset_program_state()

    def close(self) -> None:
        if self._ordered_gpu is not None:
            self._ordered_gpu.close()
            self._ordered_gpu = None
        if self._program:
            self.gl.glDeleteProgram(int(self._program))
        self._program=0; self._locations.clear()
        self._reset_program_state()
        self._segment_cache.clear()

    def _create_segment_buffer(self, segments: tuple[GPUSegment, ...]) -> int:
        """Upload immutable path segments once into a std140 uniform buffer."""
        import struct
        p01 = []
        p23 = []
        kinds = []
        for segment in segments:
            p01.extend((segment.p0.x, segment.p0.y, segment.p1.x, segment.p1.y))
            p23.extend((segment.p2.x, segment.p2.y, segment.p3.x, segment.p3.y))
            kinds.append(int(segment.kind))
        # Each std140 array occupies 64 fixed 16-byte slots. Padding each
        # array separately is essential: later members do not follow the
        # active element count, they follow the declared MAX_SEGMENTS length.
        p01_data = b"".join(struct.pack("4f", *v) for v in zip(*(iter(p01),) * 4))
        p23_data = b"".join(struct.pack("4f", *v) for v in zip(*(iter(p23),) * 4))
        kind_data = b"".join(struct.pack("i12x", kind) for kind in kinds)
        slot_bytes = MAX_VECTOR_SEGMENTS * 16
        p01_data += bytes(slot_bytes - len(p01_data))
        p23_data += bytes(slot_bytes - len(p23_data))
        kind_data += bytes(slot_bytes - len(kind_data))
        data = p01_data + p23_data + kind_data
        gl = self.gl
        buffer = self._gen("glGenBuffers")
        try:
            gl.glBindBuffer(gl.GL_UNIFORM_BUFFER, buffer)
            self._buffer_data(gl.GL_UNIFORM_BUFFER, data, gl.GL_STATIC_DRAW)
            gl.glBindBuffer(gl.GL_UNIFORM_BUFFER, 0)
            return buffer
        except Exception:
            self._delete("glDeleteBuffers", buffer)
            raise

    def _u1f(self,n,v):
        loc=self._locations[n]
        if loc>=0:
            v=float(v)
            if self._uniform_cache.get(n)!=v:
                self._uniform_cache[n]=v; self.gl.glUniform1f(loc,v)
    def _u1i(self,n,v):
        loc=self._locations[n]
        if loc>=0:
            v=int(v)
            if self._uniform_cache.get(n)!=v:
                self._uniform_cache[n]=v; self.gl.glUniform1i(loc,v)
    def _u2f(self,n,x,y):
        loc=self._locations[n]
        if loc>=0:
            v=(float(x),float(y))
            if self._uniform_cache.get(n)!=v:
                self._uniform_cache[n]=v; self.gl.glUniform2f(loc,*v)
    def _u4f(self,n,v):
        loc=self._locations[n]
        if loc>=0:
            v=tuple(map(float,v))
            if self._uniform_cache.get(n)!=v:
                self._uniform_cache[n]=v; self.gl.glUniform4f(loc,*v)
    def _gen(self,name):
        value=getattr(self.gl,name)(1)
        if isinstance(value,(tuple,list)): value=value[0]
        return int(value)
    def _delete(self,name,value):
        getattr(self.gl,name)(1,[int(value)])
    def _buffer_data(self,target,payload,usage):
        import ctypes
        profiler = self.profiler
        profiling = profiler is not None and profiler.enabled
        started = perf_counter_ns() if profiling else 0
        try:
            try:self.gl.glBufferData(target,payload,usage)
            except (TypeError, ValueError):
                storage=ctypes.create_string_buffer(payload)
                self.gl.glBufferData(target,len(payload),ctypes.cast(storage,ctypes.c_void_p),usage)
        finally:
            if profiling:
                profiler.record_stage(
                    "render.vector_buffer_upload_cpu", perf_counter_ns() - started,
                    bytes_copied=len(payload), items_in=len(payload), mode="cpu_submit",
                )
                profiler.increment("render.vector_buffer_upload_calls")
                profiler.increment("render.vector_buffer_upload_bytes", len(payload))


__all__ = ["MAX_VECTOR_SEGMENTS", "OpenGLVectorAsset", "PyOpenGLVectorDriver"]
