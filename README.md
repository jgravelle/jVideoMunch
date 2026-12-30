# jVideoMunch

**Zero-token video preprocessing for AI agents.** Compress video locally with FFmpeg and get machine-readable JSON before sending a smaller copy to a multimodal model.

```powershell
python shrink.py "input.mp4" --dry-run --json
python shrink.py "input.mp4" --json
```

An agent receives a large video, runs a local command, checks the actual output size, and decides whether to send the smaller copy for a first pass. It can return to the original for fine text, brief events, or hard-to-hear speech. No browser automation is needed.

**What "zero-token" means:** the preprocessing program makes no AI calls, needs no API key, and runs offline once its dependencies are installed. It does use local compute, storage, and electricity, and the agent orchestration and downstream analysis around it may consume tokens. Fewer bytes can reduce transfer time and bandwidth. Model billing may depend on duration, sampled frames, or resolution, so a smaller file does not imply a proportionally smaller bill.

## Setup

jVideoMunch is a small Python wrapper around FFmpeg, with no Python packages to install. You need these on PATH:

- Python 3.9 or later
- `ffmpeg`, built with the `libsvtav1` and `libopus` encoders
- `ffprobe`, normally included with FFmpeg

Check that both `libsvtav1` and `libopus` appear in the encoder list:

```powershell
python --version
ffprobe -version
ffmpeg -hide_banner -encoders
```

Then clone the repository and run the commands above from its folder. On Windows you can also drag an MP4 onto `run.cmd`.

## What the commands do

The dry run probes the file and reports the plan. It writes nothing and does not predict the output size.

The second command writes `input-crf62-opus48.mp4` beside the original and reports the measured size. The defaults are:

- **Video:** the first video stream, encoded as AV1 (SVT-AV1 preset 6) at CRF 62.
- **Audio:** the first audio track, encoded as 48 kHz stereo Opus targeting 48 kbps constrained VBR. Silent inputs remain silent.
- **Omitted:** subtitles and any additional video or audio tracks.
- **Overwrite protection:** the original is left intact, and an existing output is never overwritten.

Two explicit overrides change the video quality and copy the first audio track unchanged instead of re-encoding it:

| Option | Video | Audio | Output name |
| --- | --- | --- | --- |
| (default) | CRF 62 | Opus, 48 kbps target | `input-crf62-opus48.mp4` |
| `--quality` | CRF 29 | Copied | `input-quality.mp4` |
| `--crf 48` | CRF 48 (accepts 0 to 63) | Copied | `input-crf48.mp4` |

Higher CRF values generally give smaller files and lower quality. Copied audio must be in a format that MP4 can hold.

Compression is lossy. Size and quality vary by content, and some inputs may shrink very little or even grow. The tool is intended for SDR MP4 input. Keep the original.

## Use it from Python

```python
import json
import subprocess
import sys

MAX_FIVE_PERCENT = True  # Optional size gate
RECEIVER_ACCEPTS_AV1_OPUS = False  # Set True after checking your service accepts AV1 and Opus in MP4

original = "input.mp4"
proc = subprocess.run(
    [sys.executable, "shrink.py", original, "--json"],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    encoding="utf-8",
    errors="replace",
)
try:
    result = json.loads(proc.stdout)
except json.JSONDecodeError:
    sys.exit(f"No JSON result (exit {proc.returncode}): {proc.stderr}")

if proc.returncode != 0 or not result["ok"]:
    sys.exit(f"{result.get('error')}: {result.get('message')}")
if result["dry_run"]:
    sys.exit("Dry run only, no output was written")

small_enough = result["output_bytes"] * 20 <= result["input_bytes"]
use_copy = RECEIVER_ACCEPTS_AV1_OPUS and (small_enough or not MAX_FIVE_PERCENT)
print("First-pass file:", result["output"] if use_copy else original)
```

Nothing is uploaded automatically. See [AGENTS.md](AGENTS.md) for JSON schema version 1, its fields, error codes, and recovery guidance.

## Measured examples

Three individual files, measured locally. Sizes are in decimal MB.

| Clip | Original | Output | Original size retained |
| --- | ---: | ---: | ---: |
| Test 02 | 218.05 MB | 4.30 MB | 1.97% |
| Test 03 | 164.95 MB | 7.04 MB | 4.27% |
| Test 04 | 288.63 MB | 6.42 MB | 2.23% |

Test 02 was the clip used to tune the default. Tests 03 and 04 used the saved default. These runs illustrate file size only. They are not model accuracy tests, and your results will differ.

## Tests

```powershell
python -m unittest -v
```

The tests generate short synthetic clips in a temporary folder. No sample media is needed.

## License

[MIT](LICENSE). Commercial use is welcome. FFmpeg is installed separately and has its own license.
