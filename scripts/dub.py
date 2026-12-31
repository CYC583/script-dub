"""Validate a sheet before loading models. Reuse verified takes for local edits."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import file_digest,sha256
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
PRESETS = json.loads((HERE.parent/'references/voices.json').read_text(encoding='utf8'))
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')


def encoded(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)


def key(obj):
    return sha256(encoded(obj).encode()).hexdigest()[:24]


def unique(pairs):
    record = {}
    for k, v in pairs:
        if k in record:
            raise ValueError(f'重複的 JSON 欄位或角色 {k}')
        record[k] = v
    return record


def check_fields(data, fields, name):
    if not isinstance(data, dict):
        raise ValueError(f'{name} 應為物件')
    other = set(data) - set(fields.split())
    if other:
        raise ValueError(f'{name} 未支援欄位 {sorted(other)}')


def string(s, field, limit):
    if not isinstance(s, str) or not s.strip() or len(s) > limit or any(ord(x)<32 for x in s):
        raise ValueError(f'{field} 需為 1 至 {limit} 字的單行文字')
    return s.strip()


def number(n, field, lo, hi, integer=True):
    if type(n) not in ((int,) if integer else (float, int)) or not lo <= n <= hi:
        raise ValueError(f'{field} 範圍 {lo} 到 {hi}')
    return n


def validate(job):
    check_fields(job, 'title episode cast lines variants glossary', '錄音單')
    glossary = job.get('glossary', {})
    if not isinstance(glossary,dict) or len(glossary)>500:
        raise ValueError('glossary 需為至多 500 組的讀音表')
    for term,spoken in glossary.items():
        if string(term,'原詞',64)!=term or string(spoken,'讀音',64)!=spoken:
            raise ValueError('讀音表首尾不可有空格')
        if '|' in term+spoken or not any(c.isalnum() for c in term):
            raise ValueError('原詞須包含文字或數字，不能跨字幕換行')
    matcher = re.compile('|'.join(map(re.escape,sorted(glossary,key=len,reverse=True)))) if glossary else None
    ep = number(job.get('episode', 1),'episode',1,9999)
    variants = number(job.get('variants', 3 if ep == 1 else 2), 'variants', 2, 5)
    title = string(job.get('title', f'第 {ep} 集'), 'title', 150)
    cast, lines = job.get('cast'), job.get('lines')
    if not isinstance(cast, dict) or not cast or not isinstance(lines, list) or not lines:
        raise ValueError('錄音單需要 cast 與非空的 lines')
    voices, result, seen = {}, [], set()
    for name, d in cast.items():
        if string(name,'角色名',64) != name:
            raise ValueError('角色名首尾有空格')
        check_fields(d,'preset sample direction seed ref_text',name)
        preset = d.get('preset','')
        if 'preset' in d and (not isinstance(preset,str) or preset not in PRESETS):
            raise ValueError(f'{name} 查無此 preset')
        p = {**PRESETS.get(preset,{}), **d}
        sample = string(p.get('sample'),name+' sample',65)
        if not any(c.isalnum() for c in sample) or '|' in sample:
            raise ValueError(f'{name} 的試音需為實際朗讀的文字')
        direction = string(p.get('direction'),name+' direction',600)
        seed = number(p.get('seed', int(key([name,direction,sample])[:7],16)),name+' seed',0,2**32-1)
        voices[name] = {'sample':sample, 'direction':direction, 'seed':seed, 'preset':preset}
        if 'ref_text' in d:
            voices[name]['ref_text'] = string(d['ref_text'],name+' ref_text',80)
    for i, item in enumerate(lines,1):
        check_fields(item,'id speaker text reading gap_ms phone speed temperature retake pick pick_sha256',f'第 {i} 句')
        uid = item.get('id',f'e{ep:02}_{i:05}')
        if not isinstance(uid,str) or not ID.fullmatch(uid) or uid.lower() in seen:
            raise ValueError(f'第 {i} 句 ID 重複或不安全')
        seen.add(uid.lower())
        speaker = string(item.get('speaker'),uid+' speaker',64)
        if speaker not in voices:
            raise ValueError(f'{uid} 查無角色 {speaker}')
        text = string(item.get('text'),uid+' text',96)
        if any(not x.strip() for x in text.split('|')) or '-->' in text:
            raise ValueError(f'{uid} 字幕換行格式不正確')
        reading = string(item['reading'],uid+' reading',65) if 'reading' in item else None
        if reading is None and matcher and matcher.search(text):
            if re.search(r'[(（【\[*]',text):
                raise ValueError(f'{uid} 有括號註記，請先核對發音稿')
            reading = matcher.sub(lambda match: glossary[match[0]],text).replace('|','')
            reading = string(reading,uid+' reading',65)
        if (not reading and len(text.replace('|',''))>55) or not any(c.isalnum() for c in (reading or text)):
            raise ValueError(f'{uid} 請在換氣處分句或提供發音稿')
        if re.search(r'\s~',text) or (reading and re.search(r'\s~',reading)):
            raise ValueError(f'{uid} 的台詞及發音稿請分別寫入 text 與 reading')
        if reading and '|' in reading:
            raise ValueError(f'{uid} 發音稿不可含 |')
        if re.search(r'[(（【\[*]',reading or text):
            raise ValueError(f'{uid} 請把動作指示與朗讀文字分開，另填 reading')
        phone = item.get('phone',False)
        if type(phone) is not bool:
            raise ValueError(f'{uid} phone 應為布林值')
        if 'pick_sha256' in item and (not item.get('pick') or not isinstance(item['pick_sha256'],str)
                                     or not re.fullmatch('[a-f0-9]{64}',item['pick_sha256'])):
            raise ValueError(f'{uid} 選聲驗證碼需搭配 pick 或在重錄時一起清除')
        result.append(dict(id=uid, speaker=speaker, text=text, reading=reading, phone=phone,
            speed=number(item.get('speed',1.0),uid+' speed',.8,1.25,False),
            gap_ms=number(item.get('gap_ms',160 if i>1 else 100),uid+' gap_ms',0,60000),
            temperature=number(item.get('temperature',.647),uid+' temperature',.4,.95,False),
            retake=number(item.get('retake',0),uid+' retake',0,999),
            pick=number(item.get('pick',0),uid+' pick',0,variants),pick_sha256=item.get('pick_sha256')))
    used = {r['speaker'] for r in result}
    return dict(title=title, episode=ep, variants=variants,
                cast={k:v for k,v in voices.items() if k in used}, lines=result)


def read_job(path):
    return validate(json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique))


def compare(before,after):
    """Compare exported line WAVs, independent of changes to the overall timeline."""
    def hashes(folder):
        lines = folder/'lines'
        if lines.is_symlink() or not lines.is_dir():
            raise ValueError('請指定含有 lines 的匯出目錄')
        result = {}
        for path in lines.glob('*.wav'):
            if path.is_symlink() or not path.is_file() or not ID.fullmatch(path.stem):
                raise ValueError('逐句 WAV 名稱或類型異常')
            with path.open('rb') as stream:
                result[path.stem] = file_digest(stream,'sha256').digest()
        if not result:
            raise ValueError('匯出目錄沒有逐句 WAV')
        return result
    old,new = hashes(before),hashes(after)
    shared = old.keys() & new.keys()
    changed = sorted(k for k in shared if old[k]!=new[k])
    return dict(added=sorted(new.keys()-old.keys()),removed=sorted(old.keys()-new.keys()),
                changed=changed,unchanged=len(shared)-len(changed))


@contextmanager
def lock(root):
    if root.is_symlink():
        raise ValueError('工作區不可是符號連結')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    mark = root/'.script-dub-v1'
    if not mark.exists() and any(root.iterdir()):
        raise ValueError('請指定新的專用工作區，或同一作品曾用的配音工作區')
    if any(p.is_symlink() for p in (mark,root/'voices',root/'takes',root/'exports',root/'processed')):
        raise ValueError('工作區內不可使用符號連結')
    with mark.open('a+') as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def recording_key(job):
    fixed = [{k:v for k,v in r.items() if k not in ('gap_ms','phone','speed','pick','pick_sha256')} for r in job['lines']]
    return key({**job,'lines':fixed})


def reuse(job, root, source, perform):
    if not (root/'.script-dub-v1').is_file() or source.parent != root/'exports':
        raise ValueError('請使用工作區 exports 下的原始匯出目錄')
    report = json.loads((source/'report.json').read_text(encoding='utf8'),object_pairs_hook=unique)
    if report.get('recording_key') != recording_key(job):
        raise ValueError('配音條件改變，請使用 run 補錄。remix 只可調整 pick、gap_ms、speed 和 phone')
    slots = {}
    for line,prev in zip(job['lines'],report['lines'],strict=True):
        if line['id'] != prev['id']:
            raise ValueError('匯出記錄和錄音單不符')
        options = {}
        for alt in prev['alternatives']:
            if not re.fullmatch(r'[0-9a-f]{24}\.wav',alt['file']):
                raise ValueError('候選檔名不合法')
            expected = {k:alt[k] for k in ('number','reading','temperature','sha256')}
            take = perform.saved(root/'takes'/alt['file'],expected)
            if not take:
                raise ValueError(f"{line['id']} 候選已遺失或損壞，請用 run 修復")
            options[take['number']] = take
        slots[line['id']] = options
    return report['references'],perform.select(job,slots)


def run(job, root, models=None, batch=10, source=None):
    start = time.perf_counter()
    for cmd in ('ffmpeg','ffprobe'):
        if not shutil.which(cmd):
            raise ValueError(f'缺少 {cmd}')
    if not source:
        from models import verify_install
        verify_install(models)
    os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',
                      TOKENIZERS_PARALLELISM='false')
    import perform
    import mix
    from datetime import datetime
    with lock(root):
        refs,picks = reuse(job,root,source,perform) if source else perform.record(job,root,models,batch)
        recorded = time.perf_counter()
        folder = root/'exports'
        folder.mkdir(exist_ok=True)
        tag = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        out = folder/f"e{job['episode']:02}-{tag}"
        with tempfile.TemporaryDirectory(dir=folder,prefix='.mix-') as tmp:
            dest = Path(tmp)
            playlist = [{**line,'audio': root/'takes'/p['file']} for line,p in zip(job['lines'],picks,strict=True)]
            timecodes = mix.render(playlist,dest,cache=root/'processed')
            report = []
            for row,p,cue in zip(job['lines'],picks,timecodes,strict=True):
                report.append({**row, **p, **cue})
            manifest = dict(title=job['title'],job_key=key(job),recording_key=recording_key(job),
                            references=refs,lines=report)
            (dest/'report.json').write_text(json.dumps(manifest,
                                                       ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf8')
            perform.verify(dest,report)
            dest.rename(out)
        flags = [r['id'] for r in report if r['flags']]
        checks = [k for k,v in refs.items() if v['flags']]
        end = time.perf_counter()
        print(encoded(dict(output=str(out),lines=len(report),review=flags,review_voices=checks,
                           setup_and_takes_s=round(recorded-start,3),mix_verify_s=round(end-recorded,3),
                           elapsed_s=round(end-start,3),mode='remix' if source else 'run',
                           status='needs_review' if flags or checks else 'automatic_checks_passed')))
        return out


def main():
    p = argparse.ArgumentParser(description='劇本配音。check 不下載也不寫檔，run 使用本機模型。')
    sub = p.add_subparsers(dest='action',required=True)
    sub.add_parser('check').add_argument('job',type=Path)
    c = sub.add_parser('compare',help='比對兩個匯出版本中的逐句 WAV')
    c.add_argument('before',type=Path)
    c.add_argument('after',type=Path)
    edit = sub.add_parser('remix',help='使用已驗證的候選重新混音，無須模型')
    edit.add_argument('job',type=Path)
    edit.add_argument('--from',dest='source',type=Path,required=True)
    r = sub.add_parser('run')
    r.add_argument('job',type=Path)
    r.add_argument('--work',type=Path,required=True)
    r.add_argument('--models',type=Path,required=True)
    r.add_argument('--batch',type=int,default=10,choices=range(1,11))
    args = p.parse_args()
    if args.action=='compare':
        print(encoded(compare(args.before,args.after)))
        return
    job = read_job(args.job)
    print(encoded(dict(title=job['title'],roles=list(job['cast']),lines=len(job['lines']),
                      check_readings=[r['id'] for r in job['lines'] if r['reading']],
                      candidates=len(job['lines'])*job['variants'])),flush=True)
    if args.action=='run':
        run(job,Path(os.path.abspath(args.work)),args.models.resolve(),args.batch)
    elif args.action=='remix':
        source = args.source.resolve(strict=True)
        if source.parent.name!='exports' or not (source.parent.parent/'.script-dub-v1').is_file():
            raise ValueError('請指定原工作區中的匯出目錄')
        run(job,source.parent.parent,source=source)


if __name__=='__main__':
    try:
        main()
    except (ValueError, OSError, ImportError, RuntimeError, KeyError, TypeError) as exc:
        sys.exit(f'配音未完成，{exc}')
