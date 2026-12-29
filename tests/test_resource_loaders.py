"""Contract tests for built-in format loaders."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from resources.core import (
    AssetId,
    AssetResolver,
    LoaderRegistry,
    ResourceDefinition,
    ResourceManager,
)
from resources.loaders import (
    AudioLoader,
    BinaryLoader,
    FontLoader,
    ImageLoader,
    JsonLoader,
    register_default_loaders,
)


class ResourceLoaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_default_registry_registers_each_format_once(self):
        registry = register_default_loaders()
        self.assertEqual(
            {kind for kind in ("image", "audio", "json", "binary", "font")
             if registry.contains(kind)},
            {"image", "audio", "json", "binary", "font"},
        )
        with self.assertRaises(ValueError):
            register_default_loaders(registry)

    def test_default_registry_can_extend_existing_registry(self):
        registry = LoaderRegistry()
        self.assertIs(register_default_loaders(registry), registry)
        self.assertIsInstance(registry.get("json"), JsonLoader)

    def test_default_loaders_work_through_resource_manager(self):
        source = self.root / "managed.json"
        source.write_text('{"level": 3}', encoding="utf-8")
        manager = ResourceManager(
            AssetResolver(self.root),
            loaders=register_default_loaders(),
        )
        asset_id = AssetId("test", "managed-json")
        manager.register(ResourceDefinition(asset_id, "managed.json", "json"))
        handle = manager.load(asset_id)
        self.assertEqual(handle.value, {"level": 3})
        self.assertTrue(handle.release())
        manager.close()

    def test_json_loader_reads_structured_data(self):
        source = self.root / "data.json"
        expected = {"name": "scene", "items": [1, 2, 3]}
        source.write_text(json.dumps(expected), encoding="utf-8")
        self.assertEqual(JsonLoader().load(source), expected)

    def test_json_loader_honors_declared_encoding(self):
        source = self.root / "data.json"
        source.write_text('{"name": "café"}', encoding="utf-8")
        self.assertEqual(
            JsonLoader().load(source, {"encoding": "utf-8"}),
            {"name": "café"},
        )

    def test_json_loader_rejects_invalid_encoding_metadata(self):
        source = self.root / "data.json"
        source.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            JsonLoader().load(source, {"encoding": ""})

    def test_binary_loader_returns_exact_bytes(self):
        source = self.root / "data.bin"
        expected = bytes(range(256))
        source.write_bytes(expected)
        self.assertEqual(BinaryLoader().load(source), expected)

    def test_image_loader_delegates_to_pygame_image_backend(self):
        surface = object()
        image = SimpleNamespace(load=Mock(return_value=surface))
        fake_pygame = SimpleNamespace(image=image)
        source = self.root / "image.png"
        with patch.dict("sys.modules", {"pygame": fake_pygame}):
            result = ImageLoader().load(source)
        self.assertIs(result, surface)
        image.load.assert_called_once_with(str(source))

    def test_audio_loader_requires_initialized_mixer(self):
        mixer = SimpleNamespace(get_init=Mock(return_value=False), Sound=Mock())
        fake_pygame = SimpleNamespace(mixer=mixer)
        with patch.dict("sys.modules", {"pygame": fake_pygame}):
            with self.assertRaisesRegex(RuntimeError, "mixer must be initialized"):
                AudioLoader().load(self.root / "sound.ogg")
        mixer.Sound.assert_not_called()

    def test_audio_loader_uses_pygame_mixer_sound(self):
        sound = object()
        mixer = SimpleNamespace(
            get_init=Mock(return_value=True),
            Sound=Mock(return_value=sound),
        )
        fake_pygame = SimpleNamespace(mixer=mixer)
        source = self.root / "sound.ogg"
        with patch.dict("sys.modules", {"pygame": fake_pygame}):
            result = AudioLoader().load(source)
        self.assertIs(result, sound)
        mixer.Sound.assert_called_once_with(str(source))

    def test_font_loader_applies_size_and_styles(self):
        font = Mock()
        font_module = SimpleNamespace(
            get_init=Mock(return_value=True),
            init=Mock(),
            Font=Mock(return_value=font),
        )
        fake_pygame = SimpleNamespace(font=font_module)
        source = self.root / "font.ttf"
        with patch.dict("sys.modules", {"pygame": fake_pygame}):
            result = FontLoader().load(
                source, {"size": 24, "bold": True, "italic": True}
            )
        self.assertIs(result, font)
        font_module.Font.assert_called_once_with(str(source), 24)
        font.set_bold.assert_called_once_with(True)
        font.set_italic.assert_called_once_with(True)
        font.set_underline.assert_not_called()

    def test_font_loader_initializes_font_subsystem_when_needed(self):
        font_module = SimpleNamespace(
            get_init=Mock(return_value=False),
            init=Mock(),
            Font=Mock(return_value=object()),
        )
        fake_pygame = SimpleNamespace(font=font_module)
        with patch.dict("sys.modules", {"pygame": fake_pygame}):
            FontLoader().load(self.root / "font.ttf")
        font_module.init.assert_called_once_with()

    def test_font_loader_rejects_invalid_size_and_style(self):
        font_module = SimpleNamespace(
            get_init=Mock(return_value=True),
            init=Mock(),
            Font=Mock(return_value=Mock()),
        )
        fake_pygame = SimpleNamespace(font=font_module)
        with patch.dict("sys.modules", {"pygame": fake_pygame}):
            with self.assertRaises(ValueError):
                FontLoader().load(self.root / "font.ttf", {"size": True})
            with self.assertRaises(ValueError):
                FontLoader().load(self.root / "font.ttf", {"bold": 1})


if __name__ == "__main__":
    unittest.main()
