"""Local-only reference generation, auditions, line selection, and delivery checks."""
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
import gc
import hashlib
import json
import math
import re
import subprocess
import tempfile

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from opencc import OpenCC
from dub import key, encoded
from models import SPEC

CONVERT = OpenCC('t2s')
HZ = 24000


def normalize(text):
    return CONVERT.convert(text.replace('|','').replace('妳','你').replace('姊','姐'))


def phonetic(text):
    from pypinyin import lazy_pinyin
    clean = ''.join(c for c in normalize(text).lower() if c.isalnum())
    return lazy_pinyin(clean, errors=lambda x:list(x))


def pitch(x):
    """Compare median fundamental frequency to the character's own dry audition."""
    y = x[::3]
    if y.size < 360:
        return 0
    frames = np.lib.stride_tricks.sliding_window_view(y, 360)[::196]
    frames = frames[frames.std(axis=1) > .01]
    if not len(frames):
        return 0
    p = np.abs(np.fft.rfft((frames-frames.mean(axis=1,keepdims=True))*np.hanning(360),720))**2
    cc = np.fft.irfft(p)[:,:100]
    a = 13+np.argmax(cc[:,13:],axis=1)
    v = a[cc[np.arange(len(a)),a] > .40*cc[:,0]]
    return round(float(np.median(8000/v)),2) if len(v) else 0


def trim(x):
    if not x.size or not np.isfinite(x).all():
        raise ValueError('錄音為空或有非數值樣本')
    frames = np.pad(x, (0,(-len(x))%240)).reshape(-1,240)
    energy = np.sqrt(np.mean(frames**2,axis=1))
    chosen = np.flatnonzero(energy > max(.0009,.024*np.quantile(energy,.96)))
    if not len(chosen):
        raise ValueError('錄音只有靜音')
    return x[max(0,chosen[0]-6)*240:(chosen[-1]+11)*240]


def recognizer(models):
    import sherpa_onnx
    src = models/'asr'
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(src/'model.int8.onnx'), tokens=str(src/'tokens.txt'), num_threads=2,
        language='auto', use_itn=False,debug=False)


def listen(rec,x):
    samples = np.pad(resample_poly(x,2,3),(2400,4800))
    st = rec.create_stream()
    st.accept_waveform(16000,samples)
    rec.decode_stream(st)
    return re.sub('<[|].*?[|]>', '', st.result.text).strip(), st.result.lang.strip('<|>')


def assess(rec,x,expected,anchor,rate):
    heard,language = listen(rec,x)
    truth = phonetic(expected)
    same = SequenceMatcher(None,truth,phonetic(heard),autojunk=False).ratio()
    hz = pitch(x)
    duration = len(x)/HZ
    ratio = duration/(max(1,len(truth))/rate+min(.48,.14+.16*expected.count('…')))
    penalty = min(1.4, max(0,abs(math.log(ratio))-.175)*.71)
    drift = abs(math.log(hz/anchor)) if hz and anchor else 0
    clipped = bool(np.mean(np.abs(x)>.98)>.005)
    value = 4.85*same-penalty-min(1.23,drift*.43)-int(not hz)-.39*clipped
    flags = []
    if language != 'zh':
        flags.append('語言待聽辨')
        value -= 2
    if not heard or same < .9999:
        flags.append('發音待聽辨')
    if ratio < .57 or ratio > 1.95:
        flags.append('長度異常')
    if drift > .55 or not hz:
        flags.append('音高待聽辨')
    if clipped:
        flags.append('可能削波')
    return dict(asr=heard, language=language, similarity=round(same,4), hz=hz, seconds=round(duration,4),
                score=round(value,5),flags=flags)


def save(path, x, data):
    # Commit metadata last. Recompute an interrupted or damaged take on the next run.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        wav, meta = Path(tmp)/'mono.wav',Path(tmp)/'meta.json'
        sf.write(wav,x,HZ,subtype='PCM_16')
        data = dict(data,sha256=hashlib.sha256(wav.read_bytes()).hexdigest(),file=path.name)
        meta.write_text(encoded(data),encoding='utf8')
        wav.replace(path)
        meta.replace(path.with_suffix('.json'))
    return data


