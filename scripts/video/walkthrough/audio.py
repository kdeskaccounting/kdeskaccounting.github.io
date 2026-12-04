"""Walkthrough audio and subtitles.

mux(): narration WAVs concatenated and delayed by the title card. With a `bed:` in
marketing/video/walkthrough-audio.yaml the voice ducks the bed through
make_short.audio_steps; without one it is the plain master loudnorm (-16 LUFS, -1.5 dBTP).
With no narration at all (the proof) the track is silent AAC.
write_srt(): the whole narration from the scenes' words.json, offset by the title card.

Stdlib only at module top; yaml and make_short are imported inside functions.
"""
import json
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
AUDIO_YAML = ROOT / "marketing" / "video" / "walkthrough-audio.yaml"


class AudioError(RuntimeError):
    pass


# ---- audio ------------------------------------------------------------------------------------

def _make_short():
    here = str(pathlib.Path(__file__).resolve().parents[1])
    if here not in sys.path:
        sys.path.insert(0, here)
    import make_short
    return make_short


def load_bed(path=AUDIO_YAML):
    """make_short.Bed from walkthrough-audio.yaml's `bed:` ({src, lufs, target_lufs?,
    fade_in?, fade_out?}, src repo-relative), or None when there is no file or no bed. A
    configured bed whose file is missing refuses, by name."""
    path = pathlib.Path(path)
    if not path.exists():
        return None
    import yaml
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw = data.get("bed")
    if not raw:
        return None
    ms = _make_short()
    if raw.get("lufs") is None or float(raw["lufs"]) >= 0:
        raise AudioError(f"{path}: bed.lufs must be the measured (negative) LUFS")
    src = pathlib.Path(os.path.expanduser(str(raw["src"])))
    src = src if src.is_absolute() else ROOT / src
    if not src.exists():
        raise AudioError(f"{path}: bed.src {src} does not exist")
    return ms.Bed(src=str(src), lufs=float(raw["lufs"]),
                  target_lufs=float(raw.get("target_lufs", -22.0)),
                  fade_in=float(raw.get("fade_in", 0.6)),
                  fade_out=float(raw.get("fade_out", 1.2)))


def scene_wavs(audio_dir):
    from . import timeline
    n = len(timeline.beat_bounds(audio_dir))
    wavs = [os.path.join(audio_dir, f"scene_{i:02d}.wav") for i in range(n)]
    missing = [p for p in wavs if not os.path.exists(p)]
    if missing:
        raise AudioError(f"narration WAVs missing: {missing}")
    return wavs


def audio_graph(n_voice, total, delay_s, bed):
    """(filter_complex, bed_input_index) for n_voice WAV inputs at 1..n_voice."""
    ms = _make_short()
    ms_delay = int(round(delay_s * 1000))
    ins = "".join(f"[{i}:a]" for i in range(1, n_voice + 1))
    steps = [f"{ins}concat=n={n_voice}:v=0:a=1,aformat=sample_rates=48000:"
             f"channel_layouts=stereo,adelay={ms_delay}|{ms_delay},"
             f"apad=whole_dur={total:.3f},atrim=0:{total:.3f}[voice]"]
    master = ms.Master()
    if bed is None:
        steps.append(f"[voice]{ms.loudnorm_filter(master)}[aout]")
        return _true_peak_limit(";".join(steps)), None
    mix = ms.AudioMix(bed=bed, duck=ms.Duck(), sfx=None, master=master)
    bed_index = n_voice + 1
    steps += ms.audio_steps(mix, runtime=total, cuts=[], bed_index=bed_index, sfx_indexes=[],
                            voice="voice")
    return _true_peak_limit(";".join(steps)), bed_index


# Single-pass loudnorm overshoots its TP target and AAC adds a little more; verify wants
# <= -1.5 dBTP. A 4x-oversampled limiter at -2.5 dBFS approximates a true-peak ceiling.
TP_LIMIT_LINEAR = 0.75


def _true_peak_limit(graph):
    if not graph.endswith("[aout]"):
        raise AudioError("audio graph must end in [aout]")
    return (graph[: -len("[aout]")] + "[premaster];[premaster]aresample=192000,"
            f"alimiter=limit={TP_LIMIT_LINEAR}:attack=1:release=50:level=0,"
            "aresample=48000[aout]")


def mux(video, out_mp4, total, delay_s, audio_dir=None, bed=None):
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(video)]
    if audio_dir:
        wavs = scene_wavs(audio_dir)
        for p in wavs:
            cmd += ["-i", p]
        graph, bed_index = audio_graph(len(wavs), total, delay_s, bed)
        if bed_index is not None:
            cmd += ["-stream_loop", "-1", "-i", bed.src]
        cmd += ["-filter_complex", graph, "-map", "0:v", "-map", "[aout]"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{total:.3f}",
            "-movflags", "+faststart", str(out_mp4)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode:
        raise AudioError(f"audio mux failed: {res.stderr.strip()[-600:]}")


# ---- subtitles --------------------------------------------------------------------------------

SRT_MAX_WORDS = 9
SRT_MAX_S = 4.0


def _ts(t):
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt_cues(audio_dir, offset=0.0):
    """[(start, end, text)] for the whole narration: words.json grouped into short cues,
    broken at sentence ends, SRT_MAX_WORDS words or SRT_MAX_S seconds."""
    from . import timeline
    out = []

    def flush(cur, s0):
        if cur:
            out.append((s0 + float(cur[0]["start"]) + offset, s0 + float(cur[-1]["end"]) + offset,
                        " ".join(str(x["text"]).strip() for x in cur)))

    for i, (s0, _end) in enumerate(timeline.beat_bounds(audio_dir)):
        with open(os.path.join(audio_dir, f"scene_{i:02d}.words.json"), encoding="utf-8") as f:
            words = json.load(f) or []
        cur = []
        for w in words:
            cur.append(w)
            text = str(w["text"]).strip()
            if (text.endswith((".", "?", "!")) or len(cur) >= SRT_MAX_WORDS
                    or float(w["end"]) - float(cur[0]["start"]) >= SRT_MAX_S):
                flush(cur, s0)
                cur = []
        flush(cur, s0)
    return out


def write_srt(audio_dir, out, offset=0.0):
    lines = []
    for n, (s, e, text) in enumerate(srt_cues(audio_dir, offset), start=1):
        lines += [str(n), f"{_ts(s)} --> {_ts(e)}", text, ""]
    pathlib.Path(out).write_text("\n".join(lines), encoding="utf-8")
    return str(out)
