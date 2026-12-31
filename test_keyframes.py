import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import keyframes

TOOL = str(Path(__file__).with_name('keyframes.py'))
SCREEN = 'color=0xF3F3F3:s={size}:r=30:d={seconds},drawbox=0:0:iw:32:0x20304A:fill'
TOAST = "drawbox=300:200:320:44:0x2A2A2A:fill:enable='between(t,{},{})'"


def make(path, *arguments):
    quality = ['-c:v', 'libx264', '-crf', '8', '-pix_fmt', 'yuv420p'] if path.suffix == '.mp4' else []
    subprocess.run(['ffmpeg', '-v', 'error', '-y', *arguments, *quality, str(path)], check=True)


def run(*arguments):
    result = subprocess.run([sys.executable, TOOL, *map(str, arguments), '--json'], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    return result.returncode, json.loads(result.stdout)


class KeyframesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        screen = SCREEN.format(size='1280x720', seconds=10)
        # A message on a still screen, then another while a window is dragged across.
        make(cls.folder / 'bug.mp4', '-f', 'lavfi', '-i', f'{screen},{TOAST.format(2, 2.8)}', '-f', 'lavfi', '-i',
             'testsrc=s=320x180:r=30:d=10', '-filter_complex',
             "[0][1]overlay=x='(t-5)*250':y=420:enable='between(t,5,9)',"
             "drawbox=800:100:320:44:0xB3261E:fill:enable='between(t,6.5,7.3)'")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def frames(self, result):
        return json.loads(Path(result['frames_file']).read_text(encoding='utf-8'))['frames']

    def test_messages(self):
        code, result = run(self.folder / 'bug.mp4')
        self.assertEqual((code, result['ok'], result['dry_run']), (0, True, False))
        frames = self.frames(result)
        folder = Path(result['output'])
        self.assertEqual(folder.name, 'bug-keyframes')
        self.assertTrue(any(2 <= f['time'] < 2.8 for f in frames), frames)
        self.assertTrue(any(6.5 <= f['time'] < 7.3 for f in frames), frames)
        files = [f['file'] for f in frames if 'file' in f]
        self.assertEqual(sorted(files + ['frames.json']), sorted(p.name for p in folder.iterdir()))
        self.assertEqual(result['images'], len(files))
        self.assertEqual(result['estimated_tokens'], sum(f.get('estimated_tokens', 0) for f in frames))
        self.assertEqual(result['output_bytes'], sum((folder / f).stat().st_size for f in files))
        self.assertTrue(any('cutout' in f for f in frames))
        self.assertTrue(any(f.get('looks_like') in files for f in frames))  # The empty screen comes back.
        for frame in frames:
            if 'file' in frame:
                size = keyframes.probe(folder / frame['file'])[:2]
                self.assertEqual(size, (frame['width'], frame['height']))
        self.assertFalse(list(self.folder.glob('*.partial')))
        before = {p: p.read_bytes() for p in folder.iterdir()}
        code, again = run(self.folder / 'bug.mp4')
        self.assertEqual((code, again['error']), (2, 'output_exists'))
        self.assertEqual(before, {p: p.read_bytes() for p in folder.iterdir()})

    def test_settings(self):
        code, result = run(self.folder / 'bug.mp4', '--full-frames', '--long-edge', 640)
        self.assertEqual((code, Path(result['output']).name), (0, 'bug-keyframes640-full'))
        sizes = {(f['width'], f['height']) for f in self.frames(result) if 'file' in f}
        self.assertEqual(sizes, {(640, 360)})

    def test_dry_run(self):
        source = self.folder / 'plan.mp4'
        make(source, '-f', 'lavfi', '-i', 'color=white:s=320x240:d=1')
        before = sorted(self.folder.iterdir())
        code, result = run(source, '--dry-run')
        self.assertEqual((code, result['dry_run'], result['output_exists']), (0, True, False))
        self.assertEqual(sorted(self.folder.iterdir()), before)

    def test_portrait_with_sound(self):
        source = self.folder / 'phone.mp4'
        make(source, '-f', 'lavfi', '-i', SCREEN.format(size='720x1280', seconds=4) + ',' + TOAST.format(1, 2),
             '-f', 'lavfi', '-i', 'sine=d=4', '-c:a', 'aac')
        code, result = run(source, '--full-frames')
        frames = self.frames(result)
        self.assertEqual(code, 0)
        self.assertEqual((frames[0]['width'], frames[0]['height']), (540, 960))
        self.assertTrue(any(1 <= f['time'] < 2 for f in frames))

    def test_one_frame(self):
        source = self.folder / 'one.mp4'
        make(source, '-f', 'lavfi', '-i', 'color=white:s=320x240:r=10', '-frames:v', '1')
        code, result = run(source)
        self.assertEqual((code, result.get('images')), (0, 1), result)

    def test_problems(self):
        sound, damaged = self.folder / 'sound.m4a', self.folder / 'damaged.mp4'
        make(sound, '-f', 'lavfi', '-i', 'sine=d=1', '-c:a', 'aac')
        damaged.write_bytes(b'not a video')
        for arguments, code, error in (((sound,), 2, 'no_video'), ((damaged,), 1, 'ffprobe_failed'),
                                       ((self.folder / 'none.mp4',), 2, 'input_missing'),
                                       ((damaged, '--long-edge', 100), 2, 'invalid_arguments')):
            self.assertEqual((run(*arguments)[0], run(*arguments)[1]['error']), (code, error))

    def test_unfinished_run(self):
        source = self.folder / 'stop.mp4'
        make(source, '-f', 'lavfi', '-i', 'color=white:s=320x240:d=1')
        partial = self.folder / 'stop-keyframes.partial'
        with mock.patch.object(keyframes, 'write', side_effect=KeyboardInterrupt), \
                mock.patch.object(sys, 'argv', ['keyframes.py', str(source)]), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            keyframes.main()
        self.assertFalse(partial.exists() or (self.folder / 'stop-keyframes').exists())
        partial.mkdir()  # Not from this run, so it is left alone.
        self.assertEqual(run(source)[1]['error'], 'output_exists')
        self.assertTrue(partial.exists())

    def test_tokens(self):
        self.assertEqual(keyframes.tokens(960, 540), 700)
        self.assertEqual(keyframes.tokens(28, 29), 2)
        self.assertLessEqual(keyframes.tokens(8000, 8000), 4784)


if __name__ == '__main__':
    unittest.main()
