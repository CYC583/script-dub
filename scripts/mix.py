"""將已挑選、修剪的台詞混成無配樂對白，依實際取樣數建立字幕。"""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfiltfilt

RATE = 48_000
MS = RATE // 1000
VOICE = butter(2, (87, 11_350), btype="bandpass", fs=RATE, output="sos")
PHONE = butter(2, (350, 5_200), btype="bandpass", fs=RATE, output="sos")
MASTER = "volume=3.5dB,alimiter=limit=0.665:level=0:latency=1"
# 以 100 ms 有聲區段第 75 百分位為準，保留句內強弱。
TARGET_RMS = 10 ** (-21 / 20)
# Bump when changing filters, gain, encoding or fade behavior.
CHAIN = "speech-48k-pcm24-v1"


def _ffmpeg(args, data=None, timeout=60):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", *args]
    result = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"FFmpeg 混音失敗：{result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def _filter(samples, rate, filters):
    raw = _ffmpeg(["-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0",
                   "-af", filters, "-ar", str(RATE), "-f", "f32le", "pipe:1"],
                  samples.astype("<f4", copy=False).tobytes())
    return np.frombuffer(raw, dtype="<f4")


def _process(row, source):
    data, rate = sf.read(source, dtype="float32")
    if data.ndim != 1 or not data.size or not np.isfinite(data).all():
        raise ValueError(f"{row['id']} 需要有效的單聲道音檔")
    speed = float(row["speed"])
    if not 0.8 <= speed <= 1.25:
        raise ValueError(f"{row['id']} 語速超出範圍")
    if rate != RATE or speed != 1:
        data = _filter(data, rate, f"atempo={speed}" if speed != 1 else "anull")
    if len(data) < 21 * MS:
        raise ValueError(f"{row['id']} 變速後不足 21 毫秒，請檢查錄音")
    data = sosfiltfilt(VOICE, data)
    if row["phone"]:
        data = 0.38 * data + 0.62 * sosfiltfilt(PHONE, data)
    data[:5 * MS] *= np.linspace(0, 1, 5 * MS)
    data[-16 * MS:] *= np.linspace(1, 0, 16 * MS)

    block = min(100 * MS, len(data))
    starts = np.arange(0, len(data), block)
    rms = np.sqrt(np.add.reduceat(data ** 2, starts) / np.minimum(block, len(data) - starts))
    if not np.isfinite(rms).all() or rms.max() < 1e-5:
        raise ValueError(f"{row['id']} 沒有可用的人聲訊號")
    active = rms[rms >= rms.max() * 0.1]
    data *= min(8.0, TARGET_RMS / np.percentile(active, 75))
    result = _filter(data, RATE, MASTER)
    if not len(result) or not np.isfinite(result).all() or np.max(np.abs(result)) > 1:
        raise RuntimeError(f"{row['id']} 混音取樣異常")
    return result


def _line(row, dest, cache):
    source = Path(row["audio"])
    if ".." in source.parts or source.is_symlink() or not source.is_file():
        raise ValueError(f"{row['id']} 的音檔路徑無效")
    if cache is not None:
        # Hash and process the same bytes even if the input path is later reused.
        raw = source.read_bytes()
        key = sha256(f"{CHAIN}:{float(row['speed'])}:{int(bool(row['phone']))}:".encode())
        key.update(raw)
        wav = cache / (key.hexdigest() + ".wav")
        checksum = wav.with_suffix(".sha256")
        for path in (wav, checksum):
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError("逐句混音快取必須為一般檔案")
        if wav.is_file() and checksum.is_file():
            audio = wav.read_bytes()
            if sha256(audio).hexdigest().encode() == checksum.read_bytes():
                info = sf.info(BytesIO(audio))
                if (info.samplerate, info.channels, info.subtype) == (RATE, 1, "PCM_24") and info.frames:
                    with dest.open("xb") as f:
                        f.write(audio)
                    return info.frames
        source = BytesIO(raw)
    samples = _process(row, source)
    with sf.SoundFile(dest, "x", RATE, 1, subtype="PCM_24") as clip:
        clip.write(samples)
    if cache is not None:
        # Each export owns its copy. Commit the checksum last for crash recovery.
        with TemporaryDirectory(dir=cache) as tmp:
            audio = dest.read_bytes()
            (Path(tmp) / wav.name).write_bytes(audio)
            (Path(tmp) / checksum.name).write_bytes(sha256(audio).hexdigest().encode())
            (Path(tmp) / wav.name).replace(wav)
            (Path(tmp) / checksum.name).replace(checksum)
    return len(samples)


def _stamp(ms):
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    seconds, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def render(rows, outdir, cache=None):
    """逐句處理，再按精確長度選用 WAV 或超過 4 GiB 所需的 RF64。"""
    if not rows or outdir.is_symlink() or any(outdir.iterdir()):
        raise ValueError("混音需要台詞和獨立的空白輸出資料夾")
    if cache is not None:
        cache = Path(cache)
        if cache.is_symlink() or cache.resolve().is_relative_to(outdir.resolve()):
            raise ValueError("請指定獨立的混音快取目錄，不可使用符號連結")
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    lines = outdir / "lines"
    lines.mkdir()
    timeline = []
    frames = 0
    with (outdir / "captions.srt").open("x", encoding="utf-8") as srt:
        for index, row in enumerate(rows, 1):
            key, gap = row["id"], row["gap_ms"]
            if not key or key in (".", "..") or any(ch in key for ch in ("/", "\\", "\0")):
                raise ValueError("台詞 ID 不可包含路徑")
            if type(gap) is not int or not 0 <= gap <= 60_000:
                raise ValueError(f"{key} 的停頓毫秒數無效")
            text = "\n".join(t for t in row["text"].replace("|", "\n").splitlines() if t.strip())
            if not text:
                raise ValueError(f"{key} 缺少字幕")
            length = _line(row, lines / f"{key}.wav", cache)
            frames += gap * MS
            start = (frames + MS // 2) // MS
            frames += length
            end = (frames + MS // 2) // MS
            timeline.append({"id": key, "start_ms": start, "end_ms": end})
            srt.write(f"{index}\n{_stamp(start)} --> {_stamp(end)}\n{text}\n\n")

    wav = outdir / "mix.wav"
    fmt = "RF64" if frames * 6 + 4096 >= 2**32 else "WAV"
    silence = np.zeros((RATE, 2), dtype="float32")
    with sf.SoundFile(wav, "x", RATE, 2, subtype="PCM_24", format=fmt) as mix:
        for row in rows:
            gap = row["gap_ms"] * MS
            while gap:
                n = min(gap, RATE)
                mix.write(silence[:n])
                gap -= n
            samples, _ = sf.read(lines / f"{row['id']}.wav", dtype="float32")
            mix.write(np.column_stack((samples, samples)))
    if sf.info(wav).frames != frames:
        raise RuntimeError("輸出長度與字幕時間軸不符")
    _ffmpeg(["-i", str(wav.resolve()), "-c:a", "aac", "-b:a", "192k",
             "-movflags", "+faststart", str((outdir / "preview.m4a").resolve())],
            timeout=max(60, frames // RATE))
    return timeline