def saved(path,expected):
    note = path.with_suffix('.json')
    if path.is_symlink() or note.is_symlink():
        raise ValueError('錄音快取不可為符號連結')
    if not path.is_file() or not note.is_file():
        return None
    try:
        d = json.loads(note.read_text(encoding='utf8'))
    except (ValueError,UnicodeError):
        return None
    if not isinstance(d,dict) or d.get('file') != path.name:
        return None
    if any(type(d.get(k)) is not type(v) or d[k] != v for k,v in expected.items()):
        return None
    if not isinstance(d.get('asr'),str) or not isinstance(d.get('flags'),list):
        return None
    if not all(isinstance(f,str) for f in d['flags']):
        return None
    for k in ('hz','score','seconds','similarity'):
        if type(d.get(k)) not in (int,float) or not -1e6 < d[k] < 1e6:
            return None
    if d['seconds'] <= 0 or d['hz'] < 0 or not 0 <= d['similarity'] <= 1:
        return None
    if 'number' in expected and any(type(d.get(k)) is not int for k in ('seed','cap','sequence')):
        return None
    if d.get('sha256')!=hashlib.sha256(path.read_bytes()).hexdigest():
        return None
    return d


def signal(piece):
    if piece.sample_rate != HZ:
        raise ValueError('預期為 24 kHz，請核對 MLX Audio 及模型版本')
    return np.asarray(piece.audio, dtype='float32').ravel()


def audition(generate,profile,rec,name):
    """Use the original seed first and retry only clearly unusable new auditions."""
    for offset in range(3):
        seed = (profile['seed']+offset) % (2**32)
        raw = generate(seed)
        if not raw.size or not np.isfinite(raw).all():
            continue
        try:
            dry = trim(raw)
        except ValueError:
            continue
        qa = assess(rec,dry,profile['sample'],0,4.7)
        if qa['language']=='zh' and qa['asr'] and qa['similarity'] >= .66:
            return raw,dict(**profile,**qa,actual_seed=seed)
    raise ValueError(f'{name} 三次試音皆無法確認為華語或對齊原稿，請檢查試音稿及聲音設定')


def design(job,root,models,rec):
    model = None
    refs = {}
    for name, data_in in job['cast'].items():
        profile = {k:v for k,v in data_in.items() if k!='ref_text'}
        profile['sample'] = normalize(profile['sample'])
        profile['direction'] = '用普通话说话，' + normalize(profile['direction'])
        sig = key(['mandarin-design-2',SPEC['design']['revision'],profile])
        file = root/'voices'/f'{sig}.wav'
        data = saved(file,profile)
        if data is None:
            if model is None:
                import mlx.core as mx
                from mlx_audio.tts.utils import load_model
                model = load_model(str(models/'design'))
            print('試音', name, flush=True)
            def generate(seed):
                mx.random.seed(seed)
                seq = next(model.generate_voice_design(text=profile['sample'],instruct=profile['direction'],
                             language='Chinese',temperature=.79,top_k=45,top_p=.97,max_tokens=186))
                return signal(seq)
            raw,info = audition(generate,profile,rec,name)
            data = save(file,raw,info)
        words = normalize(data_in.get('ref_text',profile['sample']))
        if 'ref_text' in data_in:
            # Preserve the original audition even if it pronounced a word differently.
            if SequenceMatcher(None,phonetic(words),phonetic(profile['sample'])).ratio() < .66:
                raise ValueError(f'{name} 的 ref_text 與試音落差過大，請核對原錄音')
            raw, _ = sf.read(file,dtype='float32')
            data = {**data,**assess(rec,trim(raw),words,0,4.7)}
        refs[name] = {**data,'ref_text':words}
    return refs


