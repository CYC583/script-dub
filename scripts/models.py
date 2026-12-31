"""Fetch fixed public artifacts without sending any project or voice data."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SPEC = json.loads(Path(__file__).with_name('models.json').read_text())
SENSE = 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17'
BUNDLE = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/' + SENSE + '.tar.bz2'
ARCHIVE = (163002883, '7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e')
ASR = {'tokens.txt':(315894,'f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc'),
       'model.int8.onnx':(239233841,'c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51')}


def valid(path, spec):
    size, expected = spec
    if path.is_symlink():
        raise ValueError(f'不接受符號連結 {path}')
    if not path.is_file() or path.stat().st_size != size:
        return False
    if len(expected) == 40:
        # The hub identifies small files by the Git blob object ID.
        h = hashlib.sha1(f'blob {size}\0'.encode())
    else:
        h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(2**20), b''):
            h.update(b)
    return h.hexdigest() == expected


def fetch(url, path, spec):
    if valid(path, spec):
        return
    if path.exists():
        raise ValueError(f'檔案驗證失敗，請改用空白模型目錄或隔離此檔案 {path}')
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + '.part')
    if part.is_symlink():
        raise ValueError(part)
    if part.exists() and part.stat().st_size >= spec[0] and not valid(part, spec):
        part.unlink()
    if not valid(part, spec):
        print('下載', path.name, spec[0], flush=True)
        args = ['curl', '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
                '--connect-timeout', '20', '--max-time', '1200',
                '--speed-limit', '4096', '--speed-time', '90', '-C', '-', '-o', str(part), url]
        # Restart curl to re-read the new partial size. Built-in retries may rewind it.
        for attempt in range(5):
            try:
                subprocess.run(args, check=True, timeout=1230)
                break
            except subprocess.CalledProcessError as exc:
                if exc.returncode not in (5,6,7,16,18,22,28,35,52,55,56,92) or attempt == 4:
                    raise
                if valid(part, spec):
                    break
                size = part.stat().st_size if part.exists() else 0
                print('續傳',path.name,size,'/',spec[0],flush=True)
                time.sleep(2**attempt)
    if not valid(part, spec):
        raise ValueError(f'下載校驗失敗 {part}')
    part.replace(path)


def sense(root):
    out = root / 'asr'
    out.mkdir(exist_ok=True)
    if all(valid(out/k,v) for k,v in ASR.items()):
        return
    for name, spec in ASR.items():
        if (out/name).exists() and not valid(out/name,spec):
            raise ValueError(f'請先隔離損壞的檔案 {out/name}')
    archive = root / (SENSE+'.tar.bz2')
    fetch(BUNDLE, archive, ARCHIVE)
    with tarfile.open(archive, mode='r|bz2') as arc, tempfile.TemporaryDirectory(dir=root) as tmp:
        for member in arc:
            name = Path(member.name).name
            if not member.isfile() or name not in ('model.int8.onnx','model.onnx','tokens.txt'):
                continue
            dest = 'tokens.txt' if name=='tokens.txt' else 'model.int8.onnx'
            part = Path(tmp)/dest
            with arc.extractfile(member) as source, part.open('xb') as writer:
                shutil.copyfileobj(source,writer)
            if not valid(part,ASR[dest]):
                raise ValueError(f'語音辨識校驗失敗 {dest}')
            if not (out/dest).exists():
                part.replace(out/dest)
    if not all(valid(out/k,v) for k,v in ASR.items()):
        raise ValueError('語音辨識模型缺少必要檔案')
    archive.unlink()


def verify_install(root):
    """Verify both ASR and TTS before loading any audio or relying on the cache."""
    files = [(Path(folder)/name, info) for folder, entry in SPEC.items()
             for name, info in entry['files'].items()]
    files += [(Path('asr')/name, info) for name, info in ASR.items()]
    for rel, info in files:
        path = root/rel
        if path.resolve() != path.absolute() or not valid(path,info):
            raise ValueError(f'缺少模型或版本不符 {rel}。請用 models.py 準備指定版本')


def install(root):
    root.mkdir(exist_ok=True, parents=True)
    if any(p.is_symlink() for p in root.rglob('*')):
        raise ValueError('模型目錄內不接受符號連結')
    groups = {}
    for key, entry in SPEC.items():
        url = 'https://huggingface.co/{}/resolve/{}/'.format(entry['repo'],entry['revision'])
        for name,info in entry['files'].items():
            groups.setdefault(tuple(info), []).append((url+name,root/key/name))

    def group(item):
        info, pairs = item
        url, first = pairs[0]
        fetch(url, first, info)
        for _, dup in pairs[1:]:
            if dup.exists():
                if not valid(dup, info):
                    raise ValueError(dup)
                continue
            dup.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(first, dup)
            except OSError:
                shutil.copyfile(first, dup)

    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(sense,root)]
        tasks.extend(pool.submit(group,i) for i in sorted(groups.items(), reverse=True))
        for job in tasks:
            job.result()
    print('模型驗證完成', root)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('root',type=Path)
    install(p.parse_args().root.resolve())
