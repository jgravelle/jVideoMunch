"""End card, settings and license for the desktop app. shrink.py does not use this."""
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

SUPPORT_URL = 'https://buy.stripe.com/cNieVd1BL7UA5Bse0U1gs0j'  # Empty hides the "Support jVideoMunch" button.
VALIDATE_URL = 'https://jcodemunch.com/validate.php'
PRODUCT = 'jvideomunch'
RECHECK_SECONDS = 7 * 24 * 60 * 60
CARD_SECONDS = 2
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

FONTS = [
    Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/segoeuib.ttf',
    Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/arialbd.ttf',
    Path('/System/Library/Fonts/Supplemental/Arial Bold.ttf'),
    Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
    Path('/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'),
]


# Settings and license

def home():
    return Path(os.environ.get('JVIDEOMUNCH_HOME') or Path.home() / '.jvideomunch')


def load():
    try:
        state = json.loads((home() / 'settings.json').read_text(encoding='utf-8'))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save(state):
    home().mkdir(parents=True, exist_ok=True)
    (home() / 'settings.json').write_text(json.dumps(state, indent=2), encoding='utf-8')


def licensed(state):
    return bool(state.get('license')) and state.get('valid') is True


def credit_at_startup(state):
    """The credit is on at every start unless a license lets the saved choice stick."""
    return state.get('credit', True) is not False if licensed(state) else True


def check_server(key):
    """Return (valid, error), or None when there is no definitive answer."""
    request = urllib.request.Request(
        VALIDATE_URL, headers={'User-Agent': 'jVideoMunch'},
        data=urllib.parse.urlencode({'product': PRODUCT, 'license': key}).encode())
    try:
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read()  # The JSON body is authoritative, even with status 400.
        answer = json.loads(body)
        if not isinstance(answer.get('valid'), bool) or answer.get('error') == 'Unknown product.':
            return None
        return answer['valid'], answer.get('error')
    except (OSError, ValueError, AttributeError):
        return None


def activate(state, key):
    """Check a key and return (new state, message). An outage never revokes a confirmed key."""
    key = key.strip()
    state = dict(state)
    if not key:
        for name in ('license', 'valid', 'checked_at'):
            state.pop(name, None)
        return state, 'License removed.'
    answer = check_server(key)
    if answer is None:
        if licensed(state) and state['license'] == key:
            return state, 'Licensed. Thank you!'
        return state, 'Could not reach the license server. Please try again later.'
    valid, error = answer
    if not valid and licensed(state) and state['license'] != key:
        return state, (error or 'License key not recognized.') + ' Your current license is unchanged.'
    state.update(license=key, valid=valid, checked_at=time.time())
    return state, 'Licensed. Thank you!' if valid else error or 'License key not recognized.'


def needs_recheck(state):
    return licensed(state) and time.time() - state.get('checked_at', 0) > RECHECK_SECONDS


# End card

def megabytes(size):
    return f'{size / 1e6:.1f} MB' if size >= 1e6 else f'{size / 1e3:.0f} KB'


def card_lines(before, after):
    """Savings are rounded down. Small savings get a plain credit."""
    saved = math.floor(1000 * (1 - after / before)) / 10
    if saved < 10:
        return ['Made with jVideoMunch']
    return [f'{saved:.1f}% smaller', f'{megabytes(before)} to {megabytes(after)}', 'Made with jVideoMunch']


def run(command, folder=None):
    result = subprocess.run(command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace').strip()[-600:] or f'{command[0]} failed')
    return result.stdout


def probe(path):
    streams = json.loads(run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)]))['streams']
    return (next(s for s in streams if s['codec_type'] == 'video'),
            next((s for s in streams if s['codec_type'] == 'audio'), None))