def candidates(job, root, models, refs, rec, batch):
    todo = defaultdict(list)
    slots = defaultdict(dict)
    for line in job['lines']:
        name = line['speaker']
        profile = refs[name]
        reading = normalize(line['reading'] or line['text'])
        for i in range(1,job['variants']+1):
            sig = key(['mandarin-base-2',SPEC['base']['revision'],job['episode'],line['id'],reading,
                       profile['sha256'],profile['ref_text'],line['temperature'],line['retake'],i])
            path = root/'takes'/f'{sig}.wav'
            data = saved(path,dict(number=i,reading=reading,temperature=line['temperature']))
            if data:
                slots[line['id']][i] = data
            else:
                todo[name,line['temperature'],line['retake']].append((line['id'],i,reading,path))
    if not todo:
        return slots
    import mlx.core as mx
    from mlx_audio.tts.utils import load_model
    mx.clear_cache()
    model = load_model(str(models/'base'))
    for (name,temp,retake),items in todo.items():
        ref = refs[name]
        items.sort(key=lambda x:len(x[2]))
        code = ref['preset'] or name
        for start in range(0,len(items),batch):
            group = items[start:start+batch]
            texts = [g[2] for g in group]
            seed = (842+job['episode']*39+941*start+247*ord(code[0])+retake*7919) % (2**32)
            cap = min(215,40+6*max(map(len,texts)))
            mx.random.seed(seed)
            print('配音',name,start+1,'–',start+len(group),'/',len(items),flush=True)
            results = model.batch_generate(texts=texts,ref_audio=str(root/'voices'/ref['file']),
                      ref_text=ref['ref_text'],lang_code='Chinese',temperature=temp,top_k=49,
                      top_p=.955,repetition_penalty=1.035,max_tokens=cap)
            for piece in results:
                uid,i,reading,path = group[piece.sequence_idx]
                try:
                    dry = trim(signal(piece))
                except ValueError as exc:
                    print(uid,i,exc,flush=True)
                    continue
                qa = assess(rec,dry,reading,ref['hz'],4.7)
                if piece.token_count >= cap-1:
                    qa['flags'].append('可能截尾')
                    qa['score'] -= 1
                slots[uid][i] = save(path,dry,dict(number=i,seed=seed,cap=cap,reading=reading,
                        sequence=piece.sequence_idx,temperature=temp,**qa))
            mx.clear_cache()
    return slots


def select(job,slots):
    picks = []
    for line in job['lines']:
        uid, requested = line['id'],line['pick']
        options = slots.get(uid,{})
        if not options or (requested and requested not in options):
            raise ValueError(f'{uid} 缺少可用版本，請調整發音稿或增加 retake 後重錄')
        best = options[requested] if requested else max(options.values(),key=lambda a:(a['score'],-a['number']))
        if line.get('pick_sha256') and best['sha256'] != line['pick_sha256']:
            raise ValueError(f'{uid} 與盲聽時的錄音不同，請使用原工作區和原始匯出版本')
        flags = list(best['flags'])
        if len(options)<job['variants']:
            flags.append('候選不足')
        if line['reading'] and phonetic(line['reading']) != phonetic(line['text']):
            flags.append('核對發音稿與字幕')
        picks.append({**best,'flags':flags,'alternatives':[v for _,v in sorted(options.items())]})
    return picks


def record(job,root,models,batch):
    for sub in ['voices','takes']:
        (root/sub).mkdir(exist_ok=True)
    rec = recognizer(models)
    refs = design(job,root,models,rec)
    gc.collect()
    slots = candidates(job,root,models,refs,rec,batch)
    gc.collect()
    return refs,select(job,slots)


def verify(dest,report):
    wav = sf.info(dest/'mix.wav')
    if wav.samplerate!=48000 or wav.channels!=2 or wav.subtype!='PCM_24':
        raise RuntimeError('WAV 規格異常')
    if abs(wav.frames/48-report[-1]['end_ms']) > 1:
        raise RuntimeError('字幕尾端與聲音不符')
    cues = (dest/'captions.srt').read_text(encoding='utf8').strip().split('\n\n')
    if len(cues) != len(report):
        raise RuntimeError('字幕數量與劇本不符')
    for cue,line in zip(cues,report,strict=True):
        if '|'.join(cue.splitlines()[2:]) != line['text'] or not (dest/'lines'/(line['id']+'.wav')).is_file():
            raise RuntimeError(f"{line['id']} 輸出與台詞不符")
    path = str(dest/'preview.m4a')
    info = subprocess.check_output(['ffprobe','-v','error','-select_streams','a:0','-show_entries',
                   'stream=duration,codec_name,channels,sample_rate','-of','json',path],timeout=60)
    s = json.loads(info)['streams'][0]
    if s['codec_name']!='aac' or int(s['sample_rate'])!=48000 or s['channels']!=2 or abs(float(s['duration'])-wav.duration)>.12:
        raise RuntimeError('手機試聽檔的聲道、時長或編碼異常')
    subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',path,'-f','null','-'],
                   check=True,timeout=max(60,2*wav.duration))
