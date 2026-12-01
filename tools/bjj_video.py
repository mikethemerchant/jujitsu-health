"""Turn an instructional YouTube video into material for a step-by-step page.

    python3 tools/bjj_video.py fetch <url-or-id> [...]      download + transcribe + contact sheets
    python3 tools/bjj_video.py frames <id> <dest-dir> MM:SS=name [...]   cut stills into the repo

fetch writes to ~/.cache/bjj-video/<id>/:
  video.mp4        720p max
  meta.txt         title | channel | duration
  transcript.txt   [MM:SS] lines (local Whisper, small.en — YouTube subs get rate-limited)
  sheet-N.jpg      contact sheets, one frame every 10s, timestamp burned in

Whisper lives in its own venv at ~/.cache/bjj-video/venv (created on first run).
Audio is decoded by ffmpeg and passed as raw samples (the venv's PyAV can't open files).
Needs: yt-dlp, ffmpeg, ImageMagick (magick), python3 -m venv.
"""
import os, re, subprocess, sys, time
from pathlib import Path

# Opt-in: BJJ_YT_COOKIES=<netscape cookie file> uses Michael's signed-in YouTube session
# (approved 2026-11-14) with the venv yt-dlp + its official JS challenge solver (deno).
COOKIES = os.environ.get("BJJ_YT_COOKIES")


def ytdlp():
    if COOKIES:
        return [str(Path.home() / ".cache/bjj-video/venv/bin/yt-dlp"),
                "--cookies", COOKIES, "--remote-components", "ejs:npm"]
    return ["yt-dlp"]

CACHE = Path.home() / ".cache" / "bjj-video"
VENV = CACHE / "venv"
FONT = "/usr/share/fonts/TTF/JetBrainsMonoNerdFont-Regular.ttf"

TRANSCRIBE = r'''
import sys, numpy as np
from faster_whisper import WhisperModel
m = WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=os.cpu_count())
audio = np.fromfile(sys.argv[1], dtype=np.float32)
segs, _ = m.transcribe(audio, vad_filter=True)
with open(sys.argv[2], "w") as f:
    for s in segs:
        f.write(f"[{int(s.start//60):02d}:{int(s.start%60):02d}] {s.text.strip()}\n")
'''


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def video_id(arg):
    m = re.search(r"(?:v=|youtu\.be/)([\w-]{11})", arg)
    return m.group(1) if m else arg


def ensure_venv():
    py = VENV / "bin" / "python"
    if not py.exists():
        run(sys.executable, "-m", "venv", str(VENV))
        run(str(VENV / "bin" / "pip"), "install", "-q", "faster-whisper")
    return py


def fetch(vid):
    d = CACHE / vid
    d.mkdir(parents=True, exist_ok=True)
    url = f"https://www.youtube.com/watch?v={vid}"
    if not (d / "video.mp4").exists():
        meta = subprocess.run([*ytdlp(), "--no-playlist", "--no-warnings", "--print",
                               "%(title)s | %(channel)s | %(duration_string)s", url],
                              capture_output=True, text=True, check=True).stdout.strip()
        (d / "meta.txt").write_text(meta + "\n")
        run(*ytdlp(), "--no-playlist", "-q", "--no-warnings",
            "-f", "bv*[height<=720]+ba/b[height<=720]", "--merge-output-format", "mp4",
            "-o", str(d / "video.mp4"), url)
    if not (d / "transcript.txt").exists():
        audio = d / "audio.f32"
        run("ffmpeg", "-loglevel", "error", "-y", "-i", str(d / "video.mp4"),
            "-ac", "1", "-ar", "16000", "-f", "f32le", str(audio))
        script = d / "transcribe.py"
        script.write_text("import os\n" + TRANSCRIBE)
        tmp = d / "transcript.txt.part"  # rename at the end so a killed run is redone
        run(str(ensure_venv()), "-I", str(script), str(audio), str(tmp))
        tmp.rename(d / "transcript.txt")
        audio.unlink()
        script.unlink()
    if not list(d.glob("sheet-*.jpg")):
        fr = d / "frames"
        fr.mkdir(exist_ok=True)
        run("ffmpeg", "-loglevel", "error", "-i", str(d / "video.mp4"), "-vf",
            f"fps=1/10,scale=400:-1,drawtext=fontfile={FONT}:text='%{{pts\\:hms}}'"
            ":x=6:y=6:fontsize=18:fontcolor=yellow:box=1:boxcolor=black@0.6",
            str(fr / "f%03d.jpg"))
        frames = sorted(fr.glob("*.jpg"))
        for i in range(0, len(frames), 40):  # 40 per sheet = 8 rows of 5
            run("magick", "montage", *map(str, frames[i:i + 40]), "-tile", "5x",
                "-geometry", "+2+2", str(d / f"sheet-{i // 40 + 1}.jpg"))
        for f in frames:
            f.unlink()
        fr.rmdir()
    print(f"{vid}: {(d / 'meta.txt').read_text().strip()}")


def frames(vid, dest, specs):
    src = CACHE / vid / "video.mp4"
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for spec in specs:
        ts, name = spec.split("=", 1)
        out = dest / f"{name}.jpg"
        run("ffmpeg", "-loglevel", "error", "-y", "-ss", f"00:{ts}" if ts.count(":") == 1 else ts,
            "-i", str(src), "-frames:v", "1", "-vf", "scale=960:-1", "-q:v", "4", str(out))
        print(out)


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in ("fetch", "frames"):
        sys.exit(__doc__)
    if sys.argv[1] == "fetch":
        for i, arg in enumerate(sys.argv[2:]):
            if i:
                time.sleep(30 if COOKIES else 20)  # be gentle with YouTube between downloads
            try:
                fetch(video_id(arg))
            except subprocess.CalledProcessError as e:
                print(f"{video_id(arg)}: FAILED ({e})", file=sys.stderr)
    else:
        frames(video_id(sys.argv[2]), sys.argv[3], sys.argv[4:])
