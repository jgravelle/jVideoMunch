---
name: jvideomunch
description: Compress, shrink or reduce the file size of a video, or save its key moments as a few images that you can read. Use this instead of writing your own FFmpeg command whenever the user wants a smaller video, a video is over an upload limit, a large video is about to be sent to a model or service, or you need to see what happens in a video or screen recording, such as a bug report. Runs locally, keeps the original and never overwrites a file.
---

# jVideoMunch

The scripts, `shrink.py` and `keyframes.py`, are in the folder that holds this file. In Claude Code, that folder is `${CLAUDE_SKILL_DIR}`. In other tools, use the folder you loaded this file from.

It needs Python 3.9 or later, plus `ffmpeg` (with `libsvtav1` and `libopus`) and `ffprobe` on PATH. If one is missing, tell the user what to install and stop.

## Compress a video

1. Check the plan. This writes nothing:

   ```
   python "${CLAUDE_SKILL_DIR}/shrink.py" "input.mp4" --dry-run --json
   ```

   Use `python3` if `python` is not found. If `output_exists` is `true`, ask the user what to do with that file. Never delete or overwrite it yourself.

2. Compress with the same command, without `--dry-run`. Long videos can take many minutes, so run it in the background or allow a long timeout.

3. Read the JSON result. If `ok` is `true`, report `output`, `input_bytes`, `output_bytes` and `reduction_percent`. If not, use the error table in [AGENTS.md](AGENTS.md).

## See what happens in a video

To find an error or follow the steps in a screen recording, save its key moments as images:

```
python "${CLAUDE_SKILL_DIR}/keyframes.py" "input.mp4" --json
```

If `ok` is `true`, check `images`, read `frames_file`, then view the images in time order. Some are cutouts of the part of the screen that changed. If text is too small to read, run it again with `--long-edge 1600`. Say so if the images do not show something, because very brief messages and the action that led to an error can be missing. See [AGENTS.md](AGENTS.md#key-frames) for the fields.

## Settings

These are for `shrink.py`.

The defaults balance size and quality. Change them only if the user cares about one more than the other:

- `--crf N`: video, 0 to 63. Lower looks better and makes a bigger file. The default is 47.
- `--audio-kbps N`: audio, 6 to 510. The default is 48. Add it whenever you use `--crf`, which otherwise copies the original audio.

For the smallest practical file, use `--crf 62 --audio-kbps 48`. To favor quality, use `--crf 35 --audio-kbps 96`.

If the video will be posted online, or played somewhere that may not accept AV1, add `--h264`. It makes H.264 video and AAC audio, which play almost anywhere, but larger files. Its CRF scale is different: 1 to 51, with a default of 23.

## Rules

- Compression is lossy. Keep the original, and return to it for fine text, brief events, hard-to-hear speech or exact transcription.
- Before sending the copy, confirm that the receiving service accepts AV1 and Opus in MP4. If it does not, or you cannot tell, use `--h264`.
- Never upload or send the video unless the user asked for that.
- Report measured file sizes. Do not promise lower token use, because model billing may not depend on file size.
