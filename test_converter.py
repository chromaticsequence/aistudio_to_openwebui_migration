import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from convert_aistudio_to_openwebui import convert_aistudio_to_openwebui


SCRIPT = Path(__file__).with_name("convert_aistudio_to_openwebui.py")


class MessageTests(unittest.TestCase):
    def test_text_parts_and_reasoning_stay_in_their_turn(self):
        chunks = [
            {"role": "user", "parts": [{"text": "First "}, {"text": "question"}]},
            {"isThought": True, "text": "Interrupted"},
            {"role": "user", "text": "Next question"},
            {"role": "model", "parts": [{"thought": True, "text": "Planning"}]},
            {"role": "model", "parts": [
                {"thought": True, "text": "Checking"}, {"text": "Part "}, {"text": "two"}
            ]},
            {"isThought": True, "parts": [{"text": "Unfinished"}]},
        ]
        record, = convert_aistudio_to_openwebui({"chunkedPrompt": {"chunks": chunks}})
        chat = record["chat"]
        messages = chat["messages"]
        self.assertEqual([m["role"] for m in messages],
                         ["user", "assistant", "user", "assistant", "assistant"])
        block = '<details type="reasoning" done="true">\n<summary>Reasoning</summary>\n{}\n</details>'
        self.assertEqual([m["content"] for m in messages], [
            "First question", block.format("Interrupted"), "Next question",
            block.format("Planning\n\nChecking") + "\n\nPart two", block.format("Unfinished"),
        ])
        for i, message in enumerate(messages):
            self.assertEqual(message["parentId"], messages[i - 1]["id"] if i else None)
            self.assertEqual(message["childrenIds"], [m["id"] for m in messages[i + 1:i + 2]])
            self.assertEqual(chat["history"]["messages"][message["id"]], message)
            self.assertEqual(message["timestamp"], record["created_at"] + i)
        self.assertEqual(chat["history"]["currentId"], messages[-1]["id"])

    def test_top_level_text_is_not_duplicated(self):
        chunks = [
            {"isThought": True, "text": "Summary", "parts": [{"thought": True, "text": "Details"}]},
            {"role": "model", "text": "Answer", "parts": [{"text": "Answer"}]},
        ]
        record, = convert_aistudio_to_openwebui({"chunkedPrompt": {"chunks": chunks}})
        message, = record["chat"]["messages"]
        self.assertTrue(message["content"].endswith("Details\n</details>\n\nAnswer"))
        self.assertEqual(message["content"].count("Answer"), 1)
        self.assertNotIn("Summary", message["content"])


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.inputs = Path(tmp.name) / "inputs"
        self.inputs.mkdir()
        self.outputs = Path(tmp.name) / "outputs"

    def run_cli(self, src, dest):
        return subprocess.run([sys.executable, str(SCRIPT), str(src), str(dest)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)

    def test_collision_prevents_all_output_changes(self):
        for name in ("other", "chat", "chat.json"):
            (self.inputs / name).write_text("{}")
        self.outputs.mkdir()
        existing = self.outputs / "chat.json"
        existing.write_text("original")
        result = self.run_cli(self.inputs, self.outputs)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("chat.json", result.stderr)
        self.assertEqual(list(self.outputs.iterdir()), [existing])
        self.assertEqual(existing.read_text(), "original")

    def test_single_file_and_partial_batch_failures(self):
        broken = self.inputs / "broken.json"
        broken.write_text("{")
        previous = self.inputs.parent / "previous.json"
        previous.write_text("original")
        self.assertNotEqual(self.run_cli(broken, previous).returncode, 0)
        self.assertEqual(previous.read_text(), "original")

        valid = self.inputs / "ok"
        valid.write_text('{"chunkedPrompt":{"chunks":[{"role":"model","parts":[{"text":"ok"}]}]}}')
        result = self.run_cli(self.inputs, self.outputs)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("1 successful, 1 errors", result.stdout)
        self.assertFalse((self.outputs / "broken.json").exists())
        record, = json.loads((self.outputs / "ok.json").read_text())
        self.assertEqual(record["chat"]["messages"][0]["content"], "ok")
        broken.unlink()
        self.assertEqual(self.run_cli(self.inputs, self.outputs).returncode, 0)
        self.assertEqual(self.run_cli(valid, previous).returncode, 0)

    def test_in_place_conversion_preserves_inputs(self):
        src = self.inputs / "chat.json"
        src.write_text("{}")
        self.assertNotEqual(self.run_cli(src, src).returncode, 0)
        self.assertNotEqual(self.run_cli(self.inputs, self.inputs).returncode, 0)
        self.assertEqual(src.read_text(), "{}")


if __name__ == "__main__":
    unittest.main()
