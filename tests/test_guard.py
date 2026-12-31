"""使用真實暫存 PCM 檔案驗收補錄與字幕，不載入語音模型。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave

SCRIPTS = Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0, str(SCRIPTS))
import guard


def wav(path, pcm, channels=1):
    with wave.open(str(path), 'wb') as stream:
        stream.setparams((channels, 3, 48000, 0, 'NONE', ''))
        stream.writeframes(pcm)


def export(folder, longer, third=3, order=(1, 2, 3)):
    (folder/'lines').mkdir(parents=True, exist_ok=True)
    rows, cues = [], []
    mix = bytearray()
    # 第二句補長 50 ms，只有第三句的時間軸會跟著平移。
    timing = [(10, 60, 10), (80, 180, 20), (180, 230, 0)] if longer else [
              (10, 60, 10), (80, 130, 20), (130, 180, 0)]
    for i, (n, (start, end, gap)) in enumerate(zip(order, timing, strict=True), 1):
        uid, text = f'n{n}', f'夜班|第{n}句。'
        rows.append(dict(id=uid, speaker='甲', text=text, reading=f'第{n}句',
                         start_ms=start, end_ms=end, gap_ms=gap))
        cues.append(f'{i}\n00:00:00,{start:03} --> 00:00:00,{end:03}\n夜班\n第{n}句。')
        sample = bytes([third if n == 3 else n, 127, 245])
        length = 48 * (end-start)
        wav(folder/'lines'/f'{uid}.wav', sample * length)
        mix.extend(bytes(48 * gap * 6))
        mix.extend((sample * 2) * length)
    (folder/'report.json').write_text(json.dumps(dict(lines=rows)), encoding='utf8')
    (folder/'captions.srt').write_text('\n\n'.join(cues) + '\n', encoding='utf8')
    wav(folder/'mix.wav', mix, 2)


class GuardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a, self.b = Path(temp.name)/'a', Path(temp.name)/'b'
        export(self.a, False)
        export(self.b, True)

    def cli(self, *ids):
        proc = subprocess.run([sys.executable, '-B', SCRIPTS/'guard.py', self.a, self.b,
                               '--only', *ids], text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.stderr, '')
        return proc.returncode, json.loads(proc.stdout)

    def test_exact_retake_accepts_shifted_cues_and_rejects_unexpected_edits(self):
        code, result = self.cli('n2')
        self.assertEqual(code, 0)
        self.assertEqual(result, dict(ok=True, only=['n2'], changed=['n2'], unchanged=2,
                                      errors=[], added=[], removed=[]))
        self.assertEqual(self.cli('n1', 'n2')[0], 1)
        export(self.b, True, third=4)
        code, result = self.cli('n2')
        self.assertEqual(code, 1)
        self.assertEqual(result['changed'], ['n2', 'n3'])
        self.assertEqual(self.cli('n3', 'n2')[0], 0)

    def test_missing_and_extra_clip(self):
        (self.b/'lines/n3.wav').rename(self.b/'lines/other.wav')
        result = guard.guard(self.a, self.b, ['n2'])
        self.assertFalse(result['ok'])
        self.assertEqual(result['added'], ['other'])
        self.assertEqual(result['removed'], ['n3'])

    def test_metadata_and_timing_errors(self):
        path = self.b/'report.json'
        original = path.read_text(encoding='utf8')
        for field, value in [('speaker', '乙'), ('reading', '錯字'), ('id', 'n1'),
                             ('start_ms', True), ('gap_ms', -1), ('end_ms', 232)]:
            with self.subTest(field=field):
                data = json.loads(original)
                data['lines'][2][field] = value
                path.write_text(json.dumps(data), encoding='utf8')
                self.assertFalse(guard.guard(self.a, self.b, ['n2'])['ok'])

    def test_unlisted_subtitle_edit_even_when_consistent_with_srt(self):
        path = self.b/'report.json'
        data = json.loads(path.read_text(encoding='utf8'))
        data['lines'][0]['text'] = '夜車|第1句。'
        path.write_text(json.dumps(data), encoding='utf8')
        srt = self.b/'captions.srt'
        srt.write_text(srt.read_text(encoding='utf8').replace('夜班', '夜車', 1), encoding='utf8')
        result = guard.guard(self.a, self.b, ['n2'])
        self.assertEqual(result['errors'], ['n1 未指定補錄，text 卻已改變'])

    def test_reordering_equal_length_lines_is_detected(self):
        export(self.b, True, order=(3, 2, 1))
        result = guard.guard(self.a, self.b, ['n2'])
        self.assertIn('台詞 ID 或順序改變', result['errors'])

    def test_same_length_silent_mix_rejected(self):
        wav(self.b/'mix.wav', bytes(48 * 230 * 6), 2)
        code, result = self.cli('n2')
        self.assertEqual(code, 1)
        self.assertIn('n1', result['errors'][0])

    def test_single_byte_changed_in_gap_or_either_channel(self):
        path = self.a/'mix.wav'
        with wave.open(str(path), 'rb') as stream:
            pcm = stream.readframes(stream.getnframes())
        for segment, pos in [('gap', 48*60*6), ('left', 48*80*6+1), ('right', -1)]:
            with self.subTest(segment=segment):
                changed = bytearray(pcm)
                changed[pos] ^= 1
                wav(path, changed, 2)
                self.assertFalse(guard.guard(self.a, self.b, ['n2'])['ok'])

    def test_srt_text_and_rounding(self):
        path = self.a/'captions.srt'
        original = path.read_text(encoding='utf8')
        for old, new, ok in [(',010', ',011', True), (',010', ',012', False),
                             ('夜班', '夜車', False), ('00:00', '00:99', False)]:
            with self.subTest(new=new):
                path.write_text(original.replace(old, new, 1), encoding='utf8')
                self.assertEqual(guard.guard(self.a, self.b, ['n2'])['ok'], ok)

    def test_truncated_mix_or_clip(self):
        for name in ('mix.wav', 'lines/n2.wav'):
            with self.subTest(name=name):
                path = self.b/name
                original = path.read_bytes()
                path.write_bytes(original[:-6])
                result = guard.guard(self.a, self.b, ['n2'])
                self.assertFalse(result['ok'])
                self.assertIn('截斷', result['errors'][0])
                path.write_bytes(original)


if __name__ == '__main__':
    unittest.main()
