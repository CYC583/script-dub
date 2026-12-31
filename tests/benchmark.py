"""Reproduce the local editing benchmark without any external service."""
import argparse
import copy
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import dub
import guard


def mixing(root):
    import numpy as np
    import soundfile as sf
    import mix
    rows = []
    for n in range(16):
        src = root/f'fixture{n}.wav'
        samples = .25*np.sin(2*np.pi*(205+n*7)*np.arange(12000)/24000)
        sf.write(src,samples,24000)
        rows.append(dict(id=f'L{n}',audio=src,text=f'第 {n+1} 句',phone=n%3==0,gap_ms=100,speed=1))
    cold,warm = [],[]
    for i in range(3):
        cache = root/f'cache{i}'
        a,b = root/f'first{i}',root/f'second{i}'
        for out,measurements in ((a,cold),(b,warm)):
            out.mkdir()
            start = time.perf_counter()
            mix.render(rows,out,cache=cache)
            measurements.append(round(time.perf_counter()-start,4))
        if dub.compare(a,b)['unchanged']!=len(rows) or (a/'mix.wav').read_bytes()!=(b/'mix.wav').read_bytes():
            raise RuntimeError('快取前後產生不同音訊')
    return dict(mode='synthetic_mix',cold_s=cold,warm_s=warm,
                ratio=round(statistics.median(cold)/statistics.median(warm),2),wav_pairs_checked=51)


def speech(root,models):
    template = json.loads((ROOT/'references/demo.json').read_text(encoding='utf8'))
    results = {}
    def render(label,job,source=None):
        path = root/f'{label}.json'
        path.write_text(dub.encoded(job),encoding='utf8')
        mode = ['remix',str(path),'--from',str(source)] if source else [
            'run',str(path),'--models',str(models),'--work',str(root/'work')]
        start = time.perf_counter()
        cmd = [sys.executable,'-B',str(ROOT/'scripts/dub.py'),*mode]
        output = subprocess.check_output(cmd,text=True)
        elapsed = time.perf_counter()-start
        record = json.loads(output.splitlines()[-1])
        results[label] = dict(wall_s=round(elapsed,3),review=record['review'],review_voices=record['review_voices'])
        print(label,results[label],flush=True)
        return Path(record['output'])

    first = render('cold',template)
    def changed(**fields):
        job = copy.deepcopy(template)
        job['lines'][-1].update(fields)
        return job

    def expect_one(folder):
        checked = guard.guard(first,folder,['night_03'])
        if not checked['ok']:
            raise RuntimeError(checked)
        return checked
    row = json.loads((first/'report.json').read_text(encoding='utf8'))['lines'][-1]
    others = [v for v in row['alternatives'] if v['sha256']!=row['sha256']]
    if not others:
        raise RuntimeError('第三句沒有可比較的不同錄音')
    switch = render('pick',changed(pick=others[0]['number']),first)
    results['pick']['verification'] = expect_one(switch)
    gap = render('gap',changed(gap_ms=720),first)
    if dub.compare(first,gap)['unchanged']!=3:
        raise RuntimeError('改停頓時換掉了聲音')
    a,b = guard.timeline(first),guard.timeline(gap)
    if b['night_03']['start_ms']-a['night_03']['start_ms']!=340:
        raise RuntimeError('停頓調整未生效')
    retry = render('retake',changed(retake=1,temperature=.71),None)
    results['retake']['verification'] = expect_one(retry)
    return dict(mode='local_speech',results=results)


if __name__=='__main__':
    p = argparse.ArgumentParser(description='預設只測混音。指定本機模型及全新目錄才配音。')
    p.add_argument('--models',type=Path)
    p.add_argument('--out',type=Path)
    args = p.parse_args()
    if args.models and args.out:
        args.out.mkdir(mode=0o700)
        result = speech(args.out.resolve(),args.models.resolve())
    elif args.models or args.out:
        p.error('--models 和 --out 須同時提供')
    else:
        with tempfile.TemporaryDirectory() as tmp:
            result = mixing(Path(tmp).resolve())
    print(dub.encoded(result))
