from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock

import credit
import gui


def make(path, size='320x180', rate='30', seconds=1, sound=True, pixels='yuv420p'):
    audio = ['-f', 'lavfi', '-i', 'sine=sample_rate=44100'] if sound else []
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc2=size={size}:rate={rate}', *audio,
                    '-t', str(seconds), '-c:v', 'ffv1', '-pix_fmt', pixels, *(['-c:a', 'aac'] if sound else []),
                    str(path)], check=True)


def frames(path):
    text = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:v', '-f', 'framemd5', '-'])
    return [line.split(b',')[-1].strip() for line in text.splitlines() if not line.startswith(b'#')]


class EndCardTest(unittest.TestCase):
    def check(self, name='clip.mkv', **options):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / name
            make(source, **options)
            original = source.read_bytes()
            output, before, after, warning = gui.Encoder().convert(source, False)
            self.assertIsNone(warning)
            plain = frames(output)
            size = credit.add_end_card(output, before)
            self.assertEqual(size, output.stat().st_size)
            joined = frames(output)
            self.assertEqual(joined[:len(plain)], plain)
            rate = float(Fraction(options.get('rate', '30')))
            self.assertAlmostEqual(len(joined) - len(plain), rate * credit.CARD_SECONDS, delta=1)
            self.assertEqual(credit.probe(output)[1] is not None, options.get('sound', True))
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(len(list(Path(folder).iterdir())), 2)

    def test_landscape(self):
        self.check("it's a clip.mkv")

    def test_portrait_silent(self):
        self.check(size='180x320', sound=False)

    def test_ntsc_rate(self):
        self.check(rate='30000/1001')

    def test_ten_bit(self):
        self.check(pixels='yuv420p10le')

    def test_lines(self):
        self.assertEqual(credit.card_lines(288629518, 6422807)[:2], ['97.7% smaller', '288.6 MB to 6.4 MB'])
        self.assertEqual(credit.card_lines(100, 95), ['Made with jVideoMunch'])
        self.assertEqual(credit.card_lines(100, 150), ['Made with jVideoMunch'])


class EncoderTest(unittest.TestCase):
    def test_existing_output_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'clip.mkv'
            make(source)
            existing = Path(folder) / 'clip-crf62-opus48.mp4'
            existing.write_bytes(b'keep me')
            with self.assertRaisesRegex(RuntimeError, 'already exists'):
                gui.Encoder().convert(source, True)
            self.assertEqual(existing.read_bytes(), b'keep me')

    def test_card_failure_keeps_the_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'clip.mkv'
            make(source)
            with mock.patch.object(credit, 'render_card', side_effect=RuntimeError('no font')):
                output, _, size, warning = gui.Encoder().convert(source, True)
            self.assertIn('no font', warning)
            self.assertEqual(output.stat().st_size, size)
            self.assertAlmostEqual(len(frames(output)), 30, delta=2)

    def test_cancel_removes_partial_output(self):
        import threading
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'clip.mkv'
            make(source, size='1280x720', seconds=20)
            encoder = gui.Encoder()
            output = Path(folder) / 'clip-crf62-opus48.mp4'

            def stop_when_started():
                while not output.exists():
                    time.sleep(.02)
                encoder.stop()
            threading.Thread(target=stop_when_started, daemon=True).start()
            with self.assertRaises(gui.Cancelled):
                encoder.convert(source, True)
            self.assertFalse(output.exists())


class LicenseTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.dict(os.environ, JVIDEOMUNCH_HOME=folder.name)
        patch.start()
        self.addCleanup(patch.stop)

    def activate(self, state, key, answer):
        with mock.patch.object(credit, 'check_server', return_value=answer):
            return credit.activate(state, key)[0]

    def test_choice_sticks_only_with_a_license(self):
        self.assertTrue(credit.credit_at_startup({}))
        self.assertTrue(credit.credit_at_startup({'credit': False}))
        self.assertTrue(credit.credit_at_startup({'credit': False, 'license': 'K', 'valid': False}))
        self.assertFalse(credit.credit_at_startup({'credit': False, 'license': 'K', 'valid': True}))

    def test_activation(self):
        good = self.activate({}, ' K ', (True, None))
        self.assertTrue(credit.licensed(good))
        self.assertEqual(good['license'], 'K')
        self.assertTrue(credit.licensed(self.activate(good, 'K', None)), 'an outage must not revoke')
        self.assertEqual(self.activate(good, 'TYPO', (False, 'no')), good)
        self.assertFalse(credit.licensed(self.activate(good, 'K', (False, 'revoked'))))
        self.assertFalse(credit.licensed(self.activate({}, 'K', None)))
        self.assertFalse(credit.licensed(self.activate(good, '', None)))

    def test_server_answers(self):
        for body, expected in [({'valid': True}, (True, None)), ({'valid': False, 'error': 'no'}, (False, 'no')),
                               ({'valid': False, 'error': 'Unknown product.'}, None), ([], None)]:
            reply = mock.MagicMock()
            reply.__enter__.return_value.read.return_value = json.dumps(body).encode()
            with mock.patch('urllib.request.urlopen', return_value=reply) as call:
                self.assertEqual(credit.check_server('SECRET'), expected)
            self.assertNotIn('SECRET', call.call_args[0][0].full_url)

    def test_restart_rechecks_the_box(self):
        def app():
            try:
                root = tk.Tk()
            except tk.TclError as exc:
                self.skipTest(f'no display: {exc}')
            root.withdraw()
            self.addCleanup(lambda: root.destroy())
            return gui.App(root)

        first = app()
        self.assertTrue(first.credit.get())
        with mock.patch.object(first, 'ask_to_support', return_value=False):
            first.credit.set(False)
            first.toggle_credit()
            self.assertTrue(first.credit.get(), 'Keep it on restores the check mark')
        with mock.patch.object(first, 'ask_to_support', return_value=True):
            first.credit.set(False)
            first.toggle_credit()
        self.assertFalse(first.credit.get())
        self.assertTrue(app().credit.get(), 'without a license the box returns')

        with mock.patch.object(first, 'ask_to_support') as ask:
            first.finish_activation({'license': 'K', 'valid': True, 'checked_at': time.time()}, '')
            first.credit.set(True)
            first.toggle_credit()
            first.credit.set(False)
            first.toggle_credit()
            ask.assert_not_called()
        self.assertFalse(app().credit.get(), 'with a license the choice sticks')


if __name__ == '__main__':
    unittest.main()
