"""Compare window for the desktop app: the same still frame from two videos, with a draggable divider."""
import bisect
from pathlib import Path
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import ttk

from credit import NO_WINDOW

BACK = '#10141A'
# Seeking in these can land late, so start reading this many seconds early.
LOOSE = {'.ts', '.mts', '.m2ts', '.mpg', '.mpeg', '.vob'}
EARLY_SECONDS = 15


def difference(one, two):
    return sum(abs(a - b) for a, b in zip(one, two)) if len(one) == len(two) else float('inf')


class Frames:
    """Finds matching frames in a video and its compressed copy."""

    def __init__(self, before, after, count=None):
        """count leaves out frames that only the copy has, such as the summary screen."""
        self.before, self.after, self.count = before, after, count
        self.running = set()
        self.closed = False

    def run(self, *command):
        process = subprocess.Popen([str(part) for part in command], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self.running.add(process)
        if self.closed:
            process.kill()
        try:
            stdout, stderr = process.communicate()
        finally:
            self.running.discard(process)
        if process.returncode:
            raise RuntimeError(stderr.decode(errors='replace').strip()[-300:] or f'{command[0]} failed')
        return stdout

    def packets(self, path, *options):
        """Return the start time of a file and its sorted frame times, or no times if some are missing."""
        rows = self.run('ffprobe', '-v', 'error', '-select_streams', 'v:0', *options, '-show_entries',
                        'packet=pts_time:format=start_time', '-of', 'compact=p=1:nk=1', path).decode().split()
        start, times = 0.0, []
        for row in rows:
            kind, value = row.split('|')[:2]
            if kind == 'packet':
                times.append(None if value == 'N/A' else float(value))
            elif value != 'N/A' and kind == 'format':
                start = float(value)
        return start, [] if None in times else sorted(times)

    def load(self):
        """Read every frame time from the copy, which is small, but only the start time of the original."""
        self.start, times = self.packets(self.after)
        self.times = times[:self.count]
        if not self.times:
            raise RuntimeError('No frames found in the compressed copy')
        self.origin = self.packets(self.before, '-read_intervals', '%+#1')[0]
        self.found = {}

    def grab(self, path, spot, box, count=1):
        """Return PPM images, starting a number of frames after a timestamp, scaled down to fit box if given."""
        moment, skip = spot
        seek = moment - (self.origin if path == self.before else self.start)
        if Path(path).suffix.lower() in LOOSE:
            seek -= EARLY_SECONDS
        # Even timestamps stop FFmpeg from repeating or dropping frames on the way out.
        shape = f"select='gte(t,{moment:.6f})',select='gte(n,{skip})',setpts=N/30/TB,scale='max(1,trunc(iw*sar))':ih"
        if box:
            shape += f",scale='min(iw,{box[0]})':'min(ih,{box[1]})':force_original_aspect_ratio=decrease:flags=area"
        shape += ',format=rgb24'
        data = self.run('ffmpeg', '-nostdin', '-v', 'error', '-copyts', *(['-ss', f'{seek:.6f}'] if seek > .5 else []), '-i', path,
                        '-map', '0:v:0', '-vf', shape, '-r', '30', '-frames:v', count, '-f', 'image2pipe', '-c:v', 'ppm', '-')
        images = []
        while data:  # Each image is a three-line header with its size, then the pixels.
            _, size, _, _ = data.split(b'\n', 3)
            width, height = map(int, size.split())
            length = data.index(b'\n255\n') + 5 + width * height * 3
            images.append(data[:length])
            data = data[length:]
        if not images:
            raise RuntimeError('Could not read this frame')
        return images

    def spots(self, index):
        """Return where to find a frame in both videos.

        A spot is a timestamp and a number of frames to skip. Aiming between frames avoids rounding errors.
        The copy has an even frame rate. When the original does not, frames were repeated or moved slightly,
        so timestamps only narrow the original down to a few frames. The closest looking one is the match.
        """
        if index not in self.found:
            now = self.times[index]
            copy = (self.times[index - 1] + now) / 2 if index else now - .001, 0
            clock = now + self.origin
            early = EARLY_SECONDS if Path(self.before).suffix.lower() in LOOSE else .1
            times = self.packets(self.before, '-read_intervals', f'{max(0, clock - early):.6f}%{clock + 2:.6f}')[1]
            if times:
                expected = max(0, bisect.bisect_right(times, clock) - 1)
                first = max(0, expected - 2)
                moment = (times[first - 1] + times[first]) / 2 if first else times[0] - .001
                expected -= first
            else:  # Some old formats, such as AVI, do not store every frame time.
                moment, expected = clock - .1, 3
            small = 192, 192
            target = self.grab(self.after, copy, small)[0]
            options = self.grab(self.before, (moment, 0), small, 5 if times else 12)
            best = min(range(len(options)), key=lambda i: (difference(options[i], target), abs(i - expected)))
            self.found[index] = (moment, best), copy
        return self.found[index]

    def pair(self, index, box=None):
        """Return the same frame from both videos as PPM images."""
        original, copy = self.spots(index)
        results = [None, None]

        def work(slot, path, spot):
            try:
                results[slot] = self.grab(path, spot, box)[0]
            except Exception as exc:
                results[slot] = exc
        other = threading.Thread(target=work, args=(1, self.after, copy), daemon=True)
        other.start()
        work(0, self.before, original)
        other.join()
        for result in results:
            if isinstance(result, Exception):
                raise result
        return results

    def close(self):
        self.closed = True
        for process in list(self.running):
            process.kill()


class Window:
    def __init__(self, root, title, frames):
        self.frames = frames
        self.events = queue.Queue()
        self.wanted = threading.Event()
        self.request = None
        self.images = ()
        self.divider, self.pan, self.drag = .5, (0, 0), None
        self.closed = False

        self.top = tk.Toplevel(root)
        self.top.title(f'Compare: {title}')
        self.top.geometry(f'{root.winfo_screenwidth() * 6 // 10}x{root.winfo_screenheight() * 7 // 10}')
        self.top.minsize(560, 420)
        self.top.protocol('WM_DELETE_WINDOW', self.close)
        page = ttk.Frame(self.top, padding=12)
        page.pack(fill='both', expand=True)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(0, weight=1)

        # The right canvas sits on top of the left one, so moving its edge moves the divider.
        self.left = tk.Canvas(page, background=BACK, highlightthickness=0)
        self.left.grid(sticky='nsew')
        self.right = tk.Canvas(self.left, background=BACK, highlightthickness=0)
        self.line = tk.Frame(self.left, background='white', width=3, cursor='sb_h_double_arrow')
        self.labels = []
        for canvas, text, anchor in ((self.left, 'Original', 'nw'), (self.right, 'Compressed', 'ne')):
            canvas.create_image(0, 0, anchor='nw', tags='frame')
            label = canvas.create_text(12, 10, text=text, anchor=anchor, fill='white', font=('Segoe UI', 11, 'bold'))
            back = canvas.create_rectangle(0, 0, 0, 0, fill=BACK, outline='')
            canvas.tag_raise(label)
            self.labels.append((canvas, label, back))
        for part in (self.left, self.right, self.line):
            part.bind('<Button-1>', self.press)
            part.bind('<B1-Motion>', self.move)
        self.left.bind('<Configure>', self.resized)
        self.resize_timer = None

        row = ttk.Frame(page)
        row.grid(row=1, sticky='ew', pady=(10, 0))
        row.columnconfigure(1, weight=1)
        self.back = ttk.Button(row, text='<', width=3, command=lambda: self.step(-1))
        self.back.grid(row=0, column=0)
        self.slider = ttk.Scale(row, from_=0, to=1, command=self.slide)
        self.slider.grid(row=0, column=1, sticky='ew', padx=8)
        self.next = ttk.Button(row, text='>', width=3, command=lambda: self.step(1))
        self.next.grid(row=0, column=2)
        self.position = tk.StringVar()
        ttk.Label(row, textvariable=self.position, width=30, anchor='e').grid(row=0, column=3, padx=8)
        self.actual = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text='Actual pixels', variable=self.actual, command=self.ask).grid(row=0, column=4)
        self.message = tk.StringVar(value='Reading the video...')
        ttk.Label(page, textvariable=self.message).grid(row=2, sticky='w', pady=(8, 0))
        for key, amount in (('<Left>', -1), ('<Right>', 1)):
            self.top.bind(key, lambda _, amount=amount: self.step(amount))
        self.top.bind('<Escape>', lambda _: self.close())

        self.index = 0
        self.ready = False
        self.enable(False)
        threading.Thread(target=self.work, daemon=True).start()
        self.poll()

    # Loading. One thread always works on the latest request and skips any older ones.

    def work(self):
        try:
            self.frames.load()
            self.events.put(('ready', None))
        except Exception as exc:
            self.events.put(('failed', exc))
            return
        while not self.closed:
            self.wanted.wait()
            self.wanted.clear()
            request = self.request
            if self.closed or request is None:
                continue
            try:
                self.events.put(('frame', (request, self.frames.pair(*request))))
            except Exception as exc:
                self.events.put(('failed', exc))

    def poll(self):
        if self.closed:
            return
        while not self.events.empty():
            kind, value = self.events.get()
            if kind == 'ready':
                self.ready = True
                self.enable(True)
                self.slider.configure(to=max(1, len(self.frames.times) - 1))
                self.show(len(self.frames.times) // 2)
            elif kind == 'frame':
                request, pair = value
                self.images = [tk.PhotoImage(master=self.top, data=data, format='ppm') for data in pair]
                for canvas, image in zip((self.left, self.right), self.images):
                    canvas.itemconfigure('frame', image=image)
                self.place()
                if request == self.request:
                    self.message.set(('Drag the divider, or drag the picture to move around.' if self.actual.get()
                                      else 'Drag the divider to compare.')
                                     + ' Still frames cannot show flicker, motion or sound.')
            else:
                self.message.set(f'Could not compare: {value}')
        self.top.after(30, self.poll)

    def ask(self):
        if self.ready:
            box = None if self.actual.get() else (max(16, self.left.winfo_width()), max(16, self.left.winfo_height()))
            self.request = (self.index, box)
            self.message.set('Loading...')
            self.wanted.set()

    # Choosing a frame

    def enable(self, on):
        for control in (self.back, self.next, self.slider):
            control.state(['!disabled' if on else 'disabled'])

    def slide(self, value):
        index = round(float(value))
        if self.ready and index != self.index:
            self.show(index)

    def step(self, amount):
        if self.ready:
            self.show(self.index + amount)
        return 'break'

    def show(self, index):
        self.index = min(max(0, index), len(self.frames.times) - 1)
        self.slider.set(self.index)
        minutes, seconds = divmod(self.frames.times[self.index], 60)
        self.position.set(f'{minutes:.0f}:{int(seconds * 100) / 100:05.2f}, frame {self.index + 1} of {len(self.frames.times)}')
        self.ask()

    # Drawing

    def resized(self, _):
        self.place()
        if self.resize_timer:
            self.top.after_cancel(self.resize_timer)
        self.resize_timer = self.top.after(200, self.ask)

    def place(self):
        width, height = self.left.winfo_width(), self.left.winfo_height()
        edge = round(self.divider * width)
        self.right.place(x=edge, y=0, width=max(1, width - edge), height=height)
        self.line.place(x=edge - 1, y=0, height=height)
        self.line.lift()
        if self.images:
            corner = []
            for size, room, shift in zip((self.images[0].width(), self.images[0].height()), (width, height), self.pan):
                middle = (room - size) // 2
                corner.append(middle if size <= room else min(0, max(room - size, middle + shift)))
            self.pan = tuple(c - (room - size) // 2 for c, room, size in zip(
                corner, (width, height), (self.images[0].width(), self.images[0].height())))
            self.left.coords('frame', *corner)
            self.right.coords('frame', corner[0] - edge, corner[1])
        self.right.coords(self.labels[1][1], width - edge - 12, 10)
        for canvas, label, back in self.labels:
            x1, y1, x2, y2 = canvas.bbox(label)
            canvas.coords(back, x1 - 6, y1 - 3, x2 + 6, y2 + 3)

    def pointer(self, event):
        return event.x_root - self.left.winfo_rootx(), event.y_root - self.left.winfo_rooty()

    def press(self, event):
        x, y = self.pointer(event)
        near = abs(x - self.divider * self.left.winfo_width()) <= 14
        self.drag = None if near or not self.actual.get() else (x - self.pan[0], y - self.pan[1])
        self.move(event)

    def move(self, event):
        x, y = self.pointer(event)
        if self.drag:
            self.pan = (x - self.drag[0], y - self.drag[1])
        else:
            self.divider = min(1, max(0, x / max(1, self.left.winfo_width())))
        self.place()

    def close(self):
        if not self.closed:
            self.closed = True
            self.wanted.set()
            self.frames.close()
            self.top.destroy()
