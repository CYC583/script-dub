"""以實際匯出檔驗收局部補錄。只需 Python 標準函式庫。"""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import re
import struct
import wave

import dub

FRAMES_MS = 48  # 48 kHz
BLOCK = 16384  # 每次讀取最多 96 KiB 雙聲道 PCM


@contextmanager
def pcm(path, channels):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'缺少音檔或不接受符號連結 {path.name}')
    try:
        with wave.open(str(path), 'rb') as audio:
            if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (48000, channels, 3):
                raise ValueError(f'{path.name} 應為 48 kHz、24 位元、{channels} 聲道')
            if not audio.getnframes():
                raise ValueError(f'{path.name} 空白或遭截斷')
            yield audio
    except (wave.Error, EOFError, struct.error) as exc:
        raise ValueError(f'{path.name} 無法解析為 PCM WAV，請檢查檔案或 RF64 格式') from exc


def check_audio(mix, path, gap):
    for start in range(0, gap, BLOCK):
        n = min(BLOCK, gap - start)
        if mix.readframes(n) != bytes(6 * n):
            raise ValueError(f'mix.wav 在 {path.stem} 前的停頓非靜音或遭截斷')
    with pcm(path, 1) as clip:
        count = clip.getnframes()
        for start in range(0, count, BLOCK):
            n = min(BLOCK, count - start)
            mono, stereo = clip.readframes(n), mix.readframes(n)
            if len(mono) != 3 * n or len(stereo) != 6 * n:
                raise ValueError(f'mix.wav 或 {path.name} 遭截斷')
            # 24 位元 PCM 每個樣本有三個位元組，逐一比對左右聲道。
            for i in range(3):
                if not stereo[i::6] == mono[i::3] == stereo[i+3::6]:
                    raise ValueError(f'mix.wav 與 {path.name} 的音訊不符')
        return count


def stamp(s):
    m = re.fullmatch(r'([0-9]{2,}):([0-5][0-9]):([0-5][0-9]),([0-9]{3})', s)
    if not m:
        raise ValueError('SRT 時間格式錯誤')
    h, m, sec, ms = map(int, m.groups())
    return ((h * 60 + m) * 60 + sec) * 1000 + ms


def timeline(folder):
    with pcm(folder/'mix.wav', 2) as mix:
        return check_lines(folder, mix)


def check_lines(folder, mix):
    report, srt, clips = folder/'report.json', folder/'captions.srt', folder/'lines'
    if any(p.is_symlink() for p in (report, srt, clips)) or not clips.is_dir():
        raise ValueError('請檢查匯出目錄，檔案與逐句目錄不可為符號連結')
    data = json.loads(report.read_text(encoding='utf-8-sig'), object_pairs_hook=dub.unique)
    rows = data.get('lines') if isinstance(data, dict) else None
    cues = srt.read_text(encoding='utf-8-sig').rstrip('\n').split('\n\n')
    if not isinstance(rows, list) or not rows or len(rows) != len(cues):
        raise ValueError('報表缺少台詞或與字幕筆數不符')
    by_id, seen = {}, set()
    position = 0
    for i, (row, cue) in enumerate(zip(rows, cues, strict=True), 1):
        uid = row.get('id') if isinstance(row, dict) else None
        if not isinstance(uid, str) or not dub.ID.fullmatch(uid) or uid.lower() in seen:
            raise ValueError(f'第 {i} 句 ID 無效或重複')
        seen.add(uid.lower())
        for k in ('speaker', 'text', 'reading'):
            dub.string(row.get(k), f'{uid} {k}', 96)
        gap = dub.number(row.get('gap_ms'), f'{uid} gap_ms', 0, 60000)
        start, end = row.get('start_ms'), row.get('end_ms')
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise ValueError(f'{uid} 報表時間無效')
        parts = cue.split('\n')
        if len(parts) < 3 or parts[0] != str(i) or parts[2:] != row['text'].split('|'):
            raise ValueError(f'{uid} SRT 序號或台詞有誤')
        times = list(map(stamp, parts[1].split(' --> ')))
        if len(times) != 2 or times[0] >= times[1]:
            raise ValueError(f'{uid} SRT 時間無效')

        # 從第一個取樣開始累加，避免每句各自四捨五入造成長片漂移。
        length = check_audio(mix, clips/f'{uid}.wav', gap * FRAMES_MS)
        position += gap * FRAMES_MS
        stop = position + length
        for actual, reported, caption in zip((position, stop), (start, end), times, strict=True):
            expected = (actual + FRAMES_MS // 2) // FRAMES_MS
            if max(expected, reported, caption) - min(expected, reported, caption) > 1:
                raise ValueError(f'{uid} 的 WAV、停頓、報表與字幕時間不符')
        position = stop
        by_id[uid] = row

    if set(by_id) != {path.stem for path in clips.glob('*.wav')}:
        raise ValueError('逐句 WAV 和報表 ID 不一致')
    if mix.getnframes() != position:
        raise ValueError('mix.wav 長度與逐句音訊加停頓的總和不符')
    return by_id


def guard(before, after, only):
    result = dict(ok=False, only=sorted(only), errors=[])
    errors = result['errors']
    try:
        if not only or len(set(only)) != len(only) or any(not dub.ID.fullmatch(x) for x in only):
            raise ValueError('--only 請指定有效且不重複的句子 ID')
        result.update(dub.compare(before, after))
        if result['added'] or result['removed'] or result['changed'] != result['only']:
            errors.append('實際變動的逐句 WAV 與指定範圍不符')
        old, new = timeline(before), timeline(after)
        if list(old) != list(new):
            errors.append('台詞 ID 或順序改變')
        for uid in sorted((old.keys() & new.keys()) - set(only)):
            for k in ('speaker', 'text', 'reading', 'gap_ms'):
                if old[uid][k] != new[uid][k]:
                    errors.append(f'{uid} 未指定補錄，{k} 卻已改變')
    except (ValueError, OSError) as exc:
        errors.append(str(exc))
    result['ok'] = not errors
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description='驗收補錄範圍與兩版音訊、字幕時間')
    p.add_argument('before', type=Path)
    p.add_argument('after', type=Path)
    p.add_argument('--only', nargs='+', required=True, metavar='ID')
    args = p.parse_args()
    report = guard(args.before, args.after, args.only)
    print(dub.encoded(report))
    raise SystemExit(0 if report['ok'] else 1)
