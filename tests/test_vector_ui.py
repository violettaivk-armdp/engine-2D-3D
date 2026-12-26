import unittest

from fuse.vector_ui import Button, Layout, Panel, UIDocument, VectorUIRenderer


class RetainedVectorUITests(unittest.TestCase):
    def test_document_capture_and_vector_batch_build(self):
        root = Panel("root", layout=Layout.stretch())
        button = Button("play", "PLAY", layout=Layout.box(10, 10, 90, 40))
        root.add(button)
        document = UIDocument(root)
        document.layout(320, 180)
        document.begin_frame()
        self.assertTrue(document.pointer_down(7, 20, 20))
        self.assertTrue(document.pointer_up(7, 20, 20))
        self.assertIn("play", document.clicked)

        renderer = VectorUIRenderer()
        batch = renderer.build(document)
        self.assertTrue(renderer.assets)
        self.assertTrue(batch.ordered)
        self.assertEqual(batch.ordered[0].layer, 0)

    def test_modal_scope_blocks_background_widget(self):
        root = Panel("root", layout=Layout.stretch())
        background = Button("background", "BACK", layout=Layout.box(0, 0, 80, 40))
        modal = Panel("modal", layout=Layout.box(100, 20, 120, 100))
        confirm = Button("confirm", "OK", layout=Layout.box(10, 10, 60, 30))
        modal.add(confirm)
        root.add(background, modal)
        document = UIDocument(root)
        document.layout(320, 180)
        document.set_modal("modal")
        self.assertIsNone(document.hit_test(20, 20))
        self.assertEqual(document.hit_test(120, 40).id, "confirm")


if __name__ == "__main__":
    unittest.main()
