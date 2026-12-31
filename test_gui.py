from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import tkinter as tk
import unittest
from unittest import mock

import compare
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
    def check(self, name='clip.mkv', settings=(), **options):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / name
            make(source, **options)
            original = source.read_bytes()
            output, before, after, warning = gui.Encoder().convert(source, False, *settings)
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

    def test_slider_ends(self):
        self.check(settings=('--crf', str(gui.FORMATS['av1']['best']), '--audio-kbps', str(gui.FORMATS['av1']['audio'][0])))
        self.check(settings=('--crf', str(gui.FORMATS['av1']['best']), '--audio-kbps', str(gui.FORMATS['av1']['audio'][-1])))

    def test_h264(self):
        for options in ({}, dict(size='180x320', sound=False), dict(rate='30000/1001', pixels='yuv420p10le')):
            with self.subTest(options):
                self.check(settings=('--h264',), **options)

    def test_h264_headers_match(self):  # Strict players read only the first set of headers.
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'clip.mkv'
            make(source)
            output = gui.Encoder().convert(source, True, '--h264', '--crf', '33', '--audio-kbps', '48')[0]
            data = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(output), '-map', '0:v', '-c', 'copy',
                                            '-bsf:v', 'h264_mp4toannexb', '-f', 'h264', '-'])
            units = data.replace(b'\0\0\0\1', b'\0\0\1').split(b'\0\0\1')
            for kind in (7, 8):
                self.assertEqual(len({u.rstrip(b'\0') for u in units if u and u[0] & 31 == kind}), 1)

    def test_lines(self):
        self.assertEqual(credit.card_lines(288629518, 6422807)[:2], ['97.7% smaller', '288.6 MB to 6.4 MB'])
        self.assertEqual(credit.card_lines(100, 95), ['Made with jVideoMunch'])
        self.assertEqual(credit.card_lines(100, 150), ['Made with jVideoMunch'])


