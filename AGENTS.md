# Calling jVideoMunch

Use the Python CLI directly. Pass paths as separate arguments, not as a shell string. No UI, network, credentials, or cloud model is required.

```powershell
python shrink.py "input.mp4" --dry-run --json
python shrink.py "input.mp4" --json
```

Optional settings: `--crf N` (0 to 63, higher is smaller) or `--quality` (CRF 29) for video, and `--audio-kbps N` (6 to 510) for Opus audio. Without `--audio-kbps`, both video options copy the audio instead of re-encoding it. For the smallest practical file, use `--crf 62 --audio-kbps 48`. If the destination may not accept AV1, add `--h264` for H.264 (CRF 1 to 51, default 23) and AAC (32 to 320 kbps, default 96). Each combination has its own output name, so read `output` instead of building the path yourself.

The first command probes the source and reports the plan without writing. It does not estimate output size. The second waits for encoding to finish, which can take a while on long videos.

With `--json`, stdout holds one JSON object. Keep stderr separate. The exception is `--help`, which prints human-readable text.

## Result fields (schema version 1)

| Field | Present | Meaning |
| --- | --- | --- |
| `schema_version` | Always | `1` |
| `ok` | Always | `true` on success |
| `error`, `message` | Failure | Error code and human-readable detail |
| `source`, `output` | Success | Absolute paths. In a dry run, `output` is only the planned path |
| `input_bytes` | Success | Size of the source |
| `preset` | Success | Requested encoder settings |
| `dry_run` | Success | `true` if nothing was encoded |
| `output_exists` | Dry run | `true` if a real run would be refused |
| `output_bytes` | Encode | Measured size of the output |
| `percent_of_original`, `reduction_percent` | Encode | Rounded to four decimal places |

`preset` always contains `video`, `crf`, and `audio`. `video` is `"av1"`, or `"h264"` with `--h264`. `audio` is `"opus"`, `"aac"` with `--h264`, `"copy"`, or `null` for a silent input. With `"opus"` or `"aac"`, it also contains `target_kbps`, `channels`, and `sample_rate_hz`. These are requested settings, and the actual bitrate varies by content.

Real output from a synthetic 10-second clip, with paths shortened and line breaks added:

```json
{
  "schema_version": 1,
  "ok": true,
  "source": "C:\\videos\\input.mp4",
  "output": "C:\\videos\\input-crf47-opus48.mp4",
  "input_bytes": 6099199,
  "preset": {
    "video": "av1",
    "crf": 47,
    "audio": "opus",
    "target_kbps": 48,
    "channels": 2,
    "sample_rate_hz": 48000
  },
  "dry_run": false,
  "output_bytes": 922150,
  "percent_of_original": 15.1192,
  "reduction_percent": 84.8808
}
```

Repeating the same command:

```json
{
  "schema_version": 1,
  "ok": false,
  "error": "output_exists",
  "message": "C:\\videos\\input-crf47-opus48.mp4 already exists"
}
```

## Exit and error codes

Exit 0 means success, 2 means the request cannot be carried out as given, and 1 means processing failed.

| Exit | `error` | What to do |
| ---: | --- | --- |
| 2 | `invalid_arguments` | Fix the arguments described in `message` |
| 2 | `input_missing` | Check the path |
| 2 | `no_video` | The file has no video stream. Use the original |
| 2 | `output_exists` | See below |
| 1 | `file_not_found` | Usually `ffmpeg` or `ffprobe` is missing from PATH |
| 1 | `ffprobe_failed` | The source is unreadable or damaged. Use the original |
| 1 | `ffmpeg_failed` | Read `message`. Common causes are a missing encoder or, with `--quality` or `--crf` alone, audio that MP4 cannot hold. Adding `--audio-kbps 48` re-encodes it |
| 1 | `processing_failed` | Read `message`. Check permissions and disk space |

An existing output may be a finished copy from an earlier run or a partial file from a failed or interrupted one. The tool cannot tell which, so do not assume it is usable. Move it aside, then retry.

## Key frames

`keyframes.py` saves the key moments of a video as images. Use it when you can read images but not video, or to find an error in a screen recording.

```powershell
python keyframes.py "input.mp4" --dry-run --json
python keyframes.py "input.mp4" --json
```

Optional settings: `--long-edge N` (320 to 3840, default 960) for the size of full images, and `--full-frames` to save whole pictures instead of cutouts. It uses the same exit codes and error codes as above, and `processing_failed` can also mean that no pictures could be read.

`schema_version`, `ok`, `error`, `message`, `source`, `dry_run` and `output_exists` mean the same as above. The other fields are:

| Field | Present | Meaning |
| --- | --- | --- |
| `output` | Success | Absolute path of the image folder. In a dry run, only the planned path |
| `duration_seconds` | Success | Length of the video, or `0` if unknown |
| `settings` | Success | `long_edge` and `cutouts` |
| `images` | Real run | Number of image files |
| `output_bytes` | Real run | Total size of the images |
| `estimated_tokens` | Real run | Estimate for Claude only. Other models count images differently |
| `frames_file` | Real run | Path of `frames.json` |

`frames.json` repeats these fields and adds `frames`, in time order. Each entry has `time` in seconds and `reason`, plus one of these:

- `file`, `width`, `height` and `estimated_tokens` for a saved image. If it also has `cutout`, the image shows only that part of the screen: `x`, `y`, `width` and `height` in pixels of the video.
- `looks_like`, the name of an earlier image, if the picture returned to an earlier state. Nothing new was saved. A difference of a few characters, such as an error code, can go unnoticed.

How to read the result:

1. Check `images` and `estimated_tokens` first. Videos with constant motion can produce many images.
2. Read `frames.json`, then view the images in order. Cutouts only make sense next to the last full image.
3. Go back to the video if the answer depends on what led to an error, its exact start time, sound, or an exact code in a `looks_like` entry.

If `output_exists` names a folder that ends in `.partial`, an earlier run did not finish or another one is still running. Ask the user before deleting it.

## Choosing a file

1. Check the exit code, `ok`, and `dry_run` before using `output`.
2. Confirm that the receiving service accepts AV1 and Opus in MP4. If not, use `--h264`.
3. For a strict 5% size limit, require `output_bytes * 20 <= input_bytes`. If the default misses it, try maximum compression.
4. Use the smaller copy for first-pass analysis. Return to the original for fine text, brief events, hard-to-hear speech, exact transcription, or uncertain answers.

Do not infer quality or model billing from byte size. Do not delete or overwrite the original. The tool never uploads anything.
