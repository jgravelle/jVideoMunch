"""Compress an MP4 using AV1 CRF 47 and stereo Opus at 48 kbps by default."""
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
    levels = parser.add_mutually_exclusive_group()
    levels.add_argument('--quality', action='store_true', help='Use CRF 29 and copy the audio')
    levels.add_argument('--crf', type=int, metavar='0..63', help='Override AV1 CRF and copy the audio')
    parser.add_argument('--audio-kbps', type=int, metavar='6..510',
                        help='Encode the audio as stereo Opus at this target, also with --quality or --crf')
    args = parser.parse_args()
    if args.crf is not None and not 0 <= args.crf <= 63:
        parser.error('CRF must be between 0 and 63')
    if args.audio_kbps is not None and not 6 <= args.audio_kbps <= 510:
        parser.error('Audio kbps must be between 6 and 510')

    def fail(code, kind, message):
        if args.json:
            emit(ok=False, error=kind, message=message)
        else:
            print(message, file=sys.stderr)
        return code

    kbps = args.audio_kbps  # None copies the audio.
    if kbps is None and args.crf is None and not args.quality:
        kbps = 48
    crf = args.crf if args.crf is not None else (29 if args.quality else 47)
    mode = ('quality' if args.quality else f'crf{crf}') + (f'-opus{kbps}' if kbps else '')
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
        preset = dict(video='av1', crf=crf, audio='copy' if track else None)
        if track and kbps:
            preset.update(audio='opus', target_kbps=kbps, channels=2, sample_rate_hz=48000)
            audio = ['-c:a', 'libopus', '-b:a', f'{kbps}k', '-ac', '2', '-ar', '48000',
                     '-application', 'audio', '-compression_level', '10', '-vbr', 'constrained',
                     '-chunk_duration', '500000']
            if track.get('duration'):
                audio.extend(['-af', 'atrim=duration=' + track['duration']])
        result = dict(source=str(src), output=str(dest), input_bytes=src.stat().st_size,
                      preset=preset, dry_run=args.dry_run)
        if args.dry_run:
            result.update(output_exists=dest.exists())
        else:
            subprocess.run([
                'ffmpeg', '-n', '-nostdin', *(['-v', 'error'] if args.json else []),
                '-i', str(src), '-map', '0:v:0', '-map', '0:a:0?',
                '-c:v', 'libsvtav1', '-preset', '6', '-crf', str(crf),
                '-svtav1-params', 'lp=5', *audio, '-movflags', '+faststart', str(dest)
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
