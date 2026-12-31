"""Compress an MP4 using AV1 CRF 47 and stereo Opus at 48 kbps by default, or H.264 and AAC with --h264."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def emit(**fields):
    print(json.dumps(dict(schema_version=1, **fields)))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        if '--json' in sys.argv[1:]:
            emit(ok=False, error='invalid_arguments', message=message)
            self.exit(2)
        super().error(message)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument('source', type=Path)
    parser.add_argument('--json', action='store_true', help='Write one JSON result to stdout')
    parser.add_argument('--dry-run', action='store_true', help='Probe input and report plan without encoding')
    parser.add_argument('--h264', action='store_true',
                        help='Use H.264 (CRF 23) and AAC (96 kbps), which play almost anywhere but make larger files')
    levels = parser.add_mutually_exclusive_group()
    levels.add_argument('--quality', action='store_true', help='Use CRF 29 and copy the audio. With --h264, use CRF 18')
    levels.add_argument('--crf', type=int, metavar='0..63',
                        help='Override AV1 CRF and copy the audio. With --h264, 1 to 51')
    parser.add_argument('--audio-kbps', type=int, metavar='6..510',
                        help='Encode the audio as stereo Opus at this target, also with --quality or --crf. '
                             'With --h264, the target for AAC, 32 to 320')
    args = parser.parse_args()
    low, high = (1, 51) if args.h264 else (0, 63)
    if args.crf is not None and not low <= args.crf <= high:
        parser.error(f'CRF must be between {low} and {high}')
    low, high = (32, 320) if args.h264 else (6, 510)
    if args.audio_kbps is not None and not low <= args.audio_kbps <= high:
        parser.error(f'Audio kbps must be between {low} and {high}')

    def fail(code, kind, message):
        if args.json:
            emit(ok=False, error=kind, message=message)
        else:
            print(message, file=sys.stderr)
        return code

    kbps = args.audio_kbps  # None copies the audio.
    if kbps is None and args.h264:
        kbps = 96  # Copied audio might not play everywhere.
    elif kbps is None and args.crf is None and not args.quality:
        kbps = 48
    codec = 'aac' if args.h264 else 'opus'
    crf = args.crf if args.crf is not None else ((18, 23) if args.h264 else (29, 47))[not args.quality]
    mode = ('h264-' if args.h264 else '') + ('quality' if args.quality else f'crf{crf}')
    if kbps:
        mode += f'-{codec}{kbps}'
    try:
        src = args.source.absolute()
        if not src.is_file():
            return fail(2, 'input_missing', f'Input file not found: {src}')
        dest = src.with_name(f'{src.stem}-{mode}.mp4')
        if dest.exists() and not args.dry_run:
            return fail(2, 'output_exists', f'{dest} already exists')
        streams = json.loads(subprocess.check_output([
            'ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,duration',
            '-of', 'json', str(src)
        ], stderr=subprocess.PIPE))['streams']
        if not any(s['codec_type'] == 'video' for s in streams):
            return fail(2, 'no_video', 'Input contains no video stream')
        track = next((s for s in streams if s['codec_type'] == 'audio'), None)
        audio = ['-c:a', 'copy']
        preset = dict(video='h264' if args.h264 else 'av1', crf=crf, audio='copy' if track else None)
        if track and kbps:
            preset.update(audio=codec, target_kbps=kbps, channels=2, sample_rate_hz=48000)
            audio = ['-c:a', 'aac' if args.h264 else 'libopus', '-b:a', f'{kbps}k', '-ac', '2', '-ar', '48000',
                     '-chunk_duration', '500000']
            if not args.h264:
                audio.extend(['-application', 'audio', '-compression_level', '10', '-vbr', 'constrained'])
            if track.get('duration'):
                audio.extend(['-af', 'atrim=duration=' + track['duration']])
        if args.h264:  # Settings that most players and sites accept. credit.py uses the same ones.
            video = ['-vf', 'crop=trunc(iw/2)*2:trunc(ih/2)*2', '-c:v', 'libx264', '-preset', 'slow',
                     '-profile:v', 'high', '-refs', '4', '-pix_fmt', 'yuv420p', '-crf', str(crf),
                     '-x264-params', 'stitchable=1']
        else:
            video = ['-c:v', 'libsvtav1', '-preset', '6', '-crf', str(crf), '-svtav1-params', 'lp=5']
        result = dict(source=str(src), output=str(dest), input_bytes=src.stat().st_size,
                      preset=preset, dry_run=args.dry_run)
        if args.dry_run:
            result.update(output_exists=dest.exists())
        else:
            subprocess.run([
                'ffmpeg', '-n', '-nostdin', *(['-v', 'error'] if args.json else []),
                '-i', str(src), '-map', '0:v:0', '-map', '0:a:0?',
                *video, *audio, '-movflags', '+faststart', str(dest)
            ], check=True, stderr=subprocess.PIPE if args.json else None)
            size = dest.stat().st_size
            result.update(output_bytes=size,
                          percent_of_original=round(100*size/result['input_bytes'], 4),
                          reduction_percent=round(100*(1-size/result['input_bytes']), 4))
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
        print(f"{dest} is {size/result['input_bytes']:.1%} of input bytes")
    return 0


if __name__ == '__main__':
    sys.exit(main())
