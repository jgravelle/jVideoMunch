"""Save the moments of a video that matter as a few still images, for a person or an AI model to read.

The picture is sampled a few times a second and split into small cells. Cells that keep changing (video, spinners) are
ignored while looking for new things on screen, so a small dialog or one line of text still counts. One image is kept
per distinct state, taken just before the next change, when typing and drawing have finished.
"""
import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from shrink import Parser, emit

LONG_EDGE = 960   # Longest side of full images.
RATE = 5          # Samples per second.
MIN_CELLS = 5     # Changed cells that count as something new.
MAX_GAP = 5       # Seconds before moving video gets another image.
CELL = 8          # Source pixels per cell at 1080p. Larger videos use larger cells.
CELL_DELTA = 4    # Change in a cell's average brightness (0 to 255) that counts.
CURSOR = 6        # Changes smaller than this many cells each way are treated as the mouse.
BUSY_WINDOW, BUSY_CHANGES = 10, 4  # A cell that changed this often lately is busy.
RECENT = 3        # A message is new if it differs from this many of the latest kept images.
MESSAGE = 20      # Cells in the smallest message looked for while something else moves.
STILL_SHARE = .6  # Around a message that goes, most of what changes was still. Around a moving window, most was not.
ABRUPT = 10       # A message goes at once. Video drifts by less than this between samples.


def tokens(width, height, long_edge=2576, limit=4784):
    """Claude's published formula: one token per 28-pixel patch, after shrinking to the model's limits."""
    scale = min(1, long_edge / max(width, height))
    while True:
        cost = math.ceil(int(width * scale) / 28) * math.ceil(int(height * scale) / 28)
        if cost <= limit:
            return cost
        scale *= .995


def probe(path):
    """Return (width, height, seconds) as displayed, or None without a video stream."""
    data = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
        'stream=width,height:stream_side_data=rotation:format=duration', '-of', 'json', str(path)],
        stderr=subprocess.PIPE))
    if not data.get('streams'):
        return None
    stream = data['streams'][0]
    size = stream['width'], stream['height']
    if any(abs(int(s.get('rotation', 0))) % 180 == 90 for s in stream.get('side_data_list', [])):
        size = size[::-1]
    return (*size, float(data['format'].get('duration', 0)))


def samples(path, rate, columns, rows):
    command = ['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-map', '0:v:0', '-vf',
               f'fps={rate},scale={columns}:{rows}:flags=area,format=gray', '-f', 'rawvideo', '-']
    with tempfile.TemporaryFile() as problems:  # A pipe could fill up and stall FFmpeg.
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=problems)
        try:
            while True:
                data = process.stdout.read(columns * rows)
                if len(data) < columns * rows:
                    break
                yield data
            if process.wait():
                problems.seek(0)
                raise subprocess.CalledProcessError(process.returncode, command, stderr=problems.read())
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.kill()
                process.wait()


def changed(one, two, delta=CELL_DELTA):
    return {i for i, (a, b) in enumerate(zip(one, two)) if a - b > delta or b - a > delta}


