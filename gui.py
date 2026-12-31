"""jVideoMunch desktop app. A small window around shrink.py with an optional end card."""
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, font, ttk
import webbrowser

import credit

SHRINK = Path(__file__).with_name('shrink.py')
# pythonw has no console, so FFmpeg would open one. Use python.exe with a hidden console.
PYTHON = str(Path(sys.executable).with_name('python.exe')) if sys.executable.lower().endswith('pythonw.exe') \
    else sys.executable
VIDEO_TYPES = [('Videos', '*.mp4 *.mov *.mkv *.m4v *.webm *.avi'), ('All files', '*.*')]


class Cancelled(Exception):
    pass


class Encoder:
    """Runs one video at a time and can stop it."""

    def __init__(self):
        self.process = None
        self.cancelled = threading.Event()

    def shrink(self, source, *options):
        extra = dict(creationflags=credit.NO_WINDOW) if os.name == 'nt' else dict(start_new_session=True)
        self.process = subprocess.Popen([PYTHON, str(SHRINK), str(source), '--json', *options],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, **extra)
        if self.cancelled.is_set():
            self.stop()
        stdout, stderr = self.process.communicate()
        if self.cancelled.is_set():
            raise Cancelled
        try:
            result = json.loads(stdout)
        except ValueError:
            raise RuntimeError(stderr.decode(errors='replace').strip()[-600:] or 'shrink.py failed') from None
        if not result['ok']:
            raise RuntimeError(result['message'].strip().splitlines()[-1])
        return result

    def convert(self, source, with_credit):
        """Return (output path, original bytes, final bytes, warning)."""
        plan = self.shrink(source, '--dry-run')
        output = Path(plan['output'])
        if plan['output_exists']:
            raise RuntimeError(f'{output.name} already exists')
        try:
            result = self.shrink(source)
        except Cancelled:
            output.unlink(missing_ok=True)  # Partial file from this run. It did not exist before.
            raise
        size, warning = result['output_bytes'], None
        if with_credit:
            try:
                size = credit.add_end_card(output, result['input_bytes'])
            except Exception as exc:
                warning = f'Saved without the summary screen: {exc}'
        return output, result['input_bytes'], size, warning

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
        root.title('jVideoMunch')
        root.minsize(700, 520)
        root.protocol('WM_DELETE_WINDOW', self.close)
        page = ttk.Frame(root, padding=16)
        page.pack(fill='both', expand=True)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)

        ttk.Label(page, text='Make videos dramatically smaller', font=('Segoe UI', 16, 'bold')).grid(sticky='w')
        ttk.Label(page, text='Everything runs on this computer. Your originals are never changed.').grid(
            row=1, sticky='w', pady=(0, 10))

        ttk.Style(root).configure('Treeview', rowheight=font.nametofont('TkDefaultFont').metrics('linespace') + 8)
        columns = dict(before=('Original', 90), after=('New size', 90), saved=('Saved', 70), status=('Status', 210))
        self.table = ttk.Treeview(page, columns=list(columns), height=8)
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
        for button in (self.add_button, self.start_button, self.cancel_button, self.show_button):
            button.pack(side='left', padx=(0, 8))
        self.progress = ttk.Progressbar(bar, mode='indeterminate')
        self.message = tk.StringVar(value='Add one or more videos to begin.')
        ttk.Label(page, textvariable=self.message, wraplength=640).grid(row=4, sticky='w', pady=(0, 10))

        box = ttk.LabelFrame(page, text='Settings', padding=12)
        box.grid(row=5, sticky='ew')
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
        root.after(100, self.poll)
        if credit.needs_recheck(self.state):
            self.activate(quiet=True)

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
        return [i for i in self.table.get_children() if self.table.set(i, 'status') in ('Ready', 'Cancelled')]

    def refresh(self):
        busy = self.encoder is not None
        chosen = self.table.selection()
        self.start_button.state(['disabled' if busy or not self.waiting() else '!disabled'])
        self.cancel_button.state(['!disabled' if busy else 'disabled'])
        self.show_button.state(['!disabled' if chosen and chosen[0] in self.outputs else 'disabled'])
        if busy:
            self.progress.pack(side='right', fill='x', expand=True)
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.pack_forget()

    def start(self):
        self.encoder = Encoder()
        self.message.set('Compressing. Long videos can take a while.')
        threading.Thread(target=self.work, args=(self.encoder, self.waiting(), self.credit.get()),
                         daemon=True).start()
        self.refresh()

    def work(self, encoder, items, with_credit):
        for item in items:
            if encoder.cancelled.is_set():
                break
            self.events.put(('status', item, 'Compressing...'))
            try:
                self.events.put(('done', item, encoder.convert(item, with_credit)))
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
            elif kind == 'failed':
                self.table.set(item, 'status', value)
                self.message.set(f'{Path(item).name}: {value}')
            elif kind == 'done':
                output, before, after, warning = value
                self.outputs[item] = output
                self.table.item(item, values=(credit.megabytes(before), credit.megabytes(after),
                                              f'{100 * (1 - after / before):.1f}%', warning or 'Done'))
                self.table.selection_set(item)
            elif kind == 'license':
                self.finish_activation(*value)
            elif kind == 'finished':
                self.encoder = None
                failed = [i for i in self.table.get_children()
                          if i not in self.outputs and self.table.set(i, 'status') not in ('Ready', 'Cancelled')]
                if value:
                    self.message.set('Cancelled.')
                elif not failed:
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

    def close(self):
        if self.encoder:
            self.encoder.stop()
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

    def ask_to_support(self):
        """Return True to turn the credit off for this session."""
        answer = tk.BooleanVar(value=False)
        window = tk.Toplevel(self.root)
        window.title('Support jVideoMunch')
        window.transient(self.root)
        window.resizable(False, False)
        page = ttk.Frame(window, padding=20)
        page.pack()
        ttk.Label(page, text='Keep the credit off for good?', font=('Segoe UI', 13, 'bold')).pack(anchor='w')
        ttk.Label(page, wraplength=430, justify='left', text=(
            'The credit helps other people find jVideoMunch, which is free. A license keeps it off for good: '
            'one-time payment, you choose the amount.\n\n'
            'Or turn it off for now, and it comes back the next time you start the app.')).pack(anchor='w', pady=(8, 16))
        row = ttk.Frame(page)
        row.pack(anchor='e')

        def choose(value, buy=False):
            answer.set(value)
            window.destroy()
            if buy:
                self.get_license()

        if credit.SUPPORT_URL:
            ttk.Button(row, text='Support jVideoMunch', command=lambda: choose(True, True)).pack(side='left', padx=4)
        ttk.Button(row, text='Turn off for now', command=lambda: choose(True)).pack(side='left', padx=4)
        keep = ttk.Button(row, text='Keep it on', command=lambda: choose(False))
        keep.pack(side='left', padx=4)
        window.bind('<Escape>', lambda _: choose(False))
        window.update_idletasks()
        window.geometry(f'+{self.root.winfo_rootx() + 90}+{self.root.winfo_rooty() + 120}')
        keep.focus_set()
        window.grab_set()
        self.root.wait_window(window)
        return answer.get()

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
