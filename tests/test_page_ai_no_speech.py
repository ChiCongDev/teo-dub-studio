"""23/12/2026: auto mode schedules a video made without speech (own sound, 1.0.25) using its title; nothing else changes."""
import json
import unittest

from tests import test_page_ai_auto as auto
from teodub import page_ai
from teodub.campaign import read_json
from teodub.common import atomic_json, hash_file

MESSAGE = 'Video không có lời nói: đã xuất bản giữ nguyên âm thanh gốc, không lồng tiếng, không phụ đề.'


class NoSpeechAutoTests(unittest.TestCase):
    setUp = auto.AutoControllerTests.setUp
    saved = auto.AutoControllerTests.saved
    start = auto.AutoControllerTests.start
    cycle = auto.AutoControllerTests.cycle
    schedules = auto.AutoControllerTests.schedules

    def no_speech_video(self, number, *, mark=True, message=MESSAGE):
        job = self.root/'campaigns'/self.campaign/'jobs'/f'{number:04}'
        video = self.root/'outputs'/f'Video {number}.mp4'
        video.write_bytes(b'synthetic no-speech video '+bytes([number]))
        plan = self.root/'outputs'/f'plan-{number}.json'
        plan.write_text('{}', encoding='utf-8')
        outputs = dict(video=str(video), plan=str(plan))
        state = dict(rendered=dict(outputs=outputs, hashes={k: hash_file(v) for k, v in outputs.items()}))
        if mark:
            state['no_speech'] = dict(reason='Chưa nhận được lời nói trong video.')
        atomic_json(job/'state.json', state)
        path = self.root/'campaigns'/self.campaign/'campaign.json'
        data = read_json(path)
        data['items'].append(dict(number=number, status='completed', job=str(job), outputs=outputs, message=message,
                                  title='自律期懒人福音！免浸泡的荞麦'))
        atomic_json(path, data)
        return f'{self.campaign}:{number}'

    def prompts(self):
        return [call.args[0] for call in self.invoke.call_args_list]

    def test_a_no_speech_video_is_scheduled_from_its_title(self):
        key = self.no_speech_video(2)
        self.start()
        self.cycle()
        rows = self.schedules()
        self.assertEqual(sorted(r['source_key'] for r in rows), sorted([f'{self.campaign}:1', key]))
        self.assertTrue(all(r['state'] == 'armed' for r in rows))
        prompt = self.prompts()[0]
        self.assertIn(page_ai.NO_SPEECH_RULE, prompt)
        video = next(v for v in json.loads(prompt.rsplit('\n', 1)[-1])['videos'] if v['key'] == key)
        self.assertEqual((video['content_verified'], video['no_speech'], video['dialogue_excerpt']), (True, True, ''))

    def test_without_a_no_speech_video_the_prompt_is_unchanged(self):
        self.start()
        self.cycle()
        prompt = self.prompts()[0]
        self.assertNotIn(page_ai.NO_SPEECH_RULE, prompt)
        self.assertNotIn('no_speech', prompt.rsplit('\n', 1)[-1])

    def test_a_finished_video_without_subtitles_and_without_the_mark_is_still_left_out(self):
        unmarked = self.no_speech_video(2, mark=False)
        other = self.no_speech_video(3, message='Đã xuất đủ nội dung.')
        self.start()
        self.cycle()
        keys = {r['source_key'] for r in self.schedules()}
        self.assertNotIn(other, keys)
        self.assertNotIn(unmarked, keys)
        self.assertNotIn(other, self.store.auto_ready(self.account, self.page, self.store.policy(self.account, self.page)['config']))


if __name__ == '__main__':
    unittest.main()
