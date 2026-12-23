from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from strata_build_mode import choose_mode


def patch(*sections: tuple[str, str]) -> str:
    output = []
    for name, body in sections:
        output.extend((f"diff --git a/{name} b/{name}", "index 1111111..2222222 100644", "--- a/" + name, "+++ b/" + name, body))
    return "\n".join(output) + "\n"


class SelectBuildModeTests(unittest.TestCase):
    def select(self, before: str, after: str) -> str:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / "base.patch"
            current = Path(directory) / "current.patch"
            base.write_text(before, encoding="utf-8")
            current.write_text(after, encoding="utf-8")
            return choose_mode(base, current)

    def test_python_serving_change_uses_overlay(self) -> None:
        before = patch(("terminal/serve/server.py", "+old"), ("engine/src/generate.cpp", "+stable"))
        after = patch(("terminal/serve/server.py", "+new"), ("engine/src/generate.cpp", "+stable"))
        self.assertEqual("overlay", self.select(before, after))

    def test_engine_change_uses_full_build(self) -> None:
        before = patch(("engine/src/generate.cpp", "+old"))
        after = patch(("engine/src/generate.cpp", "+new"))
        self.assertEqual("full", self.select(before, after))

    def test_mixed_change_uses_full_build(self) -> None:
        before = patch(("terminal/serve/server.py", "+old"), ("engine/src/generate.cpp", "+old"))
        after = patch(("terminal/serve/server.py", "+new"), ("engine/src/generate.cpp", "+new"))
        self.assertEqual("full", self.select(before, after))

    def test_added_or_removed_python_section_uses_overlay(self) -> None:
        before = patch(("terminal/serve/server.py", "+old"))
        after = patch(("terminal/serve/server.py", "+old"), ("terminal/serve/new.py", "+new"))
        self.assertEqual("overlay", self.select(before, after))

    def test_unchanged_patch_is_overlay_safe(self) -> None:
        current = patch(("terminal/serve/server.py", "+same"))
        self.assertEqual("overlay", self.select(current, current))

    def test_bad_patch_fails_closed(self) -> None:
        before = patch(("terminal/serve/server.py", "+old"))
        self.assertEqual("full", self.select(before, "not a patch\n"))


if __name__ == "__main__":
    unittest.main()
