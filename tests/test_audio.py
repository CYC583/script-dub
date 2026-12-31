"""Integration tests in the audio venv. Uses synthetic waveforms and no model downloads."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
import contextlib
import io
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import dub
import mix
import perform
import guard


def tone(freq=330, seconds=.5):
    t = np.arange(round(24000 * seconds)) / 24000
    return (.25 * np.sin(2*np.pi*freq*t)).astype('float32')


class AudioTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.job = dub.read_job(ROOT/'references/demo.json')

    def test_local_render_and_changed_lines(self):
        src = self.root/'tone.wav'
        sf.write(src, tone(), 24000)
        lines = [{**r,'audio':src} for r in self.job['lines']]
        first, second = self.root/'first', self.root/'second'
        first.mkdir()
        second.mkdir()
        times = mix.render(lines,first)
        report = [{**a,**b} for a,b in zip(lines,times,strict=True)]
        perform.verify(first,report)
        self.assertEqual(times[0]['start_ms'],100)
        self.assertEqual(times[1]['start_ms']-times[0]['end_ms'],250)
        self.assertEqual(times[2]['start_ms']-times[1]['end_ms'],380)
        self.assertIn(lines[0]['text'],(first/'captions.srt').read_text(encoding='utf8'))
        self.assertNotIn(lines[1]['reading'],(first/'captions.srt').read_text(encoding='utf8'))
        self.assertEqual(sf.info(first/'mix.wav').subtype,'PCM_24')
        with self.assertRaises(ValueError):
            mix.render(lines,first)
        replace = self.root/'replacement.wav'
        sf.write(replace,tone(650,.6),24000)
        lines[1]['audio'] = replace
        mix.render(lines,second)
        self.assertEqual(dub.compare(first,second), dict(added=[],removed=[],changed=['night_02'],unchanged=2))

    def test_silence_and_nan_rejected(self):
        for data in (np.zeros(4800), np.array([np.nan]), np.array([])):
            with self.assertRaises(ValueError):
                perform.trim(data)

    def test_audition_retry_is_bounded_and_reproducible(self):
        seeds = []
        def generate(seed):
            seeds.append(seed)
            return tone()
        profile = dict(seed=2**32-1,sample='誰在說話')
        with patch.object(perform,'assess',side_effect=[dict(asr='誰在說話',language='yue',similarity=1),
                                                        dict(asr='誰在說話',language='zh',similarity=1)]):
            _,info = perform.audition(generate,profile,None,'角色')
        self.assertEqual(seeds,[2**32-1,0])
        self.assertEqual(info['actual_seed'],0)
        self.assertEqual(info['seed'],profile['seed'])
        with self.assertRaisesRegex(ValueError,'三次'):
            perform.audition(lambda _:np.zeros(6000),profile,None,'角色')

    def test_language_tag_matters_even_when_words_match(self):
        scores = {}
        for language in ('zh','yue'):
            with patch.object(perform,'listen',return_value=('回頭看',language)):
                scores[language] = perform.assess(None,tone(),'回頭看',0,4.7)
        self.assertEqual(scores['yue']['similarity'],1)
        self.assertIn('語言待聽辨',scores['yue']['flags'])
        self.assertNotIn('語言待聽辨',scores['zh']['flags'])
        self.assertGreater(scores['zh']['score'],scores['yue']['score'])

    def test_remix_validates_takes_but_never_calls_models(self):
        work = self.root/'work'
        (work/'takes').mkdir(parents=True)
        (work/'.script-dub-v1').touch()
        slots = {}
        for row in self.job['lines']:
            uid = row['id']
            slots[uid] = {}
            for number in range(1,4):
                key = dub.key([uid,number])
                take = dict(number=number,reading=row['reading'] or row['text'],temperature=.647,
                            seed=0,cap=70,sequence=1,flags=[],asr='測試',hz=300,score=4.9-number*.1,
                            similarity=1.0,seconds=.5)
                slots[uid][number] = perform.save(work/'takes'/(key+'.wav'),tone(220*number),take)
        picks = perform.select(self.job,slots)
        with patch('models.verify_install') as verify,patch.object(perform,'record',return_value=({},picks)) as record, \
             contextlib.redirect_stdout(io.StringIO()):
            first = dub.run(self.job,work,models=self.root)
            self.job['lines'][1]['pick'] = 2
            second = dub.run(self.job,work,source=first)
            self.assertTrue(guard.guard(first,second,['night_02'])['ok'])
            self.job['lines'][1]['pick_sha256'] = slots['night_02'][1]['sha256']
            with self.assertRaisesRegex(ValueError,'盲聽時的錄音不同'):
                dub.run(self.job,work,source=first)
            self.job['lines'][1]['pick_sha256'] = slots['night_02'][2]['sha256']
            self.job['lines'][1]['gap_ms'] += 30
            third = dub.run(self.job,work,source=second)
            self.assertEqual(dub.compare(second,third)['unchanged'],3)
            self.job['lines'][1]['retake'] = 1
            with self.assertRaisesRegex(ValueError,'配音條件'):
                dub.run(self.job,work,source=first)
            self.job['lines'][1]['retake'] = 0
            (work/'takes'/picks[0]['file']).write_bytes(b'broken')
            with self.assertRaisesRegex(ValueError,'候選已遺失'):
                dub.run(self.job,work,source=first)
            self.assertEqual(record.call_count,1)
            self.assertEqual(verify.call_count,1)

    def test_partial_or_corrupt_cache_is_a_miss(self):
        path = self.root/'candidate.wav'
        expected = dict(number=1,reading='你好',temperature=.647)
        data = perform.save(path,tone(),dict(**expected,seed=11,cap=90,sequence=0,
                            flags=[],asr='你好',hz=330,score=4.8,similarity=1.0,seconds=.5))
        self.assertEqual(perform.saved(path,expected),data)
        meta = path.with_suffix('.json')
        for broken in ('{','null','[]','{}',json.dumps({'file':path.name,'sha256':data['sha256']}),
                       json.dumps({**data,'score':float('nan')}),json.dumps({**data,'number':2})):
            meta.write_text(broken,encoding='utf8')
            self.assertIsNone(perform.saved(path,expected))
        meta.write_text(json.dumps(data),encoding='utf8')
        path.write_bytes(b'not the recorded take')
        self.assertIsNone(perform.saved(path,expected))

    def test_symbolic_link_is_not_a_take(self):
        path = self.root/'candidate.wav'
        path.symlink_to(self.root/'missing')
        with self.assertRaises(ValueError):
            perform.saved(path,{})

    def test_explicit_pick_and_review(self):
        row = self.job['lines'][0]
        options = {i:dict(number=i,score=float(i),flags=[]) for i in range(1,4)}
        slots = {row['id']:options}
        self.job['lines'] = [row]
        self.assertEqual(perform.select(self.job,slots)[0]['number'],3)
        tied = {i:dict(number=i,score=4.0,flags=[]) for i in (3,2,1)}
        self.assertEqual(perform.select(self.job,{row['id']:tied})[0]['number'],1)
        row.update(pick=1,reading='這句對不上')
        pick = perform.select(self.job,slots)[0]
        self.assertEqual(pick['number'],1)
        self.assertTrue(pick['flags'])
        options.pop(1)
        with self.assertRaises(ValueError):
            perform.select(self.job,slots)


if __name__ == '__main__':
    unittest.main()
