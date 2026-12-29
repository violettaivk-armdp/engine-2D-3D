"""Backend-neutral shader compilation transaction tests."""

import unittest

from render.core.shader_compiler import compile_program


class ShaderCompilerTests(unittest.TestCase):
    def _api(self, *, linked=True):
        calls = []
        next_shader = iter((11, 12))
        api = {
            "create_shader": lambda kind: next(next_shader),
            "shader_source": lambda shader, source: calls.append(("source", shader, source)),
            "compile_shader": lambda shader: calls.append(("compile", shader)),
            "shader_compiled": lambda shader: True,
            "shader_log": lambda shader: "shader log",
            "delete_shader": lambda shader: calls.append(("delete_shader", shader)),
            "create_program": lambda: 21,
            "attach_shader": lambda program, shader: calls.append(("attach", program, shader)),
            "bind_attribute": lambda program, index, name: calls.append(("attribute", program, index, name)),
            "link_program": lambda program: calls.append(("link", program)),
            "program_linked": lambda program: linked,
            "program_log": lambda program: "link log",
            "delete_program": lambda program: calls.append(("delete_program", program)),
        }
        return api, calls

    def test_success_releases_temporary_shaders(self):
        api, calls = self._api()
        self.assertEqual(compile_program(api, "vertex", "fragment", 1, 2), 21)
        self.assertIn(("delete_shader", 11), calls)
        self.assertIn(("delete_shader", 12), calls)
        self.assertNotIn(("delete_program", 21), calls)

    def test_link_failure_releases_program_and_shaders(self):
        api, calls = self._api(linked=False)
        with self.assertRaisesRegex(RuntimeError, "link log"):
            compile_program(api, "vertex", "fragment", 1, 2)
        self.assertIn(("delete_program", 21), calls)
        self.assertIn(("delete_shader", 11), calls)
        self.assertIn(("delete_shader", 12), calls)


if __name__ == "__main__":
    unittest.main()
