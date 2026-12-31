"""Build a portable blind listening test. Keep the answer key off the listening page."""
import argparse
from array import array
import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from secrets import SystemRandom, token_hex
import subprocess
import sys
import wave

from dub import encoded, key, read_job, unique

RATE = 24000
BUDGET = 24 * 1024 * 1024
CODES = 'ABCDE'


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique)


def sample(path, expected=None):
    """Use identical format and active RMS matching for all audition clips."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32 * 1024**2:
        raise ValueError(f'缺少錄音或檔案過大 {path.name}')
    if expected and sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f'候選錄音已變動 {path.name}')
    raw = subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-protocol_whitelist','file',
                          '-f','wav','-i',str(path.resolve()),'-t','61','-ac','1','-ar',str(RATE),
                          '-f','s16le','pipe:1'],capture_output=True,timeout=30,check=True).stdout
    data = array('h',raw)
    if sys.byteorder != 'little':
        data.byteswap()
    n = len(data)
    if n < RATE//50 or n > RATE*60:
        raise ValueError(f'單句需介於 0.02 至 60 秒 {path.name}')
    peak = max(map(abs,data))
    active = [v*v for v in data if abs(v) > peak*.04]
    if not active:
        raise ValueError(f'錄音沒有可用訊號 {path.name}')
    gain = min(29000/peak, 2900/(sum(active)/len(active))**.5, 8)
    pcm = array('h',(round(v*gain) for v in data))
    bars = [round(100*max(map(abs,pcm[i*n//96:(i+1)*n//96]))/(peak*gain))
            for i in range(96)]
    # wave.writeframes consumes native-endian samples.
    buf = BytesIO()
    with wave.open(buf,'wb') as wav:
        wav.setparams((1,2,RATE,n,'NONE','not compressed'))
        wav.writeframes(pcm.tobytes())
    return dict(wav=base64.b64encode(buf.getvalue()).decode('ascii'),
                bars=bars,seconds=round(n/RATE,2))


def make(job, dest, *, export=None, pair=None, ids=None):
    mode = 'takes' if export else 'duel'
    if dest.exists() or dest.is_symlink():
        raise ValueError('請指定新的試聽目錄')
    rows = [r for r in job['lines'] if not ids or r['id'] in ids]
    if ids and len(rows) != len(ids):
        raise ValueError('指定了重複或不存在的台詞 ID')
    if export:
        report = read(export/'report.json')
        if report.get('job_key') != key(job):
            raise ValueError('錄音單與匯出報表版本不符，請指定原錄音單')
        table = {r['id']:r for r in report['lines']}
        takes = export.parent.parent/'takes'
        if takes.is_symlink():
            raise ValueError('不接受候選資料夾捷徑')
    elif pair[0].resolve() == pair[1].resolve():
        raise ValueError('請提供兩個獨立的逐句音檔目錄')
    session = token_hex(12)
    page = dict(mode=mode,session=session,title=job['title'],rows=[])
    answer = dict(mode=mode,session=session,job_key=key(job),lookup={})
    size = 0
    for row in rows:
        uid = row['id']
        if export:
            choices = []
            for alt in table[uid]['alternatives']:
                name = alt['file']
                if Path(name).name != name or not name.endswith('.wav') or not alt['sha256']:
                    raise ValueError(f'{uid} 的候選檔名或驗證碼異常')
                choices.append((alt['number'],takes/name,alt['sha256']))
        else:
            choices = [(label,folder/(uid+'.wav'),None) for label,folder in zip(('left','right'),pair)]
        if not 2 <= len(choices) <= len(CODES):
            raise ValueError(f'{uid} 需要至少兩個可用版本')
        SystemRandom().shuffle(choices)
        clips = []
        lookup = {}
        for code,(ident,path,digest) in zip(CODES,choices):
            clip = sample(path,digest)
            size += len(clip['wav'])
            if size > BUDGET:
                raise ValueError('超過 24 MiB 試聽上限，請用 --ids 分批')
            lookup[code] = dict(pick=ident,pick_sha256=digest) if export else ident
            clips.append(clip)
        answer['lookup'][uid] = lookup
        page['rows'].append(dict(id=uid,speaker=row['speaker'],text=row['text'],clips=clips))
    template = Path(__file__).with_name('review.html').read_text(encoding='utf8')
    logo = Path(__file__).resolve().parents[1]/'docs/script-dub.svg'
    template = template.replace('LOGO_BASE64',base64.b64encode(logo.read_bytes()).decode('ascii'))
    html = template.replace('/*PAYLOAD*/null',encoded(page).replace('<',r'\u003c'))
    dest.mkdir(mode=0o700)
    (dest/'key.json').write_text(encoded(answer)+'\n',encoding='utf8')
    (dest/'listen.html').write_text(html,encoding='utf8')
    return dict(lines=len(rows),page=str(dest/'listen.html'),keep_private=str(dest/'key.json'))


def decode(answer, ballot):
    if ballot.get('session') != answer['session'] or not isinstance(ballot.get('votes'),dict):
        raise ValueError('評選單和試聽場次不符')
    votes, lookup = ballot['votes'],answer['lookup']
    extra = ('keep','redo') if answer['mode']=='takes' else ('tie','neither')
    if votes.keys() != lookup.keys():
        raise ValueError('請完成每句評選')
    result = {}
    for uid,code in votes.items():
        if not isinstance(code,str) or (code not in lookup[uid] and code not in extra):
            raise ValueError(f'{uid} 的選項無效')
        result[uid] = lookup[uid].get(code,code)
    return result


def resolve(answer, ballot, job_path=None, dest=None):
    result = decode(answer,ballot)
    if answer['mode']=='duel':
        if job_path or dest:
            raise ValueError('同稿對比不修改錄音單')
        totals = {k:list(result.values()).count(k) for k in ('left','right','tie','neither')}
        return dict(counts=totals,lines=result)
    if not job_path or not dest:
        raise ValueError('選聲模式需要 --job 原錄音單和 --out 新錄音單')
    job = read_job(job_path)
    if key(job)!=answer['job_key']:
        raise ValueError('原錄音單已變更，無法套用舊的選擇')
    raw = read(job_path)
    for src,row in zip(raw['lines'],job['lines'],strict=True):
        val = result.get(row['id'],'keep')
        if val=='redo':
            src.update(pick=0,retake=row['retake']+1)
            src.pop('pick_sha256',None)
        elif val!='keep':
            src['pick'] = val['pick']
            src['pick_sha256'] = val['pick_sha256']
    from dub import validate
    validate(raw)
    with dest.open('x',encoding='utf8') as f:
        json.dump(raw,f,ensure_ascii=False,indent=2)
        f.write('\n')
    return dict(job=str(dest),lines=result)


def main():
    parser = argparse.ArgumentParser(description='產生本機盲聽頁，或解讀匯出的評選單。')
    sub = parser.add_subparsers(dest='command',required=True)
    for mode in ['takes','duel']:
        cli = sub.add_parser(mode)
        cli.add_argument('job',type=Path)
        if mode=='takes':
            cli.add_argument('export',type=Path)
        else:
            cli.add_argument('pair',type=Path,nargs=2)
        cli.add_argument('dest',type=Path)
        cli.add_argument('--ids',nargs='+')
    cli = sub.add_parser('resolve')
    cli.add_argument('key',type=Path)
    cli.add_argument('ballot',type=Path)
    cli.add_argument('--job',type=Path)
    cli.add_argument('--out',type=Path)
    args = parser.parse_args()
    if args.command=='resolve':
        return resolve(read(args.key),read(args.ballot),args.job,args.out)
    return make(read_job(args.job), args.dest, export=getattr(args,'export',None),
                pair=getattr(args,'pair',None),ids=args.ids)


if __name__ == '__main__':
    try:
        print(encoded(main()))
    except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        sys.exit(f'試聽處理失敗，{exc}')
