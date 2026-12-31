"""jVideoMunch desktop app. A small window around shrink.py with an optional end card."""
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, font, ttk
import webbrowser

import compare
import credit

SHRINK = Path(__file__).with_name('shrink.py')
KEYFRAMES = Path(__file__).with_name('keyframes.py')
# pythonw has no console, so FFmpeg would open one. Use python.exe with a hidden console.
PYTHON = str(Path(sys.executable).with_name('python.exe')) if sys.executable.lower().endswith('pythonw.exe') \
    else sys.executable
# Each default is the same as in shrink.py.
FORMATS = {
    'av1': dict(label='Smallest files (AV1)', flags=(), smallest=62, best=24, crf=47,
                audio=[24, 32, 48, 64, 96, 128], kbps=48),
    'h264': dict(label='Plays almost anywhere (H.264)', flags=('--h264',), smallest=33, best=17, crf=23,
                 audio=[48, 64, 96, 128, 160, 192], kbps=96),
}
SAMPLE_SECONDS = 10
JCODEMUNCH_URL = 'https://jcodemunch.com'
VIDEO_TYPES = [('Videos', '*.mp4 *.mov *.mkv *.m4v *.webm *.avi'), ('All files', '*.*')]


class Cancelled(Exception):
    pass


def open_file(path):
    if os.name == 'nt':
        os.startfile(path)
    else:
        subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(path)])


class Encoder:
    """Runs one video at a time and can stop it."""

    def __init__(self):
        self.process = None
        self.frames = None  # Frames in the last copy, without the summary screen.
        self.cancelled = threading.Event()

    def run(self, *command):
        """Return (exit code, stdout, stderr text)."""
        extra = dict(creationflags=credit.NO_WINDOW) if os.name == 'nt' else dict(start_new_session=True)
        try:
            self.process = subprocess.Popen([str(part) for part in command], stdin=subprocess.DEVNULL,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **extra)
        except FileNotFoundError:
            raise RuntimeError(f'{command[0]} was not found. Check that FFmpeg is installed and on PATH.') from None
        if self.cancelled.is_set():
            self.stop()
        stdout, stderr = self.process.communicate()
        if self.cancelled.is_set():
            raise Cancelled
        return self.process.returncode, stdout, stderr.decode(errors='replace').strip()

    def shrink(self, source, *options, tool=SHRINK):
        _, stdout, problem = self.run(PYTHON, tool, source, '--json', *options)
        try:
            result = json.loads(stdout)
        except ValueError:
            raise RuntimeError(problem[-600:] or f'{tool.name} failed') from None
        if not result['ok']:
            raise RuntimeError(result['message'].strip().splitlines()[-1])
        return result

    def seconds(self, path):
        code, stdout, problem = self.run('ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                         '-of', 'json', path)
        try:
            length = float(json.loads(stdout)['format']['duration'])
        except (ValueError, KeyError):
            length = 0
        if code or length <= 0:
            raise RuntimeError(problem[-600:] or 'Could not read the length of this video')
        return length

    def sample(self, source, folder, *options):
        """Compress a short piece from the middle. Return (original piece, compressed piece,
        estimated bytes for the whole video)."""
        total = self.seconds(source)
        piece = Path(folder) / 'sample.mkv'
        # Copying keeps the original quality. The piece starts at a keyframe, so it can run long.
        code, _, problem = self.run('ffmpeg', '-y', '-nostdin', '-v', 'error', '-fflags', '+genpts',
                                    '-ss', max(0, (total - SAMPLE_SECONDS) / 2), '-t', SAMPLE_SECONDS, '-i', source,
                                    '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy', piece)
        if code:
            raise RuntimeError(problem[-600:] or 'Could not cut a sample from this video')
        result = self.shrink(piece, *options)
        output = Path(result['output'])
        return piece, output, round(result['output_bytes'] * total / self.seconds(output))

    def convert(self, source, with_credit, *options):
        """Return (output path, original bytes, final bytes, warning)."""
        plan = self.shrink(source, '--dry-run', *options)
        output = Path(plan['output'])
        if plan['output_exists']:
            raise RuntimeError(f'{output.name} already exists')
        try:
            result = self.shrink(source, *options)
        except Cancelled:
            output.unlink(missing_ok=True)  # Partial file from this run. It did not exist before.
            raise
        size, warning = result['output_bytes'], None
        self.frames = None
        if with_credit:
            try:
                self.frames = int(credit.probe(output)[0]['nb_frames'])
                size = credit.add_end_card(output, result['input_bytes'])
            except Exception as exc:
                warning = f'Saved without the summary screen: {exc}'
        return output, result['input_bytes'], size, warning

    def keyframes(self, source):
        """Save key moments as images. Return (folder, number of images)."""
        plan = self.shrink(source, '--dry-run', tool=KEYFRAMES)
        folder = Path(plan['output'])
        partial = folder.with_name(folder.name + '.partial')
        if folder.exists():
            raise RuntimeError(f'{folder.name} already exists')
        if partial.exists():
            raise RuntimeError(f'{partial.name} is left from an unfinished run. Delete it and try again.')
        try:
            return folder, self.shrink(source, tool=KEYFRAMES)['images']
        except Cancelled:
            for path in (partial, folder):  # From this run. Neither existed before.
                shutil.rmtree(path, ignore_errors=True)
            raise

    def stop(self):
        self.cancelled.set()
        process = self.process
        if process and process.poll() is None:
            if os.name == 'nt':  # Stop shrink.py and the FFmpeg it started.
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(process.pid)],
                               capture_output=True, creationflags=credit.NO_WINDOW)
            else:
                os.killpg(process.pid, signal.SIGTERM)


