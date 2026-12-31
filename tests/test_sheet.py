"""Standard-library tests. No model files, inference or network required."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import dub
import models
import sheet


class ScriptTest(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads((ROOT / 'references/demo.json').read_text(encoding='utf8'))
        self.cast = self.raw['cast']

    def test_demo(self):
        job = dub.validate(self.raw)
        self.assertEqual([x['speaker'] for x in job['lines']], ['安祺', '小岳', '安祺'])
        self.assertEqual(job['variants'], 3)
        self.assertNotEqual(job['cast']['安祺']['seed'], job['cast']['小岳']['seed'])

    def test_glossary_longest_first_once_and_explicit_override(self):
        self.raw['glossary'] = {'AI':'人工智慧','AI 站':'智慧站','智慧站':'錯誤二次替換','我':'誰'}
        self.raw['lines'][0]['text'] = 'AI 站|有 AI 嗎？'
        first,second,_ = dub.validate(self.raw)['lines']
        self.assertEqual(first['reading'],'智慧站有 人工智慧 嗎？')
        self.assertEqual(first['text'],'AI 站|有 AI 嗎？')
        self.assertEqual(second['reading'],self.raw['lines'][1]['reading'])
        self.raw['glossary'] = {'AI':'（動作）'}
        with self.assertRaises(ValueError):
            dub.validate(self.raw)

    def test_phone_reading_and_stage(self):
        script = '【早上 08:55】\n*安祺：幾點了？*\n小岳（電話）：9 點。 ~ 九点。'
        rows = sheet.prepare(script, self.cast, 2)['lines']
        self.assertEqual([r['text'] for r in rows], ['幾點了？', '9 點。'])
        self.assertEqual(rows[1]['reading'], '九点。')
        self.assertTrue(rows[1]['phone'])

    def test_section_isolation(self):
        script = '## 第 01 集\n安祺：早。\n## 第 02 集 夜班\n**小岳：** 晚安。'
        job = sheet.prepare(script, self.cast, 2, True)
        self.assertEqual(job['title'], '夜班')
        self.assertEqual([r['text'] for r in job['lines']], ['晚安。'])
        self.assertEqual(dub.validate(job)['variants'], 2)
        with self.assertRaises(ValueError):
            sheet.prepare(script, self.cast, 3, True)

    def test_ambiguous_directions_and_readings_fail_closed(self):
        for line in ('（安祺：起身）', '小岳：等一下。（開門）', '安祺：好。 ~ 甲 ~ 乙',
                     '安祺：早。 小岳：午安。', '陌生人：誰？', '這是動作還是台詞？'):
            with self.subTest(line=line), self.assertRaises(ValueError):
                sheet.prepare('安祺：嗯？\n'+line, self.cast, 1)

    def test_bad_options(self):
        for k, v in [('id','../x'),('id','NIGHT_02'),('gap_ms',-1),('phone','false'),
                     ('speed',float('nan')),('speaker','無'),('pick',4),('text','原文 ~ 讀音')]:
            with self.subTest(key=k), self.assertRaises(ValueError):
                dub.validate({**self.raw, 'lines':[{**self.raw['lines'][0],k:v},self.raw['lines'][1]]})

    def test_duplicate_json(self):
        with self.assertRaises(ValueError):
            json.loads('{"cast":{},"cast":{}}', object_pairs_hook=dub.unique)

    def test_workspace(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            marker = root/'other.txt'
            marker.write_text('original')
            with self.assertRaises(ValueError), dub.lock(root):
                self.fail('unexpected lock')
            self.assertEqual(marker.read_text(),'original')
            with dub.lock(root/'production'):
                with self.assertRaises(BlockingIOError), dub.lock(root/'production'):
                    self.fail('duplicate lock')

    def test_compare_exported_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = [Path(d)/name for name in ('before', 'after')]
            for folder in (a,b):
                (folder/'lines').mkdir(parents=True)
                (folder/'lines/same.wav').write_bytes(b'same')
            (a/'lines/old.wav').write_bytes(b'original')
            (b/'lines/new.wav').write_bytes(b'new')
            (a/'lines/retake.wav').write_bytes(b'a')
            (b/'lines/retake.wav').write_bytes(b'b')
            self.assertEqual(dub.compare(a,b),dict(added=['new'], removed=['old'],
                                                    changed=['retake'], unchanged=1))

    def test_model_verify_does_not_trust_file_name(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            with patch.object(models,'SPEC',{'design':{'files':{'test.bin':(2,sha256(b'ok').hexdigest())}}}), \
                 patch.object(models,'ASR',{}):
                path = root/'design/test.bin'
                path.parent.mkdir()
                path.write_bytes(b'ok')
                models.verify_install(root)
                for bad in (b'',b'no'):
                    path.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        models.verify_install(root)

    def test_interrupted_download_keeps_progress(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)/'file'
            part = Path(d)/'file.part'
            def transfer(args, **kwargs):
                self.assertNotIn('--retry',args)
                self.assertEqual(args[args.index('-C')+1],'-')
                if not part.exists():
                    part.write_bytes(b'a')
                    raise subprocess.CalledProcessError(28,args)
                self.assertEqual(part.read_bytes(),b'a')
                with part.open('ab') as f:
                    f.write(b'b')
            with patch.object(models.subprocess,'run',side_effect=transfer), patch.object(models.time,'sleep'):
                models.fetch('https://example.org/file',out,(2,sha256(b'ab').hexdigest()))
            self.assertEqual(out.read_bytes(),b'ab')
            self.assertFalse(part.exists())


if __name__ == '__main__':
    unittest.main()