def render_card(folder, lines, video, audio):
    """Write card.mp4 with stream parameters that match the compressed video."""
    width, height = video['width'], video['height']
    rate = Fraction(video['avg_frame_rate']) if video['avg_frame_rate'] != '0/0' else Fraction(30)
    if not 1 <= rate <= 240:
        rate = Fraction(30)
    font = next((f for f in FONTS if f.is_file()), None)
    if font:  # A local copy avoids escaping drive letters inside the filter.
        shutil.copyfile(font, folder / 'font.ttf')
    unit = min(width / 10, height / 6)
    sizes = [unit, unit * .42, unit * .42] if len(lines) == 3 else [unit * .7]
    offsets = [-unit * .75, unit * .45, unit * 1.35] if len(lines) == 3 else [-unit * .35]
    colors = ['white', '0xB8C0CC', '0x5CC8FF'] if len(lines) == 3 else ['white']
    filters = []
    for text, size, offset, color in zip(lines, sizes, offsets, colors):
        filters.append(f"drawtext={'fontfile=font.ttf:' if font else ''}expansion=none:text='{text}':"
                       f'fontsize={max(8, round(size))}:fontcolor={color}:'
                       f'x=(w-text_w)/2:y=h/2+{round(offset)}')
    known = {k: video[k] for k in ('color_space', 'color_transfer', 'color_primaries')
             if video.get(k) not in (None, 'unknown')}
    names = dict(color_space='colorspace', color_transfer='color_trc', color_primaries='color_primaries')
    color = ''.join(f':{names[k]}={v}' for k, v in known.items())
    filters.append(f"setparams=range={video.get('color_range', 'tv')}{color}")
    aspect = video.get('sample_aspect_ratio')
    if aspect and aspect not in ('N/A', '0:1'):
        filters.append('setsar=' + aspect.replace(':', '/'))
    elif video['codec_name'] == 'h264':
        filters.append('setsar=0')  # Leave it unstated, as the video does.
    filters.append('format=' + video['pix_fmt'])
    if video['codec_name'] == 'h264':  # These must match shrink.py, or players may stumble at the join.
        encoder = ['-c:v', 'libx264', '-preset', 'slow', '-profile:v', 'high', '-refs', '4', '-crf', '23',
                   '-x264-params', 'stitchable=1']
    else:
        encoder = ['-c:v', 'libsvtav1', '-preset', '6', '-crf', '40', '-svtav1-params', 'lp=5']
    voice = ['-c:a', 'libopus', '-b:a', '48k']
    if audio and audio['codec_name'] == 'aac':
        voice = ['-c:a', 'aac', '-b:a', '96k']
    sound = ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo'] if audio else []
    run(['ffmpeg', '-y', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
         f'color=c=0x10141A:s={width}x{height}:r={rate}', *sound, '-t', str(CARD_SECONDS),
         '-vf', ','.join(filters), *encoder, *(voice if audio else []),
         '-video_track_timescale', video['time_base'].split('/')[1], 'card.mp4'], folder)


def add_end_card(output, input_bytes):
    """Append the summary card to a finished copy without re-encoding it. Return the new size."""
    output = Path(output)
    video, audio = probe(output)
    lines = card_lines(input_bytes, output.stat().st_size)
    with tempfile.TemporaryDirectory(prefix='.jvideomunch-', dir=output.parent) as temp:
        temp = Path(temp)
        quoted = output.as_posix().replace("'", "'\\''")
        (temp / 'list.txt').write_text(f"file '{quoted}'\nfile 'card.mp4'\n", encoding='utf-8')
        joined = temp / 'joined.mp4'
        for _ in range(4):  # The card changes the size it reports, so repeat until they agree.
            render_card(temp, lines, video, audio)
            run(['ffmpeg', '-y', '-nostdin', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', 'list.txt',
                 '-map', '0', '-c', 'copy', '-movflags', '+faststart', '-chunk_duration', '500000',
                 'joined.mp4'], temp)
            actual = card_lines(input_bytes, joined.stat().st_size)
            if actual == lines:
                break
            lines = actual
        expected = int(video['nb_frames']) + int(probe(temp / 'card.mp4')[0]['nb_frames'])
        if int(probe(joined)[0]['nb_frames']) != expected:
            raise RuntimeError('The joined video is missing frames')
        os.replace(joined, output)
    return output.stat().st_size
