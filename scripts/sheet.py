"""Turn speaker-labelled plain text or Markdown into an editable recording sheet."""
import argparse
import json
from pathlib import Path
import re

from dub import unique,validate


def prepare(source, cast, episode, section=False):
    rows = []
    active = not section
    title = f'第 {episode} 集'
    matches = 0
    for n,line in enumerate(source.splitlines(),1):
        line = line.strip()
        head = re.fullmatch(r'#{1,6}\s*第\s*([0-9]+)\s*集(.*)',line)
        if not head and re.match(r'^#{1,6}\s*第\s*\S{1,9}?\s*集', line):
            raise ValueError(f'原稿第 {n} 行請將集號轉為阿拉伯數字後再分集')
        if head:
            if section:
                active = int(head[1]) == episode
            if active:
                matches += 1
                if matches>1 or int(head[1]) != episode:
                    raise ValueError('多集稿請分集指定 --episode 編號及 --section')
                title = head[2].strip() or title
            continue
        if not active or not line or line.startswith('#'):
            continue
        if re.fullmatch(r'\*(?!\*).+?(?<!\*)\*|【[^】]+】|\[[^\]]+\]|（[^）]+）|\([^)]+\)',line):
            inner = line[1:-1].strip()
            # A scene time, e.g. 08:55, isn't a speaker label.
            if not re.match(r'[^:：]{1,64}[:：]',re.sub(r'(?<=\d)[:：](?=\d)', '',inner)):
                continue
            if not line.startswith('*'):
                raise ValueError(f'原稿第 {n} 行括號內有冒號，請區分說話者與動作')
            who = re.split('[:：]',inner,maxsplit=1)[0].strip()
            if re.sub(r'[（(](通話|電話|電話裡|電話中|電話音)[）)]$','',who) not in cast:
                raise ValueError(f'原稿第 {n} 行含冒號，請檢查是註記或台詞')
            line = inner
        line = re.sub(r'^\*\*([^*]+?)[:：]\*\*',r'**\1**：',line)
        m = re.fullmatch(r'\*\*([^*]+)\*\*(?:\s*[:：]\s*|\s+)(.+)',line)
        if not m:
            m = re.fullmatch(r'([^:：]+?)\s*[:：]\s*(.+)',line)
        if not m:
            raise ValueError(f'原稿第 {n} 行無法判定是台詞或動作。請核對原稿後整理副本')
        name,text = [v.strip() for v in m.groups()]
        attributes = {}
        if re.search(r'\s~',text):
            parts = re.split(r'\s+~\s*',text)
            if len(parts)!=2 or not all(x.strip() for x in parts):
                raise ValueError(f'原稿第 {n} 行有無法解析的發音稿')
            text,attributes['reading'] = (x.strip() for x in parts)
        tag = re.fullmatch(r'(.+?)[（(](通話|電話|電話裡|電話中|電話音)[）)]',name)
        if tag:
            name = tag[1].strip()
            attributes['phone'] = True
        if name not in cast:
            raise ValueError(f'原稿第 {n} 行缺少角色 {name} 的設定')
        if re.search(r'[(（【\[*]',text):
            raise ValueError(f'原稿第 {n} 行可能有表演提示。請分開口白與提示，避免朗讀舞台動作')
        if any(re.search(re.escape(actor)+r'\s*[:：]',text) for actor in cast):
            raise ValueError(f'原稿第 {n} 行可能有多人對白，請分行核對')
        rows.append({'id':f'e{episode:02}_{len(rows)+1:05}','speaker':name,'text':text,**attributes})
    if section and not matches:
        raise ValueError('找不到指定集數的 Markdown 標題')
    data = dict(episode=episode,title=title,cast=cast,lines=rows)
    validate(data)
    return data


def main():
    p = argparse.ArgumentParser()
    p.add_argument('source', type=Path)
    p.add_argument('cast', type=Path)
    p.add_argument('dest', type=Path)
    p.add_argument('--episode', type=int, default=1)
    p.add_argument('--section', action='store_true')
    args = p.parse_args()
    cast = json.loads(args.cast.read_text(encoding='utf-8-sig'),object_pairs_hook=unique)
    source = args.source.read_text(encoding='utf-8-sig')
    sheet = prepare(source,cast,args.episode,args.section)
    with args.dest.open('x',encoding='utf8') as out:
        json.dump(sheet,out,ensure_ascii=False,indent=2)
        out.write('\n')
    print('台詞數',len(sheet['lines']),args.dest)


if __name__=='__main__':
    try:
        main()
    except (ValueError,OSError) as exc:
        raise SystemExit(str(exc))
