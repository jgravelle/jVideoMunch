# jVideoMunch

**Zero-token video preprocessing for AI agents, or as a standalone utility, or workflow add-on for your project.** Compress video locally with FFmpeg and get a smaller copy, plus machine-readable JSON for scripts, apps, and agents.

![Side-by-side comparison of the same video: the 288.63 MB original and the 6.42 MB compressed copy](assets/promo.avif)

**A 288.63 MB video became 17.32 MB: 94.0% smaller, with one local command.** (At maximum compression, shown above: 6.42 MB, 97.8% smaller.)

| Clip | Original | Compressed | Saved (at maximum compression) |
| --- | ---: | ---: | ---: |
| Test 02 | 218.05 MB | 11.15 MB | **94.9%** (98.0%) |
| Test 03 | 164.95 MB | 15.43 MB | **90.6%** (95.7%) |
| Test 04 | 288.63 MB | 17.32 MB | **94.0%** (97.8%) |
| **All three** | **671.63 MB** | **43.89 MB** | **93.5%** (97.4%) |

<sub>Three individual files, measured locally in decimal MB. Compression is lossy, and savings and quality vary by content. [How these were measured](#about-the-measurements).</sub>

## Quick start

```powershell
python shrink.py "input.mp4" --dry-run --json
python shrink.py "input.mp4" --json
```

The first command shows the plan. The second compresses the video and reports its exact new size.

## Where it fits

Large videos are slow to move and can exceed upload limits. jVideoMunch makes a smaller copy on your own machine.

- **Standalone utility:** use the [desktop app](#desktop-app) or shrink a video from the command line.
- **Workflow add-on:** call it from a script, app, or batch job and read the JSON result.
- **AI agents:** preprocess a video before sending it to a multimodal model, or [install it as a skill](#use-it-as-an-ai-skill).
- **Bug reports:** turn a screen recording into a few [key frames](#key-frames).

### The agent workflow

1. **Compress** the video on your own machine with one command.
2. **Check** the measured output size in the JSON result.
3. **Decide** whether to send the smaller copy for a first pass.
4. **Return to the original** for fine text, brief events, or hard-to-hear speech.

Your original stays intact, nothing is uploaded automatically, and no browser automation is needed.

### What "zero-token" means

The preprocessing program makes no AI calls, needs no API key, and runs offline once its dependencies are installed. It uses local compute, storage, and electricity.

Agent orchestration and downstream analysis may still consume tokens. Fewer bytes can reduce transfer time and bandwidth, but model billing may depend on duration, sampled frames, or resolution. The percentages above are file size savings, not token savings.

## Setup

jVideoMunch is a small Python wrapper around FFmpeg, with no Python packages to install. You need these on PATH:

- Python 3.9 or later
- `ffmpeg`, built with the `libsvtav1` and `libopus` encoders (and `libx264` for the H.264 option)
- `ffprobe`, normally included with FFmpeg

Check that both `libsvtav1` and `libopus` appear in the encoder list:

```powershell
python --version
ffprobe -version
ffmpeg -hide_banner -encoders
```

Then clone the repository and run the quick start commands from its folder. On Windows you can also drag an MP4 onto `run.cmd`.

## What the commands do

The dry run probes the file and reports the plan. It writes nothing and does not predict the output size.

The second command writes `input-crf47-opus48.mp4` beside the original and reports the measured size. The defaults are:

- **Video:** the first video stream, encoded as AV1 (SVT-AV1 preset 6) at CRF 47.
- **Audio:** the first audio track, encoded as 48 kHz stereo Opus targeting 48 kbps constrained VBR. Silent inputs remain silent.
- **Omitted:** subtitles and any additional video or audio tracks.
- **Overwrite protection:** the original is left intact, and an existing output is never overwritten.

Three options override the defaults. On their own, `--quality` and `--crf` copy the first audio track unchanged. Add `--audio-kbps` to re-encode it as well:

| Option | Video | Audio | Output name |
| --- | --- | --- | --- |
| (default) | CRF 47 | Opus, 48 kbps target | `input-crf47-opus48.mp4` |
| `--crf 62 --audio-kbps 48` (maximum compression) | CRF 62 | Opus, 48 kbps target | `input-crf62-opus48.mp4` |
| `--quality` | CRF 29 | Copied | `input-quality.mp4` |
| `--crf 48` | CRF 48 (accepts 0 to 63) | Copied | `input-crf48.mp4` |
| `--audio-kbps 96` | CRF 47 | Opus, 96 kbps target (accepts 6 to 510) | `input-crf47-opus96.mp4` |
| `--crf 48 --audio-kbps 96` | CRF 48 | Opus, 96 kbps target | `input-crf48-opus96.mp4` |

### When a site rejects the video

AV1 and Opus make the smallest files, but some sites, phones and older players do not accept them. Add `--h264` for H.264 video and AAC audio, which play almost anywhere:

```powershell
python shrink.py "input.mp4" --h264 --json
```

These files are larger. In our four test clips, they were about three to four times the size of the default AV1 copies, and still 68 to 79% smaller than the originals. The defaults are CRF 23 and 96 kbps, and the output is `input-h264-crf23-aac96.mp4`. With `--h264`, `--quality` means CRF 18, `--crf` accepts 1 to 51, `--audio-kbps` accepts 32 to 320, and the audio is always re-encoded. H.264 and AV1 use different CRF scales, so the same number does not mean the same quality.

Higher CRF values generally give smaller files and lower quality. Copied audio must be in a format that MP4 can hold.

Compression is lossy. Size and quality vary by content, and some inputs may shrink very little or even grow. The tool is intended for SDR MP4 input. Keep the original.

## Key frames

`keyframes.py` saves the moments that matter in a video as a few images. It is made for screen recordings, such as a bug report, and for AI tools that read images but not video.

```powershell
python keyframes.py "input.mp4" --json
```

It looks for changes on screen and saves one image of each new state, so an error that shows for about a second is usually kept and long quiet stretches add little. The images go in a new `input-keyframes` folder beside the video, with a `frames.json` that lists the time of each one. Small changes are saved as full-size cutouts of that part of the screen. Your video is not changed, and an existing folder is never overwritten.

| Option | What it does |
| --- | --- |
| `--long-edge 1600` | Makes full images larger, for small text. The default is 960 pixels, and it accepts 320 to 3840 |
| `--full-frames` | Always saves the whole picture instead of cutouts |
| `--dry-run` | Shows the plan and writes nothing |

Go back to the video when details matter. Key frames can:

- Miss messages shown for less than about half a second, or while much of the screen is moving.
- Skip the action that led to an error, or first show the error a few seconds late.
- Treat two pictures as alike when only a few characters differ, such as an error code.

Sound is ignored. Videos with constant motion produce many images. A long video can take several minutes.

## Desktop app

<img width="376" height="440" alt="image" src="https://github.com/user-attachments/assets/ae82485a-6092-4687-b255-c61abb30cb01" />

On Windows, double-click `gui.cmd` or drag videos onto it. On other systems, run `python gui.py`. The app needs the same setup as the command line, plus Tkinter, which most Python installers include. Add several videos and it compresses them one after another.

Two sliders trade file size for quality, one for video and one for audio. They start at the command line defaults. Slide video to **Smallest file** for maximum compression. Under **Format**, choose H.264 if a site or player rejects the AV1 file. **Try 10 seconds** compresses a short piece from the middle of a video, opens it in your usual player, and gives a rough size estimate for the whole video. One short piece may not represent the rest.

**Save key frames** saves the [key moments](#key-frames) of the selected video as images, in a folder next to it.

**Compare** shows the same frame from the original and the compressed copy, with a divider you drag across the picture. It works on a finished video or on your latest sample. Use the slider or the arrow keys to change frames, and turn on **Actual pixels** to look closely. Still frames cannot show flicker, motion or sound, so play the copy too.

By default, the app ends each video with a 2-second summary screen showing the space saved and a jVideoMunch credit. It joins the screen on without re-encoding your video. You can turn it off in Settings at any time, and it comes back on the next time you start the app. A jVideoMunch license remembers your choice. It is a one-time payment, and you choose the amount. Without a license, the app also shows a short message about [jCodeMunch](https://jcodemunch.com), our tool for AI coding agents, when you close it.

The app only goes online to check a license key, when you activate it and about once a week after that. It sends the key and nothing about your videos. The command line never adds the summary screen or contacts the license server.

## Use it as an AI skill

This repository is also a ready-made skill. [SKILL.md](SKILL.md) tells an AI agent when to use jVideoMunch and how to run it. Finish the [setup](#setup) first, then clone the repository into your agent's skills folder.

**Claude Code**

```powershell
git clone https://github.com/jgravelle/jVideoMunch "$HOME/.claude/skills/jvideomunch"
```

**Codex**

```powershell
git clone https://github.com/jgravelle/jVideoMunch "$HOME/.agents/skills/jvideomunch"
```

Keep the folder name `jvideomunch`, because it must match the name inside `SKILL.md`. To share the skill with one project only, clone it into that project's `.claude/skills` or `.agents/skills` folder instead.

Start a new session and ask for it by name:

> Use jVideoMunch to make demo.mp4 smaller, and tell me how much space it saved.

In Claude Code, you can also type `/jvideomunch demo.mp4`.

An agent may not pick the skill on its own, especially if you have many installed. To make it the usual choice, add this line to your `CLAUDE.md` or `AGENTS.md`:

```text
Use the jvideomunch skill whenever a video needs to be smaller.
```

To update the skill later, run `git pull` in its folder.

Other tools that support the [Agent Skills](https://agentskills.io) format can use the same folder. The agent must be able to run commands on a computer with Python and FFmpeg, so a chat app that cannot reach your files or FFmpeg will not work. To change when the skill is used or which settings it prefers, edit `SKILL.md`.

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

See [AGENTS.md](AGENTS.md) for JSON schema version 1, its fields, error codes, and recovery guidance.

## About the measurements

The main figures use the defaults, CRF 47 and 48 kbps audio. The figures in parentheses use maximum compression, `--crf 62 --audio-kbps 48`, which was tuned on Test 02. The combined figures compare the total bytes of all three files before and after. These runs measure file size only. They are not model accuracy tests, and your results will differ.

## Tests

```powershell
python -m unittest -v
```

The tests cover both commands and the desktop app, using short synthetic clips in a temporary folder. No sample media is needed.

## License

[MIT](LICENSE). Free to use, modify, and build into commercial products. FFmpeg is installed separately and has its own license.