class EncoderTest(unittest.TestCase):
    def test_existing_output_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'clip.mkv'
            make(source)
            existing = Path(folder) / 'clip-crf47-opus48.mp4'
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
            output = Path(folder) / 'clip-crf47-opus48.mp4'

            def stop_when_started():
                while not output.exists():
                    time.sleep(.02)
                encoder.stop()
            threading.Thread(target=stop_when_started, daemon=True).start()
            with self.assertRaises(gui.Cancelled):
                encoder.convert(source, True)
            self.assertFalse(output.exists())

    def test_keyframes(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'clip.mkv'
            make(source)
            output, count = gui.Encoder().keyframes(source)
            self.assertEqual(output, Path(folder) / 'clip-keyframes')
            self.assertEqual(len(list(output.glob('*.jpg'))), count)
            self.assertGreater(count, 0)
            with self.assertRaisesRegex(RuntimeError, 'already exists'):
                gui.Encoder().keyframes(source)

    def test_cancel_keyframes(self):
        with tempfile.TemporaryDirectory() as folder:
            source, partial = Path(folder) / 'clip.mkv', Path(folder) / 'clip-keyframes.partial'
            make(source)
            encoder, real = gui.Encoder(), gui.Encoder.run

            def run(self, *command):
                if '--dry-run' in command:
                    return real(self, *command)
                made.mkdir()
                (made / '001.jpg').write_bytes(b'x')
                raise gui.Cancelled
            for made in (partial, Path(folder) / 'clip-keyframes'):  # While saving, and just as it finished.
                with mock.patch.object(gui.Encoder, 'run', run), self.assertRaises(gui.Cancelled):
                    encoder.keyframes(source)
                self.assertEqual(list(Path(folder).iterdir()), [source])
            partial.mkdir()  # Not from this run, so it is left alone.
            with self.assertRaisesRegex(RuntimeError, 'unfinished run'):
                gui.Encoder().keyframes(source)
            self.assertTrue(partial.exists())

    def test_sample(self):
        for name, seconds, sound in [('long.mkv', 30, True), ('short.avi', 3, False)]:
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                source, temp = Path(folder) / name, Path(folder) / 'temp'
                temp.mkdir()
                make(source, seconds=seconds, sound=sound)
                original = source.read_bytes()
                encoder = gui.Encoder()
                piece, output, estimate = encoder.sample(source, temp, '--crf', '50', '--audio-kbps', '32')
                self.assertEqual(set(temp.iterdir()), {piece, output})
                length = encoder.seconds(output)
                self.assertAlmostEqual(length, min(seconds, gui.SAMPLE_SECONDS), delta=.5)
                self.assertAlmostEqual(estimate, output.stat().st_size * seconds / length, delta=estimate * .05)
                self.assertEqual(credit.probe(output)[1] is not None, sound)
                self.assertEqual(source.read_bytes(), original)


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


class CompareTest(unittest.TestCase):
    """Check compared frames against a full decode and a search through every original frame."""

    def pictures(self, path):
        data = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:v:0', '-fps_mode',
                                        'passthrough', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
        size = 320 * 180 * 3
        return [data[i:i + size] for i in range(0, len(data), size)]

    def matches(self, before, after, count=None):
        frames = compare.Frames(before, after, count)
        frames.load()
        originals, copies = self.pictures(before), self.pictures(after)
        self.assertEqual(len(set(originals)), len(originals), 'the test needs frames that all differ')
        self.assertEqual(len(frames.times), count or len(copies))
        last = len(frames.times) - 1
        for index in sorted({0, 1, 2, last // 3, last // 2, last // 2 + 1, last - 1, last}):
            original, copy = (data.split(b'\n', 3)[3] for data in frames.pair(index))
            self.assertTrue(copy == copies[index], f'frame {index} of the copy')  # Repeats can be identical.
            truth = min(range(len(originals)),
                        key=lambda i: compare.difference(originals[i][::31], copies[index][::31]))
            self.assertEqual(originals.index(original), truth, f'frame {index} of the copy')

    def check(self, name, *options, seconds=3, filters='null', card=False, settings=()):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / name
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=30',
                            '-f', 'lavfi', '-i', 'sine=sample_rate=44100', '-t', str(seconds), '-vf', filters,
                            '-pix_fmt', 'yuv420p', *options, str(source)], check=True)
            encoder = gui.Encoder()
            output, _, _, warning = encoder.convert(source, card, *settings)
            self.assertIsNone(warning)
            self.matches(source, output, encoder.frames)

    def test_b_frames_and_summary_screen(self):
        self.check('clip.mp4', '-c:v', 'libx264', '-bf', '3', card=True)

    def test_h264_copy(self):
        self.check('clip.mp4', '-c:v', 'libx264', '-bf', '3', card=True, settings=('--h264',))

    def test_variable_rate(self):
        self.check('clip.mp4', '-c:v', 'libx264', '-fps_mode', 'vfr', card=True,
                   filters=r"select='not(between(mod(n\,20)\,3\,8))+eq(n\,0)'")

    def test_ten_bit(self):
        self.check('clip.mkv', '-c:v', 'ffv1', '-pix_fmt', 'yuv420p10le')

    def test_avi(self):  # Stores no times for some frames.
        self.check('clip.avi', '-c:v', 'mpeg4', '-bf', '2')

    def test_transport_stream(self):  # Starts at 1.4 seconds, not zero.
        self.check('clip.ts', '-c:v', 'libx264', '-bf', '2')

    def test_late_video(self):
        self.check('clip.mkv', '-c:v', 'libx264', filters='setpts=PTS+0.5/TB', card=True)

    def test_window(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'no display: {exc}')
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'clip.mkv'
            make(source, size='1280x720')
            output = gui.Encoder().convert(source, False)[0]
            window = compare.Window(root, 'clip', compare.Frames(source, output))

            def settle():
                deadline = time.time() + 20
                while not window.message.get().startswith('Drag'):
                    self.assertLess(time.time(), deadline, window.message.get())
                    root.update()
                    time.sleep(.01)
            settle()
            self.assertEqual(window.index, 15)
            self.assertEqual(window.images[0].width(), window.images[1].width())
            window.step(1)
            window.actual.set(True)
            window.ask()
            settle()
            self.assertEqual((window.index, window.images[1].width(), window.images[1].height()), (16, 1280, 720))
            for share in (0, .25, 1):
                window.divider = share
                window.place()
                root.update()
                self.assertAlmostEqual(window.right.winfo_x(), share * window.left.winfo_width(), delta=1)
                self.assertEqual(window.right.coords('frame')[0] + window.right.winfo_x(), window.left.coords('frame')[0])
            window.close()
            window.close()

    def test_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'clip.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=30',
                            '-t', '25', '-c:v', 'libx264', '-g', '100', str(source)], check=True)
            piece, output, _ = gui.Encoder().sample(source, folder)
            self.matches(piece, output)


class SliderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.dict(os.environ, JVIDEOMUNCH_HOME=folder.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.clip = self.folder / 'clip.mp4'
        self.clip.write_bytes(b'x' * 1000)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'no display: {exc}')
        self.root.withdraw()
        self.app = gui.App(self.root, [str(self.clip)])
        self.addCleanup(self.app.close)

    def test_positions(self):
        app = self.app
        self.assertEqual(app.settings(), ('--crf', '47', '--audio-kbps', '48'))
        app.sliders[0].set(38)
        app.sliders[1].set(4.6)
        self.assertEqual(app.settings(), ('--crf', '24', '--audio-kbps', '128'))
        self.assertEqual((app.video_text.get(), app.audio_text.get()), ('CRF 24', '128 kbps'))
        app.reset()
        self.assertEqual((app.video_text.get(), app.audio_text.get()), ('CRF 47 (default)', '48 kbps (default)'))

    def test_format(self):
        app = self.app
        app.format_buttons[1].invoke()
        self.assertEqual(app.settings(), ('--h264', '--crf', '23', '--audio-kbps', '96'))
        self.assertEqual((app.video_text.get(), app.audio_text.get()), ('CRF 23 (default)', '96 kbps (default)'))
        app.sliders[0].set(99)
        app.sliders[1].set(99)
        self.assertEqual(app.settings(), ('--h264', '--crf', '17', '--audio-kbps', '192'))
        app.format_buttons[0].invoke()
        self.assertEqual(app.settings(), ('--crf', '47', '--audio-kbps', '48'))

    def test_closing_message(self):
        for state, answer, asked, opened in [
                ({}, 'Close', 1, 0), ({}, 'Visit jCodeMunch.com', 1, 1),
                ({'license': 'K', 'valid': False}, 'Close', 1, 0), ({'license': 'K', 'valid': True}, 'Close', 0, 0)]:
            with self.subTest(state=state, answer=answer), mock.patch('webbrowser.open') as browser, \
                    mock.patch.object(self.app, 'ask', return_value=answer) as ask, \
                    mock.patch.object(self.app, 'close') as close:
                self.app.state, self.app.leaving = state, False
                self.app.leave()
                self.app.leave()  # A second click while the message is open does nothing.
                self.assertEqual((ask.call_count, browser.call_count, close.call_count), (asked, opened, 1))

    def test_support_choices(self):
        with mock.patch('webbrowser.open') as browser, mock.patch.object(self.app, 'ask') as ask:
            for answer, off, visits in [('Keep it on', False, 0), ('Turn off for now', True, 0),
                                        ('Support jVideoMunch', True, 1)]:
                ask.return_value = answer
                self.assertEqual(self.app.ask_to_support(), off)
                self.assertEqual(browser.call_count, visits)

    def test_moving_a_slider_allows_another_run(self):
        app, item = self.app, str(self.clip.absolute())
        with mock.patch('threading.Thread') as thread:
            app.start()
        self.assertEqual(thread.call_args[1]['args'][-1], app.settings())
        self.assertTrue(app.sliders[0].instate(['disabled']))
        app.events.put(('done', item, (self.clip, 1000, 100, None, None)))
        app.events.put(('finished', None, False))
        app.poll()
        self.root.update()
        self.assertEqual(app.waiting(), [])
        app.sliders[0].set(10)
        self.assertEqual(app.waiting(), [item])
        self.assertTrue(app.start_button.instate(['!disabled']))

    def test_keyframes_button(self):
        app, item = self.app, str(self.clip.absolute())
        self.assertTrue(app.keyframes_button.instate(['disabled']))
        app.table.selection_set(item)
        self.root.update()
        with mock.patch('threading.Thread'):
            app.keyframes_button.invoke()
        self.assertTrue(app.keyframes_button.instate(['disabled']))
        self.assertTrue(app.cancel_button.instate(['!disabled']))
        app.events.put(('keyframes', item, (self.folder / 'clip-keyframes', 1)))
        app.poll()
        self.assertEqual(app.message.get(), 'Saved 1 image in clip-keyframes, next to your original.')
        self.assertTrue(app.show_button.instate(['!disabled']))
        self.assertTrue(app.start_button.instate(['!disabled']))  # The video can still be compressed.
        with mock.patch('threading.Thread'):
            app.keyframes_button.invoke()
        app.finish_keyframes(item, 'clip.mp4: clip-keyframes already exists')
        self.assertIn('already exists', app.message.get())

    def test_sample_message(self):
        app, item = self.app, str(self.clip.absolute())
        with mock.patch.object(gui, 'open_file') as opened:
            app.finish_sample(item, (self.clip, self.clip, 250))
        app.refresh()
        self.assertTrue(app.compare_button.instate(['!disabled']))
        opened.assert_called_once_with(self.clip)
        self.assertIn('about 75% smaller', app.message.get())
        with mock.patch.object(gui, 'open_file', side_effect=OSError):
            app.finish_sample(item, (self.clip, self.clip, 2000))
        self.assertIn('no smaller than the original', app.message.get())
        self.assertIn('No app could open', app.message.get())
        self.assertEqual(app.table.set(item, 'status'), 'Ready')


if __name__ == '__main__':
    unittest.main()
