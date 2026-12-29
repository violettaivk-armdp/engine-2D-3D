"""Backend-neutral shader compilation and program-link transaction."""

from collections.abc import Mapping
from typing import Any


def compile_shader(api: Mapping[str, Any], source: str, shader_type: int) -> int:
    shader = api["create_shader"](shader_type)
    if not shader:
        raise RuntimeError("Shader creation returned 0")
    try:
        api["shader_source"](shader, source)
        api["compile_shader"](shader)
        if not api["shader_compiled"](shader):
            raise RuntimeError("GLSL compile error:\n" + api["shader_log"](shader))
        return shader
    except BaseException:
        api["delete_shader"](shader)
        raise


def compile_program(
    api: Mapping[str, Any],
    vertex_source: str,
    fragment_source: str,
    vertex_shader_type: int,
    fragment_shader_type: int,
    attribute_name: str = "aPos",
) -> int:
    vertex = fragment = program = 0
    try:
        vertex = compile_shader(api, vertex_source, vertex_shader_type)
        fragment = compile_shader(api, fragment_source, fragment_shader_type)
        program = api["create_program"]()
        if not program:
            raise RuntimeError("Program creation returned 0")
        api["attach_shader"](program, vertex)
        api["attach_shader"](program, fragment)
        api["bind_attribute"](program, 0, attribute_name)
        api["link_program"](program)
        if not api["program_linked"](program):
            raise RuntimeError("GLSL link error:\n" + api["program_log"](program))
        return program
    except BaseException:
        if program:
            api["delete_program"](program)
        raise
    finally:
        if vertex:
            api["delete_shader"](vertex)
        if fragment:
            api["delete_shader"](fragment)