def groups(cells, columns):
    """Separate changes larger than a mouse cursor. Gaps between words do not separate them."""
    left, result = set(cells), []
    while left:
        group, queue = set(), [left.pop()]
        while queue:
            cell = queue.pop()
            group.add(cell)
            x, y = cell % columns, cell // columns
            for near in [n for dy in (-1, 0, 1) for n in range(y * columns + dy * columns + max(0, x - 2),
                                                               y * columns + dy * columns + min(columns, x + 3))]:
                if near in left:
                    left.remove(near)
                    queue.append(near)
        xs, ys = [c % columns for c in group], [c // columns for c in group]
        if max(max(xs) - min(xs), max(ys) - min(ys)) >= CURSOR:
            result.append(group)
    return result


def notable(cells, columns):
    """Leave out changes the size of a mouse cursor or less."""
    return cells if len(cells) > 600 else set().union(*groups(cells, columns))


def message(group, going, picture, previous):
    return (len(going) >= max(MESSAGE, len(group) * STILL_SHARE)
            and sum(abs(picture[i] - previous[i]) for i in going) >= ABRUPT * len(going))


def pick(frames, rate, min_cells, max_gap, columns, total):
    """Return [(sample number, reason, cells that differ from the last kept image, earlier identical image)]."""
    kept, history, busy = [], [], [0] * total
    previous, start, shot = None, 0, 0
    everything = set(range(total))
    still = set()  # Cells that did not change between the last two samples.

    def keep(number, picture, reason, ignore=frozenset()):
        for order in range(len(kept) - 1, -1, -1):  # Seen before? Note it without spending another image.
            if kept[order][3] is None and len(notable(changed(picture, kept[order][4]) - ignore, columns)) < min_cells:
                if order != len(kept) - 1 and kept[-1][3] != order:
                    kept.append((number, reason, set(), order, picture))
                return
        last = kept[-1][4] if kept else None
        kept.append((number, reason, notable(changed(picture, last), columns) if last else None, None, picture))

    for number, picture in enumerate(frames):
        if previous is None:
            previous = picture
            before = picture
            continue
        now = changed(picture, previous)
        moving = {i for i in now if busy[i] >= BUSY_CHANGES}
        fresh = notable(now - moving, columns)
        cut = len(now) > total * .4 and (not history or len(history[-1]) < total * .25)
        if len(fresh) >= min_cells or cut:
            busy_now = frozenset(i for i in range(total) if busy[i] >= BUSY_CHANGES)
            steady = number - start >= 2
            flash = number - start == 1 and len(notable(changed(picture, before) - busy_now, columns)) < min_cells
            unseen = cut and number - shot >= rate and all(k[0] < shot for k in kept)  # Moving shot, nothing kept yet.
            if steady or flash or unseen:
                keep(number - 1, previous, 'cut' if cut else 'flash' if flash else 'change', busy_now)
            before, start = previous, number
            if cut:
                shot = number
        # Something else may be moving, so the whole picture never settles. Keep a message before it goes.
        going = {i for i in now & still if busy[i] < BUSY_CHANGES}
        if kept and kept[-1][0] != number - 1 and len(going) >= MESSAGE:
            for image in kept[-RECENT:]:
                going = {i for i in going if abs(previous[i] - image[4][i]) > CELL_DELTA}
            if len(going) >= MESSAGE and any(message(g, g & going, picture, previous) for g in groups(now, columns)):
                keep(number - 1, previous, 'settled area')
        still = everything - now
        latest = max((k[0] for k in kept), default=0)
        if number - max(latest, shot) >= max_gap * rate and (
                not kept or len(changed(picture, kept[-1][4])) > total * .05):
            keep(number, picture, 'long gap')
        history.append(now)
        for i in now:
            busy[i] += 1
        if len(history) > BUSY_WINDOW:
            for i in history.pop(0):
                busy[i] -= 1
        previous = picture
    if previous is not None:
        keep(number, previous, 'end')
    return kept


def region(cells, columns, rows, width, height):
    """Bounding box of the changed cells in source pixels, with room at the sides for the rest of a line of text."""
    xs, ys = [i % columns for i in cells], [i // columns for i in cells]
    x1, x2 = max(0, min(xs) - 12) * width / columns, min(columns, max(xs) + 13) * width / columns
    y1, y2 = max(0, min(ys) - 3) * height / rows, min(rows, max(ys) + 4) * height / rows
    return int(x1), int(y1), int(x2 - x1), int(y2 - y1)


def plan(kept, size, long_edge, crops, grid):
    """Return (image list for frames.json, [(sample number, FFmpeg filter, file name)])."""
    width, height = size
    scale = min(1, long_edge / max(size))
    full = tuple(max(2, round(side * scale / 2) * 2) for side in size)
    images, jobs, names = [], [], {}
    for order, (number, reason, cells, like, _) in enumerate(kept):
        entry = dict(time=round(number / RATE, 2), reason=reason)
        images.append(entry)
        if like is not None:
            entry.update(looks_like=names[like])
            continue
        shape, how = full, f'scale={full[0]}:{full[1]}:flags=lanczos'
        if crops and cells:
            x, y, w, h = region(cells, *grid, width, height)
            if tokens(w, h) < tokens(*full):
                shape, how = (w, h), f'crop={w}:{h}:{x}:{y}'
                entry.update(cutout=dict(x=x, y=y, width=w, height=h))
        names[order] = f'{len(names) + 1:03}-{entry["time"]:07.2f}s.jpg'
        entry.update(file=names[order], width=shape[0], height=shape[1], estimated_tokens=tokens(*shape))
        jobs.append((number, how, names[order]))
    return images, jobs


def write(source, folder, jobs):
    for i in range(0, len(jobs), 20):  # One pass over the video writes up to 20 images.
        group = jobs[i:i + 20]
        graph = f'[0:v:0]fps={RATE},split={len(group)}' + ''.join(f'[a{n}]' for n in range(len(group)))
        outputs = []
        for n, (number, how, name) in enumerate(group):
            graph += f";[a{n}]select='eq(n,{number})',{how}[b{n}]"
            outputs += ['-map', f'[b{n}]', '-frames:v', '1', '-q:v', '2', str(folder / name)]
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-i', str(source), '-filter_complex', graph,
                        *outputs], check=True, stderr=subprocess.PIPE)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path)
    parser.add_argument('--json', action='store_true', help='Write one JSON result to stdout')
    parser.add_argument('--dry-run', action='store_true', help='Probe input and report plan without saving images')
    parser.add_argument('--long-edge', type=int, default=LONG_EDGE, metavar='320..3840',
                        help=f'Longest side of full images in pixels, default {LONG_EDGE}. Raise it for small text')
    parser.add_argument('--full-frames', action='store_true',
                        help='Always save the whole picture, not cutouts of small changes')
    args = parser.parse_args()
    if not 320 <= args.long_edge <= 3840:
        parser.error('Long edge must be between 320 and 3840')

    def fail(code, kind, message):
        if args.json:
            emit(ok=False, error=kind, message=message)
        else:
            print(message, file=sys.stderr)
        return code

    try:
        src = args.source.absolute()
        if not src.is_file():
            return fail(2, 'input_missing', f'Input file not found: {src}')
        name = f'{src.stem}-keyframes' + (str(args.long_edge) if args.long_edge != LONG_EDGE else '')
        dest = src.with_name(name + ('-full' if args.full_frames else ''))
        partial = dest.with_name(dest.name + '.partial')  # Renamed when complete.
        if not args.dry_run:
            if dest.exists():
                return fail(2, 'output_exists', f'{dest} already exists')
            if partial.exists():
                return fail(2, 'output_exists', f'{partial} is from an unfinished run, or another run is using it')
        video = probe(src)
        if not video:
            return fail(2, 'no_video', 'Input contains no video stream')
        width, height, seconds = video
        result = dict(source=str(src), output=str(dest), duration_seconds=round(seconds, 2),
                      settings=dict(long_edge=args.long_edge, cutouts=not args.full_frames), dry_run=args.dry_run)
        if args.dry_run:
            result.update(output_exists=dest.exists())
        else:
            cell = CELL * max(1, min(width, height) / 1080)
            grid = max(1, round(width / cell)), max(1, round(height / cell))
            kept = pick(samples(src, RATE, *grid), RATE, MIN_CELLS, MAX_GAP, grid[0], grid[0] * grid[1])
            if not kept:
                return fail(1, 'processing_failed', 'No pictures could be read from this video')
            images, jobs = plan(kept, (width, height), args.long_edge, not args.full_frames, grid)
            partial.mkdir()
            try:
                write(src, partial, jobs)
                result.update(images=len(jobs), output_bytes=sum(f.stat().st_size for f in partial.iterdir()),
                              estimated_tokens=sum(e.get('estimated_tokens', 0) for e in images),
                              frames_file=str(dest / 'frames.json'))
                details = dict(schema_version=1, **result, frames=images)
                (partial / 'frames.json').write_text(json.dumps(details, indent=2), encoding='utf-8')
                partial.rename(dest)
            except BaseException:
                shutil.rmtree(partial, ignore_errors=True)  # Made by this run.
                raise
    except FileNotFoundError as exc:
        return fail(1, 'file_not_found', f'Check FFmpeg, ffprobe and file paths: {exc}')
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b'').decode(errors='replace').strip()[-1500:]
        return fail(1, exc.cmd[0] + '_failed', detail or str(exc))
    except (OSError, ValueError) as exc:
        return fail(1, 'processing_failed', str(exc))
    if args.json:
        emit(ok=True, **result)
    elif args.dry_run:
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['images']} images saved in {dest}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
