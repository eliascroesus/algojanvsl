"""Assemble a clean cut from the best takes of a raw recording session (mic checks, retakes and notes to the editor
are left out), trimming dead air inside each take. Writes a clean 1080p30 base video + its audio, sound and picture
cut to the same frame.

    python tools/assemble_takes.py RAW OUTDIR TAKES.json
"""
import json
import subprocess
import sys

import numpy as np

RAW, OUT = sys.argv[1], sys.argv[2]
SR = 48000
# the chosen takes, in order: [[raw start, raw end, "what he says"], ...]
TAKES = json.load(open(sys.argv[3]))
PAD, MIN_SIL = 0.12, 0.32

# silences across the whole raw (voice-level threshold)
log = subprocess.run(["ffmpeg", "-hide_banner", "-i", RAW, "-vn", "-af", f"silencedetect=n=-38dB:d={MIN_SIL}",
                      "-f", "null", "-"], capture_output=True, text=True).stderr
sil, st = [], None
for ln in log.splitlines():
    if "silence_start:" in ln:
        st = float(ln.split("silence_start:")[1].split()[0])
    elif "silence_end:" in ln and st is not None:
        sil.append((st, float(ln.split("silence_end:")[1].split()[0])))
        st = None

pieces = []
for a, b, _ in TAKES:
    cur = a
    for s, e in sil:
        if e <= a or s >= b:
            continue
        s2, e2 = max(s, a) + PAD, min(e, b) - PAD
        if s2 > cur and e2 - s2 > 0.15 and s > a and e < b:
            pieces.append((cur, s2))
            cur = e2
    pieces.append((cur, b))
pieces = [(round(round(a * 30) / 30, 4), round(round(b * 30) / 30, 4)) for a, b in pieces if b - a > 0.08]
total = sum(b - a for a, b in pieces)
print(f"{len(TAKES)} takes, {len(pieces)} pieces, {total:.1f} s")
json.dump(dict(takes=TAKES, pieces=pieces), open(f"{OUT}/edl.json", "w"), indent=1)

# video: each piece cut frame-exact at 30 fps on its own (low memory), then joined
import os
os.makedirs(f"{OUT}/pieces", exist_ok=True)
with open(f"{OUT}/pieces/list.txt", "w") as lf:
    for i, (s_, e_) in enumerate(pieces):
        fn = f"{OUT}/pieces/p{i:03d}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0, s_ - 2):.3f}", "-i", RAW, "-ss",
                        f"{s_ - max(0, s_ - 2):.3f}", "-t", f"{e_ - s_:.3f}", "-an", "-vf", "fps=30", "-c:v",
                        "libx264", "-preset", "medium", "-crf", "12", "-pix_fmt", "yuv420p", fn], check=True)
        lf.write(f"file 'p{i:03d}.mp4'\n")
# exact length of every video piece (frames / 30), so sound and picture stay in sync across all cuts
vdur = []
for i in range(len(pieces)):
    n = int(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-count_packets", "-show_entries",
                            "stream=nb_read_packets", "-of", "csv=p=0", f"{OUT}/pieces/p{i:03d}.mp4"],
                           capture_output=True, text=True).stdout.strip())
    vdur.append(n / 30)
pieces = [(s_, s_ + d) for (s_, _), d in zip(pieces, vdur)]
json.dump(dict(takes=TAKES, pieces=pieces), open(f"{OUT}/edl.json", "w"), indent=1)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f"{OUT}/pieces/list.txt", "-c", "copy",
                f"{OUT}/base_video.mp4"], check=True)
# audio: cut with 6 ms crossfades
a = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", RAW, "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le",
                                  "-"], capture_output=True, check=True).stdout, np.float32).reshape(-1, 2)
fade = int(0.006 * SR)
out = np.zeros((0, 2), np.float32)
for s, e in pieces:
    seg = a[int(s * SR):int(e * SR)]
    seg = seg.copy()
    f4 = int(0.004 * SR)
    seg[:f4] *= np.linspace(0, 1, f4)[:, None]
    seg[-f4:] *= np.linspace(1, 0, f4)[:, None]
    n = int(round((e - s) * SR))
    seg = np.pad(seg, ((0, max(0, n - len(seg))), (0, 0)))[:n]
    out = np.concatenate([out, seg])
import wave
with wave.open(f"{OUT}/base_audio.wav", "wb") as wf:
    wf.setnchannels(2)
    wf.setsampwidth(2)
    wf.setframerate(SR)
    wf.writeframes((np.clip(out, -1, 1) * 32767).astype(np.int16).tobytes())

subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", f"{OUT}/base_video.mp4", "-i", f"{OUT}/base_audio.wav", "-c:v",
                "copy", "-c:a", "pcm_s16le", "-shortest", f"{OUT}/base.mov"], check=True)
print("done")
