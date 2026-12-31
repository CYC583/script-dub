"""Exercise real FFmpeg filtering, PCM export and warm rerenders without a model."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mix


def tone(path, freq):
    t = np.arange(12000) / 24000
    sf.write(path, 0.2 * np.sin(2 * np.pi * t * freq), 24000)


class MixCacheTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cache = self.root / "cache"
        self.rows = []
        for key, freq in (("A", 330), ("B", 460)):
            path = self.root / (key + ".wav")
            tone(path, freq)
            self.rows.append(dict(id=key, text="早安", gap_ms=100, speed=1.0, phone=False, audio=path))

    def render(self, name, cached=True):
        dest = self.root / name
        dest.mkdir()
        with patch.object(subprocess, "run", wraps=subprocess.run) as calls:
            timeline = mix.render(self.rows, dest, cache=self.cache if cached else None)
        filters = [c for c in calls.call_args_list if "-af" in c.args[0]]
        self.assertEqual(calls.call_count, len(filters) + 1)  # Always export a fresh AAC preview.
        return dest, timeline, len(filters)

    def test_cold_and_warm_match_uncached_and_are_independent(self):
        plain, expected, _ = self.render("plain", cached=False)
        cold, first, filters = self.render("cold")
        self.assertEqual(filters, 4)
        self.assertEqual(first, expected)
        for path in ("mix.wav", "lines/A.wav", "lines/B.wav", "captions.srt"):
            self.assertEqual((cold / path).read_bytes(), (plain / path).read_bytes())
        (cold / "lines/A.wav").write_bytes(b"edited after export")
        warm, second, filters = self.render("warm")
        self.assertEqual(filters, 0)
        self.assertEqual(second, expected)
        self.assertEqual((warm / "mix.wav").read_bytes(), (plain / "mix.wav").read_bytes())
        self.assertEqual((warm / "lines/A.wav").read_bytes(), (plain / "lines/A.wav").read_bytes())

    def test_timing_and_caption_reuse_but_signal_changes_reprocess_one_line(self):
        old, _, _ = self.render("old")
        self.rows[1].update(text="晚安", gap_ms=370)
        new, times, filters = self.render("new")
        self.assertEqual(filters, 0)
        self.assertEqual(times[1]["start_ms"], 970)
        self.assertIn("晚安", (new / "captions.srt").read_text(encoding="utf8"))
        for field, value in (("speed", 1.1), ("phone", True), ("audio", 620)):
            with self.subTest(field=field):
                if field == "audio":
                    tone(self.rows[1]["audio"], value)
                else:
                    self.rows[1][field] = value
                changed, _, filters = self.render(field)
                self.assertEqual(filters, 2)
                self.assertEqual((old / "lines/A.wav").read_bytes(), (changed / "lines/A.wav").read_bytes())
                self.assertNotEqual((new / "lines/B.wav").read_bytes(), (changed / "lines/B.wav").read_bytes())
                new = changed

    def test_partial_or_damaged_cache_regenerates_only_affected_clip(self):
        plain, _, _ = self.render("plain")
        entry = next(self.cache.glob("*.wav"))
        entry.write_bytes(b"truncated")
        repaired, _, filters = self.render("repaired")
        self.assertEqual(filters, 2)
        self.assertEqual((plain / "mix.wav").read_bytes(), (repaired / "mix.wav").read_bytes())
        entry.with_suffix(".sha256").unlink()
        _, _, filters = self.render("incomplete")
        self.assertEqual(filters, 2)

    def test_symbolic_links_rejected_on_cache_hit(self):
        self.render("original")
        for path in [self.cache, next(self.cache.glob("*.wav")), next(self.cache.glob("*.sha256")),
                     self.rows[0]["audio"]]:
            with self.subTest(path=path):
                real = path.with_name("original_" + path.name)
                path.rename(real)
                path.symlink_to(real)
                with self.assertRaises(ValueError):
                    self.render("suspect_" + path.name)
                path.unlink()
                real.rename(path)


if __name__ == "__main__":
    unittest.main()
