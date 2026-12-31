import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class DefaultTest(unittest.TestCase):
    def test_default(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "sample clip.mp4"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1",
                "-c:v", "mpeg4", "-c:a", "aac", str(src)
            ], check=True)
            original = src.read_bytes()
            command = [sys.executable, str(Path(__file__).with_name("shrink.py")), str(src)]
            result = subprocess.run(command, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            dest = src.with_name("sample clip-crf62-opus48.mp4")
            video, audio = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(dest)
            ]))["streams"]
            self.assertEqual((video["codec_name"], video["nb_frames"]), ("av1", "30"))
            self.assertEqual((audio["codec_name"], audio["sample_rate"], audio["channels"]),
                             ("opus", "48000", 2))
            encoded = dest.read_bytes()
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(dest.read_bytes(), encoded)
            self.assertEqual(src.read_bytes(), original)

    def test_audio_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "clip.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30",
                            "-f", "lavfi", "-i", "anoisesrc=r=48000", "-t", "4",
                            "-c:v", "mpeg4", "-c:a", "aac", str(src)], check=True)

            def encode(*args):
                proc = subprocess.run([sys.executable, str(Path(__file__).with_name("shrink.py")), str(src),
                                       "--json", *args], capture_output=True, check=True)
                result = json.loads(proc.stdout)
                audio = json.loads(subprocess.check_output([
                    "ffprobe", "-v", "error", "-select_streams", "a", "-show_streams", "-of", "json",
                    result["output"]]))["streams"][0]
                return result["preset"], audio["codec_name"], int(audio["bit_rate"])

            preset, codec, low = encode("--crf", "50", "--audio-kbps", "24")
            self.assertEqual((preset["crf"], preset["audio"], preset["target_kbps"], codec), (50, "opus", 24, "opus"))
            self.assertGreater(encode("--audio-kbps", "128")[2], 2 * low)
            preset, codec, _ = encode("--crf", "50")
            self.assertEqual((preset["audio"], codec), ("copy", "aac"))

    def test_agent(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "silent.mp4"
            cmd = [sys.executable, str(Path(__file__).with_name("shrink.py")), str(src), "--json"]

            def invoke(*args, code=0):
                proc = subprocess.run(cmd + list(args), capture_output=True)
                self.assertEqual(proc.returncode, code, proc.stderr)
                data = json.loads(proc.stdout)
                self.assertEqual(data["ok"], code == 0)
                self.assertEqual(data["schema_version"], 1)
                return data

            self.assertEqual(invoke(code=2)["error"], "input_missing")
            self.assertEqual(invoke("--crf", "64", code=2)["error"], "invalid_arguments")
            src.write_bytes(b"bad video")
            self.assertEqual(invoke(code=1)["error"], "ffprobe_failed")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=320x180:rate=30", "-t", "1", "-c:v", "mpeg4", str(src)], check=True)
            plan = invoke("--dry-run")
            self.assertFalse(Path(plan["output"]).exists())
            self.assertIsNone(plan["preset"]["audio"])
            self.assertEqual(invoke("--dry-run", "--quality")["preset"]["crf"], 29)
            for flags, name in [((), "crf62-opus48"), (("--audio-kbps", "24"), "crf62-opus24"),
                                (("--crf", "40"), "crf40"), (("--quality",), "quality"),
                                (("--crf", "40", "--audio-kbps", "96"), "crf40-opus96"),
                                (("--quality", "--audio-kbps", "96"), "quality-opus96")]:
                self.assertEqual(Path(invoke("--dry-run", *flags)["output"]).name, f"silent-{name}.mp4")
            for value in ("5", "511"):
                self.assertEqual(invoke("--audio-kbps", value, code=2)["error"], "invalid_arguments")
            result = invoke()
            self.assertEqual(result["output_bytes"], Path(plan["output"]).stat().st_size)
            self.assertEqual(result["percent_of_original"],
                             round(100 * result["output_bytes"] / src.stat().st_size, 4))
            self.assertTrue(invoke("--dry-run")["output_exists"])
            self.assertEqual(invoke(code=2)["error"], "output_exists")
