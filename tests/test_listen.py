"""Blind test fixtures are synthetic, short, and local. Requires FFmpeg."""
import hashlib
from pathlib import Path
import json
import math
import struct
import sys
import tempfile
import unittest
import wave
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import dub
import listen


def clip(path, freq):
    with wave.open(str(path),'wb') as wav:
        wav.setparams((1,2,24000,0,'NONE','not compressed'))
        wav.writeframes(b''.join(struct.pack('<h',round(16000*math.sin(i*freq*math.tau/24000)))
                                 for i in range(4800)))


class ListeningTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.job_path = ROOT/'references/demo.json'
        self.job = dub.read_job(self.job_path)
        self.dest = self.root/'review'
        self.uid = self.job['lines'][0]['id']
        self.dirs = [self.root/'first', self.root/'second']
        for i,folder in enumerate(self.dirs):
            folder.mkdir()
            clip(folder/(self.uid+'.wav'),250+i*125)

    def test_blind_pair_has_private_key_and_escaped_text(self):
        self.job['title'] = '</script><script>alert("example")</script>'
        listen.make(self.job,self.dest,pair=self.dirs,ids=[self.uid])
        html = (self.dest/'listen.html').read_text(encoding='utf8')
        self.assertNotIn(self.job['title'],html)
        self.assertNotIn('"lookup":',html)
        self.assertNotIn(str(self.root),html)
        answer = listen.read(self.dest/'key.json')
        ballot = dict(session=answer['session'],votes={self.uid:'A'})
        result = listen.resolve(answer,ballot)
        self.assertEqual(result['counts'][answer['lookup'][self.uid]['A']],1)
        ballot['votes'][self.uid] = 'neither'
        self.assertEqual(listen.resolve(answer,ballot)['counts']['neither'],1)

    def test_takes_generate_new_sheet_and_protect_source(self):
        export = self.root/'exports'/'e01'
        export.mkdir(parents=True)
        takes = self.root/'takes'
        takes.mkdir()
        versions = []
        for i in (1,2):
            p = takes/f'{i}.wav'
            clip(p,270*i)
            versions.append(dict(file=p.name,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),number=i))
        report = dict(job_key=dub.key(self.job),lines=[dict(id=self.uid,alternatives=versions)])
        (export/'report.json').write_text(json.dumps(report))
        listen.make(self.job,self.dest,export=export,ids=[self.uid])
        answer = listen.read(self.dest/'key.json')
        ballot = dict(session=answer['session'],votes={self.uid:'B'})
        out = self.root/'selected.json'
        listen.resolve(answer,ballot,self.job_path,out)
        selected = dub.read_job(out)
        choice = answer['lookup'][self.uid]['B']
        self.assertEqual(selected['lines'][0]['pick'],choice['pick'])
        self.assertEqual(selected['lines'][0]['pick_sha256'],choice['pick_sha256'])
        self.assertEqual(selected['lines'][1:],self.job['lines'][1:])
        with self.assertRaises(FileExistsError):
            listen.resolve(answer,ballot,self.job_path,out)
        with self.assertRaises(ValueError):
            listen.resolve(answer,ballot,out,self.root/'stale.json')
        ballot['votes'][self.uid] = 'redo'
        new = self.root/'redo.json'
        listen.resolve(answer,ballot,self.job_path,new)
        self.assertEqual(dub.read_job(new)['lines'][0]['retake'],1)
        self.assertEqual(dub.read_job(self.job_path),self.job)

    def test_mismatched_or_incomplete_ballots(self):
        answer = dict(session='abc',mode='duel',lookup={self.uid:dict(A='left',B='right')})
        for session,votes in [('old',{self.uid:'A'}),('abc',{}),('abc',{self.uid:'redo'}),
                              ('abc',{self.uid:['A']}),('abc',{self.uid:'A','extra':'tie'})]:
            with self.assertRaises(ValueError):
                listen.resolve(answer,dict(session=session,votes=votes))

    def test_invalid_audio_ids_size_and_digests(self):
        for ids in (['missing'],[self.uid,self.uid],None):
            with self.assertRaises(ValueError):
                listen.make(self.job,self.dest,pair=self.dirs,ids=ids)
        with patch.object(listen,'BUDGET',128), self.assertRaises(ValueError):
            listen.make(self.job,self.dest,pair=self.dirs,ids=[self.uid])
        self.assertFalse(self.dest.exists())
        with self.assertRaises(ValueError):
            listen.sample(self.dirs[0]/(self.uid+'.wav'),'invalid')


if __name__=='__main__':
    unittest.main()