class App:
    def __init__(self, root, files=()):
        self.root = root
        self.state = credit.load()
        self.encoder = None
        self.events = queue.Queue()
        self.outputs = {}
        self.tried = {}  # The settings last used for each video.
        self.failed = set()
        self.samples = []
        self.leaving = False
        self.pairs = {}  # What Compare shows for each video: (before, after, frame count, title).
        self.comparison = None
        root.title('jVideoMunch')
        root.protocol('WM_DELETE_WINDOW', self.leave)
        page = ttk.Frame(root, padding=16)
        page.pack(fill='both', expand=True)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)

        ttk.Label(page, text='Make videos dramatically smaller', font=('Segoe UI', 16, 'bold')).grid(sticky='w')
        ttk.Label(page, text='Everything runs on this computer. Your originals are never changed.').grid(
            row=1, sticky='w', pady=(0, 10))

        ttk.Style(root).configure('Treeview', rowheight=font.nametofont('TkDefaultFont').metrics('linespace') + 8)
        columns = dict(before=('Original', 90), after=('New size', 90), saved=('Saved', 70), status=('Status', 210))
        self.table = ttk.Treeview(page, columns=list(columns), height=6)
        self.table.heading('#0', text='Video', anchor='w')
        self.table.column('#0', width=210)
        for name, (title, width) in columns.items():
            anchor = 'w' if name == 'status' else 'e'
            self.table.heading(name, text=title, anchor=anchor)
            self.table.column(name, width=width, anchor=anchor, stretch=name == 'status')
        self.table.grid(row=2, sticky='nsew')
        self.table.bind('<<TreeviewSelect>>', lambda _: self.refresh())

        bar = ttk.Frame(page)
        bar.grid(row=3, sticky='ew', pady=10)
        self.add_button = ttk.Button(bar, text='Add videos...', command=self.choose)
        self.start_button = ttk.Button(bar, text='Compress', command=self.start)
        self.cancel_button = ttk.Button(bar, text='Cancel', command=self.cancel)
        self.show_button = ttk.Button(bar, text='Show in folder', command=self.show)
        self.compare_button = ttk.Button(bar, text='Compare', command=self.compare)
        self.keyframes_button = ttk.Button(bar, text='Save key frames', command=self.save_keyframes)
        for button in (self.add_button, self.start_button, self.cancel_button, self.show_button, self.compare_button,
                       self.keyframes_button):
            button.pack(side='left', padx=(0, 8))
        row = ttk.Frame(page)
        row.grid(row=4, sticky='ew', pady=(0, 10))
        self.progress = ttk.Progressbar(row, mode='indeterminate')
        self.message = tk.StringVar(value='Add one or more videos to begin.')
        ttk.Label(row, textvariable=self.message, wraplength=640).pack(side='bottom', anchor='w')

        levels = ttk.LabelFrame(page, text='Size and quality', padding=12)
        levels.grid(row=5, sticky='ew', pady=(0, 10))
        levels.columnconfigure(2, weight=1)
        self.video_level, self.audio_level = tk.DoubleVar(), tk.DoubleVar()
        self.video_text, self.audio_text = tk.StringVar(), tk.StringVar()
        self.sliders = []
        self.format = tk.StringVar(value='av1')
        ttk.Label(levels, text='Format').grid(row=0, sticky='w', padx=(0, 12), pady=3)
        row = ttk.Frame(levels)
        row.grid(row=0, column=1, columnspan=4, sticky='w')
        self.format_buttons = [ttk.Radiobutton(row, text=choice['label'], value=name, variable=self.format,
                                               command=self.reset) for name, choice in FORMATS.items()]
        for button in self.format_buttons:
            button.pack(side='left', padx=(0, 16))
        for row, (name, level, text) in enumerate((('Video', self.video_level, self.video_text),
                                                   ('Audio', self.audio_level, self.audio_text)), 1):
            ttk.Label(levels, text=name).grid(row=row, sticky='w', padx=(0, 12), pady=3)
            ttk.Label(levels, text='Smallest file').grid(row=row, column=1)
            slider = ttk.Scale(levels, variable=level, from_=0, to=1, command=self.snap)
            slider.grid(row=row, column=2, sticky='ew', padx=8)
            self.sliders.append(slider)
            ttk.Label(levels, text='Best quality').grid(row=row, column=3)
            ttk.Label(levels, textvariable=text, width=18, anchor='e').grid(row=row, column=4)
        row = ttk.Frame(levels)
        row.grid(row=3, columnspan=5, sticky='w', pady=(8, 0))
        self.sample_button = ttk.Button(row, text=f'Try {SAMPLE_SECONDS} seconds', command=self.try_sample)
        self.reset_button = ttk.Button(row, text='Reset to defaults', command=self.reset)
        for button in (self.sample_button, self.reset_button):
            button.pack(side='left', padx=(0, 8))
        self.reset()

        box = ttk.LabelFrame(page, text='Settings', padding=12)
        box.grid(row=6, sticky='ew')
        box.columnconfigure(1, weight=1)
        self.credit = tk.BooleanVar(value=credit.credit_at_startup(self.state))
        ttk.Checkbutton(box, text='Add a 2-second summary screen and jVideoMunch credit to the end of each video',
                        variable=self.credit, command=self.toggle_credit).grid(columnspan=4, sticky='w')
        ttk.Label(box, text='License key').grid(row=1, sticky='w', pady=(10, 0))
        self.key = tk.StringVar(value=self.state.get('license', ''))
        self.key_entry = ttk.Entry(box, textvariable=self.key)
        self.key_entry.grid(row=1, column=1, sticky='ew', padx=8, pady=(10, 0))
        self.activate_button = ttk.Button(box, text='Activate', command=self.activate)
        self.activate_button.grid(row=1, column=2, pady=(10, 0))
        if credit.SUPPORT_URL:
            ttk.Button(box, text='Support jVideoMunch', command=self.get_license).grid(row=1, column=3, padx=(8, 0), pady=(10, 0))
        self.license_text = tk.StringVar(value='Licensed. Thank you!' if credit.licensed(self.state) else
                                         'A jVideoMunch license remembers this setting. One-time payment, you choose the amount.')
        ttk.Label(box, textvariable=self.license_text, wraplength=640).grid(row=2, columnspan=4, sticky='w', pady=(6, 0))

        self.add(files)
        self.refresh()
        root.update_idletasks()
        root.minsize(max(700, bar.winfo_reqwidth() + 32), 520)  # Room for every button.
        root.after(100, self.poll)
        if credit.needs_recheck(self.state):
            self.activate(quiet=True)

    # Size and quality

    def settings(self):
        choice = FORMATS[self.format.get()]
        return (*choice['flags'], '--crf', str(choice['smallest'] - round(self.video_level.get())),
                '--audio-kbps', str(choice['audio'][round(self.audio_level.get())]))

    def snap(self, _=None):
        for level in (self.video_level, self.audio_level):
            level.set(round(level.get()))
        choice = FORMATS[self.format.get()]
        _, crf, _, kbps = self.settings()[-4:]
        self.video_text.set(f'CRF {crf}' + (' (default)' if int(crf) == choice['crf'] else ''))
        self.audio_text.set(f'{kbps} kbps' + (' (default)' if int(kbps) == choice['kbps'] else ''))
        self.refresh()

    def reset(self):
        choice = FORMATS[self.format.get()]
        self.sliders[0].configure(to=choice['smallest'] - choice['best'])
        self.sliders[1].configure(to=len(choice['audio']) - 1)
        self.video_level.set(choice['smallest'] - choice['crf'])
        self.audio_level.set(choice['audio'].index(choice['kbps']))
        self.snap()

    def try_sample(self):
        item = (self.table.selection() or self.table.get_children())[0]
        folder = tempfile.mkdtemp(prefix='jvideomunch-')
        self.samples.append(folder)  # Kept until the app closes, because a player may have it open.
        self.encoder = Encoder()
        self.message.set(f'Compressing a short sample of {Path(item).name}...')
        threading.Thread(target=self.sample_work, args=(self.encoder, item, folder, self.settings()),
                         daemon=True).start()
        self.refresh()

    def sample_work(self, encoder, item, folder, settings):
        try:
            result = encoder.sample(item, folder, *settings)
        except Cancelled:
            result = 'Cancelled.'
        except Exception as exc:
            result = f'{Path(item).name}: {exc}'
        self.events.put(('sample', item, result))

    def finish_sample(self, item, result):
        self.encoder = None
        if isinstance(result, str):
            self.message.set(result)
            return
        piece, output, estimate = result
        self.pairs[item] = piece, output, None, f'sample of {Path(item).name}'
        self.table.selection_set(item)
        before = Path(item).stat().st_size
        change = f'about {100 * (1 - estimate / before):.0f}% smaller' if estimate < before else 'no smaller than the original'
        text = (f'Rough estimate for {Path(item).name}: {credit.megabytes(estimate)}, {change}. '
                'This is based on one short piece, so the full video may differ.')
        try:
            open_file(output)
        except OSError:
            text += f' No app could open the sample: {output}'
        self.message.set(text)

    # Key frames

    def save_keyframes(self):
        item = self.table.selection()[0]
        self.encoder = Encoder()
        self.message.set(f'Looking for key moments in {Path(item).name}. Long videos can take several minutes.')
        threading.Thread(target=self.keyframes_work, args=(self.encoder, item), daemon=True).start()
        self.refresh()

    def keyframes_work(self, encoder, item):
        try:
            result = encoder.keyframes(item)
        except Cancelled:
            result = 'Cancelled.'
        except Exception as exc:
            result = f'{Path(item).name}: {exc}'
        self.events.put(('keyframes', item, result))

    def finish_keyframes(self, item, result):
        self.encoder = None
        if isinstance(result, str):
            self.message.set(result)
            return
        folder, count = result
        self.outputs[item] = folder
        self.table.selection_set(item)
        self.message.set(f"Saved {count} image{'' if count == 1 else 's'} in {folder.name}, next to your original.")

    # Videos

    def choose(self):
        self.add(filedialog.askopenfilenames(parent=self.root, filetypes=VIDEO_TYPES))

    def add(self, files):
        for name in files:
            path = str(Path(name).absolute())
            if Path(path).is_file() and not self.table.exists(path):
                self.table.insert('', 'end', iid=path, text=Path(path).name,
                                  values=(credit.megabytes(Path(path).stat().st_size), '', '', 'Ready'))
        self.refresh()

    def waiting(self):
        """New videos, or else the selected ones if the sliders have moved since they were compressed."""
        return ([i for i in self.table.get_children() if self.table.set(i, 'status') in ('Ready', 'Cancelled')]
                or [i for i in self.table.selection() if self.tried.get(i) != self.settings()])

    def refresh(self):
        busy = self.encoder is not None
        chosen = self.table.selection()
        self.start_button.state(['disabled' if busy or not self.waiting() else '!disabled'])
        self.cancel_button.state(['!disabled' if busy else 'disabled'])
        self.show_button.state(['!disabled' if chosen and chosen[0] in self.outputs else 'disabled'])
        self.compare_button.state(['!disabled' if chosen and chosen[0] in self.pairs else 'disabled'])
        self.keyframes_button.state(['!disabled' if chosen and not busy else 'disabled'])
        self.sample_button.state(['disabled' if busy or not self.table.get_children() else '!disabled'])
        for control in (*self.sliders, *self.format_buttons, self.reset_button):
            control.state(['disabled' if busy else '!disabled'])
        if busy:
            self.progress.pack(fill='x', pady=(0, 6))
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.pack_forget()

    def start(self):
        items, settings = self.waiting(), self.settings()
        self.failed.clear()
        for item in items:
            self.tried[item] = settings
            self.outputs.pop(item, None)
            self.pairs.pop(item, None)
            self.table.set(item, 'after', '')
            self.table.set(item, 'saved', '')
            self.table.set(item, 'status', 'Ready')
        self.encoder = Encoder()
        self.message.set('Compressing. Long videos can take a while.')
        threading.Thread(target=self.work, args=(self.encoder, items, self.credit.get(), settings),
                         daemon=True).start()
        self.refresh()

    def work(self, encoder, items, with_credit, settings):
        for item in items:
            if encoder.cancelled.is_set():
                break
            self.events.put(('status', item, 'Compressing...'))
            try:
                self.events.put(('done', item, (*encoder.convert(item, with_credit, *settings), encoder.frames)))
            except Cancelled:
                self.events.put(('status', item, 'Cancelled'))
            except Exception as exc:
                self.events.put(('failed', item, str(exc)))
        self.events.put(('finished', None, encoder.cancelled.is_set()))

    def poll(self):
        while not self.events.empty():
            kind, item, value = self.events.get()
            if kind == 'status':
                self.table.set(item, 'status', value)
            elif kind == 'sample':
                self.finish_sample(item, value)
            elif kind == 'keyframes':
                self.finish_keyframes(item, value)
            elif kind == 'failed':
                self.failed.add(item)
                self.table.set(item, 'status', value)
                self.message.set(f'{Path(item).name}: {value}')
            elif kind == 'done':
                output, before, after, warning, frames = value
                self.outputs[item] = output
                self.pairs[item] = item, output, frames, Path(item).name
                self.table.item(item, values=(credit.megabytes(before), credit.megabytes(after),
                                              f'{100 * (1 - after / before):.1f}%', warning or 'Done'))
                self.table.selection_set(item)
            elif kind == 'license':
                self.finish_activation(*value)
            elif kind == 'finished':
                self.encoder = None
                if value:
                    self.message.set('Cancelled.')
                elif not self.failed:
                    self.message.set('Finished. The smaller copies are next to your originals.')
            self.refresh()
        self.root.after(100, self.poll)

    def cancel(self):
        if self.encoder:
            self.message.set('Cancelling...')
            threading.Thread(target=self.encoder.stop, daemon=True).start()

    def show(self):
        output = self.outputs[self.table.selection()[0]]
        if os.name == 'nt':
            subprocess.Popen(f'explorer /select,"{output}"')
        else:
            webbrowser.open(output.parent.as_uri())

    def compare(self):
        if self.comparison:
            self.comparison.close()
        before, after, frames, title = self.pairs[self.table.selection()[0]]
        self.comparison = compare.Window(self.root, title, compare.Frames(before, after, frames))

    def leave(self):
        """Close the app, after a short message if there is no license."""
        if self.leaving:
            return
        self.leaving = True
        if self.encoder:
            self.encoder.stop()
        if not credit.licensed(self.state):
            self.root.deiconify()  # The message would stay hidden behind a minimized window.
            visit = 'Visit jCodeMunch.com'
            if self.ask('Before you go', "Now that you're saving disk space, start saving AI tokens with jCodeMunch!",
                        'jCodeMunch lets AI coding agents fetch just the code they need instead of reading whole files.',
                        visit, 'Close') == visit:
                webbrowser.open(JCODEMUNCH_URL)
        self.close()

    def close(self):
        if self.comparison:
            self.comparison.close()
        if self.encoder:
            self.encoder.stop()
        for folder in self.samples:
            shutil.rmtree(folder, ignore_errors=True)
        self.root.destroy()

    # Credit and license

    def toggle_credit(self):
        if not self.credit.get() and not credit.licensed(self.state) and not self.ask_to_support():
            self.credit.set(True)
        self.remember_credit()

    def remember_credit(self):
        if credit.licensed(self.state):
            self.state['credit'] = self.credit.get()
            credit.save(self.state)

    def ask(self, title, heading, text, *choices):
        """Show a message and return the chosen button. Closing it counts as the last one."""
        answer = tk.StringVar(value=choices[-1])
        window = tk.Toplevel(self.root)
        window.title(title)
        window.transient(self.root)
        window.resizable(False, False)
        page = ttk.Frame(window, padding=20)
        page.pack()
        ttk.Label(page, text=heading, font=('Segoe UI', 13, 'bold'), wraplength=430, justify='left').pack(anchor='w')
        ttk.Label(page, text=text, wraplength=430, justify='left').pack(anchor='w', pady=(8, 16))
        row = ttk.Frame(page)
        row.pack(anchor='e')

        def choose(value):
            answer.set(value)
            window.destroy()

        for choice in choices:
            button = ttk.Button(row, text=choice, command=lambda choice=choice: choose(choice))
            button.pack(side='left', padx=4)
        window.bind('<Escape>', lambda _: window.destroy())
        window.update_idletasks()
        window.geometry(f'+{self.root.winfo_rootx() + 90}+{self.root.winfo_rooty() + 120}')
        button.focus_set()
        window.grab_set()
        self.root.wait_window(window)
        return answer.get()

    def ask_to_support(self):
        """Return True to turn the credit off for this session."""
        support, off, keep = 'Support jVideoMunch', 'Turn off for now', 'Keep it on'
        choice = self.ask('Support jVideoMunch', 'Keep the credit off for good?', (
            'The credit helps other people find jVideoMunch, which is free. A license keeps it off for good: '
            'one-time payment, you choose the amount.\n\n'
            'Or turn it off for now, and it comes back the next time you start the app.'),
            *([support] if credit.SUPPORT_URL else []), off, keep)
        if choice == support:
            self.get_license()
        return choice != keep

    def get_license(self):
        webbrowser.open(credit.SUPPORT_URL)
        self.license_text.set('After checkout, your license key arrives by email. Paste it above and click Activate.')

    def activate(self, quiet=False):
        self.activate_button.state(['disabled'])
        if not quiet:
            self.license_text.set('Checking...')
        state, key = dict(self.state), self.state['license'] if quiet else self.key.get()
        threading.Thread(target=lambda: self.events.put(('license', None, credit.activate(state, key))),
                         daemon=True).start()

    def finish_activation(self, state, message):
        self.activate_button.state(['!disabled'])
        state['credit'] = self.credit.get()
        self.state = state
        credit.save(state)
        self.license_text.set(message)


def main():
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    App(root, sys.argv[1:])
    root.mainloop()


if __name__ == '__main__':
    main()
