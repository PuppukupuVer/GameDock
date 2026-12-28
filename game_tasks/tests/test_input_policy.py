"""通用输入策略：优先级、校验与目标配置注入。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import input_policy


class InputPolicyTests(unittest.TestCase):
    def test_default_is_front_and_saved_preferences_are_preserved(self):
        self.assertEqual(input_policy.DEFAULT_INPUT, "front")
        self.assertEqual(input_policy.GAME_DEFAULT_INPUT, {})
        self.assertEqual(input_policy.GAME_INPUTS, {})
        self.assertEqual(input_policy.public_games(), [])
        for mode in ("front", "postmessage"):
            with self.subTest(mode=mode):
                targets = {"game_input": {"sample": mode}}
                self.assertEqual(input_policy.from_targets(targets, "sample", "Window"), mode)
                self.assertEqual(input_policy.target_with_input(targets, "sample", "Window")["input"],
                                 mode)

    def test_input_precedence_and_legacy_target_fallback(self):
        targets = {
            "game_input": {"sample": "postmessage"},
            "Window": {"type": "windows", "title": "示例", "input": "front"},
        }
        self.assertEqual(input_policy.from_targets(targets, "sample", "Window"), "postmessage")
        self.assertEqual(input_policy.target_with_input(targets, "sample", "Window")["input"],
                         "postmessage")
        legacy = {"Window": {"type": "windows", "title": "示例", "input": "postmessage"}}
        self.assertEqual(input_policy.from_targets(legacy, "sample", "Window"), "postmessage")
        self.assertEqual(input_policy.from_targets({}, "sample", "Window"), "front")

    def test_example_config_has_no_builtin_targets(self):
        example = Path(__file__).resolve().parents[1] / "targets.example.json"
        config = json.loads(example.read_text(encoding="utf-8"))
        self.assertIsInstance(config["game_input"], dict)
        self.assertIn("desktop", config)
        self.assertIn("android", config)

    def test_validation_rejects_unknown_modes_and_invalid_keys(self):
        for value in ("unknown", None, True, 1):
            with self.assertRaises(ValueError):
                input_policy.validate_input(value)
        for value in ("not-a-dict", [], {"": "front"}, {"sample": "unknown"}):
            with self.assertRaises(ValueError):
                input_policy.validate_games(value)
        self.assertEqual(input_policy.validate_games({"": "front"}, ignore_unknown=True), {})
        self.assertEqual(input_policy.validate_games({"sample": "front"}), {"sample": "front"})

    def test_apply_input_keeps_valid_mode_for_generic_targets(self):
        self.assertEqual(input_policy.apply_input("sample", "postmessage"), "postmessage")
        self.assertEqual(input_policy.apply_input("sample", "front"), "front")

    def test_main_cli_uses_target_input_and_legacy_fallback(self):
        import main
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "targets.json"
            path.write_text(json.dumps({
                "game_input": {"sample": "postmessage"},
                "Window": {"type": "windows", "title": "示例", "input": "front"},
            }), encoding="utf-8")
            config = main.load_input_config(path, "sample", "Window", "front")
            self.assertEqual(config["input"], "postmessage")
            self.assertEqual(config["title"], "示例")
            path.write_text(json.dumps({
                "Window": {"input": "postmessage"},
            }), encoding="utf-8")
            self.assertEqual(main.load_input_config(path, "sample", "Window")["input"],
                             "postmessage")


if __name__ == "__main__":
    unittest.main()
