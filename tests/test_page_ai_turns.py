"""09/12/2026 (owner): a Page with more finished videos than one AI request holds. Each turn sends as many as fit and the auto mode goes
on with the rest; before, the request was too long, the AI was never called and nothing was scheduled.

Real local stores and a real schedule controller; the AI is a synthetic function that reads the prompt. No inference, browser or
Facebook action."""
import json
import time
import unittest
import uuid
from unittest.mock import patch

from teodub import page_ai
from teodub.campaign import read_json
from teodub.common import atomic_json, hash_file
from teodub.page_ai import fit_videos, make_prompt
from tests import test_page_ai as ai_fixtures
from tests import test_page_ai_auto as auto_fixtures
from tests import test_page_ai_slots as slot_fixtures


def payload(prompt):
    return json.loads(prompt.rsplit('\n', 1)[-1])


class ManyVideos(unittest.TestCase):
    """One campaign with `count` finished videos, `length` characters of dialogue each."""
    setUp = ai_fixtures.PageAITests.setUp
    saved = ai_fixtures.PageAITests.saved
    task = ai_fixtures.PageAITests.task
    add_video = slot_fixtures.FixedSlotAITests.add_video
    start = auto_fixtures.AutoControllerTests.start
    cycle = auto_fixtures.AutoControllerTests.cycle
    schedules = auto_fixtures.AutoControllerTests.schedules
    runs = auto_fixtures.AutoControllerTests.runs

    def add_videos(self, numbers, length=0):
        keys = [self.add_video(number) for number in numbers]
        if length:
            path = self.root/'campaigns'/self.campaign/'campaign.json'
            data = read_json(path)
            for item in data['items']:
                if item['number'] in numbers:
                    subtitles = item['outputs']['subtitles']
                    text = ' '.join(f'Cảnh {item["number"]} đoạn {i}.' for i in range(length//14))
                    with open(subtitles, 'w', encoding='utf-8') as stream:
                        stream.write('1\n00:00:00,000 --> 00:10:00,000\n'+text+'\n')
                    atomic_json(self.root/'campaigns'/self.campaign/'jobs'/f'{item["number"]:04}'/'state.json',
                        dict(rendered=dict(outputs=item['outputs'], hashes={k: hash_file(v) for k, v in item['outputs'].items()})))
        return keys

    def key(self, number):
        return f'{self.campaign}:{number}'

    def prompts(self):
        return [call.args[0] for call in self.invoke.call_args_list]

    def sent(self):
        """Per AI call, the video numbers the AI was given."""
        return [[int(v['key'].split(':')[1]) for v in payload(prompt)['videos']] for prompt in self.prompts()]

    def scheduled(self):
        return [int(row['source_key'].split(':')[1]) for row in self.schedules()]

    def limit_for(self, count):
        """A MAX_CONTEXT that holds `count` videos of the auto turn that is about to run, and not one more."""
        policy = self.store.policy(self.account, self.page)
        task = dict(policy, id='x', clock=time.time(), plan_uuid=str(uuid.uuid4()), auto=True)
        context = self.store.context(task, 'Chiến lược hữu ích')
        sizes = [len(page_ai._prompt_text(task, dict(context, videos=context['videos'][:n],
                                                    required_slots=context['required_slots'][:n]))) for n in (count, count+1)]
        return sum(sizes)//2

    def auto_on(self):
        return self.store.policy(self.account, self.page)['config']['auto_campaign']


class TurnTests(ManyVideos):
    def test_the_owners_case_35_long_videos_no_longer_stop_the_turn(self):
        self.start(videos_per_day=3)
        self.add_videos(range(2, 61), length=4000)
        with patch.object(page_ai, 'MAX_CONTEXT', 30000):  # 45.000 on the real Page, whose past posts and schedules fill the rest.
            self.cycle()
        self.assertEqual(self.runs()[0]['state'], 'armed')
        self.assertLessEqual(len(self.prompts()[0]), 30000)
        count = len(self.sent()[0])
        self.assertGreater(count, 15)
        self.assertLess(count, 35)
        self.assertEqual(self.sent()[0], list(range(1, count+1)))
        self.assertEqual(self.scheduled(), list(range(1, count+1)))
        self.assertIs(self.auto_on(), True)

    def test_turn_after_turn_until_every_video_is_scheduled_once_then_no_more_ai(self):
        self.start(videos_per_day=2)
        self.add_videos(range(2, 8), length=900)
        with patch.object(page_ai, 'MAX_CONTEXT', self.limit_for(3)):
            for _ in range(6):
                self.cycle()
        calls = self.sent()
        self.assertEqual(calls[0], [1, 2, 3])
        self.assertEqual([n for call in calls for n in call], [1, 2, 3, 4, 5, 6, 7])  # Each video exactly once, in the sources' order.
        self.assertEqual(self.scheduled(), [1, 2, 3, 4, 5, 6, 7])  # ... and posted in that order.
        self.assertEqual({row['state'] for row in self.schedules()}, {'armed'})
        self.assertEqual(len({row['due_at'] for row in self.schedules()}), 7)
        before = self.invoke.call_count
        self.cycle()
        self.assertEqual(self.invoke.call_count, before)  # Nothing left: the AI is not called again.
        self.assertIs(self.auto_on(), True)

    def test_the_35_videos_of_one_turn_are_followed_by_the_others(self):
        self.start(videos_per_day=20)
        self.add_videos(range(2, 41))
        self.cycle()
        self.assertEqual(len(self.schedules()), 35)
        self.assertIn('Còn 5 video; Tèo tự xếp tiếp sau khoảng 5 phút.', self.runs()[0]['message'])
        self.cycle()
        self.assertEqual(sorted(self.scheduled()), list(range(1, 41)))
        self.assertNotIn('Còn ', self.runs()[0]['message'])
        self.cycle()
        self.assertEqual(self.invoke.call_count, 2)

    def test_the_times_are_cut_with_the_videos_and_the_next_turn_takes_the_following_ones(self):
        self.start(videos_per_day=1)
        self.add_videos(range(2, 5), length=900)
        with patch.object(page_ai, 'MAX_CONTEXT', self.limit_for(2)):
            self.cycle()
            first = payload(self.prompts()[0])
            self.assertEqual((len(first['videos']), len(first['required_slots'])), (2, 2))
            self.cycle()
        second = payload(self.prompts()[1])
        self.assertEqual(len(second['videos']), len(second['required_slots']))
        self.assertGreater(min(second['required_slots']), max(first['required_slots']))
        days = [row['due_at'] for row in self.schedules()]
        self.assertEqual([round((b-a)/86400) for a, b in zip(days, days[1:])], [1]*(len(days)-1))  # One a day, no day skipped.

    def test_the_history_says_how_many_were_sent(self):
        self.start()
        self.add_videos(range(2, 5), length=900)
        with patch.object(page_ai, 'MAX_CONTEXT', self.limit_for(2)):
            self.cycle()
        rows = [row for row in self.store.history(self.account, self.page) if row['action'] == 'Chia nhỏ lượt AI']
        self.assertEqual(len(rows), 1)
        self.assertIn('gửi 2 video', rows[0]['detail'])

    def test_a_few_videos_are_sent_exactly_as_before(self):
        self.start()
        self.add_videos(range(2, 5))
        self.cycle()
        self.assertEqual(self.sent(), [[1, 2, 3, 4]])
        self.assertNotIn('Còn ', self.runs()[0]['message'])
        self.assertFalse([row for row in self.store.history(self.account, self.page) if row['action'] == 'Chia nhỏ lượt AI'])

    def test_a_video_that_finishes_while_the_ai_writes_gets_its_own_turn(self):
        self.start()
        def slow(prompt, schema, **options):
            if self.invoke.call_count == 1:
                self.add_video(2)
            return auto_fixtures.fake_ai(prompt, schema, **options)
        self.invoke.side_effect = slow
        self.cycle()
        self.assertEqual(self.scheduled(), [1])
        self.cycle()
        self.assertEqual(self.sent(), [[1], [2]])
        self.assertEqual(sorted(self.scheduled()), [1, 2])
        self.cycle()
        self.assertEqual(self.invoke.call_count, 2)


class NoEndlessCallsTests(ManyVideos):
    def empty(self, prompt, schema, **options):
        answer, usage = auto_fixtures.fake_ai(prompt, schema, **options)
        answer['plan']['items'] = []
        return answer, usage

    def test_an_ai_that_schedules_nothing_is_not_asked_again_for_the_same_videos(self):
        self.start()
        self.add_videos(range(2, 7), length=900)
        self.invoke.side_effect = self.empty
        with patch.object(page_ai, 'MAX_CONTEXT', self.limit_for(3)):
            for _ in range(3):
                self.cycle()
        self.assertEqual(self.invoke.call_count, 1)
        self.assertEqual(self.schedules(), [])

    def test_after_such_a_turn_only_a_new_video_calls_the_ai(self):
        self.start()
        self.invoke.side_effect = self.empty
        self.cycle()
        self.cycle()
        self.assertEqual(self.invoke.call_count, 1)
        self.add_video(2)
        self.cycle()
        self.assertEqual(self.invoke.call_count, 2)

    def test_an_ai_that_schedules_one_video_a_turn_ends_with_the_videos(self):
        self.start(videos_per_day=5)
        self.add_videos(range(2, 41))
        def one(prompt, schema, **options):
            answer, usage = auto_fixtures.fake_ai(prompt, schema, **options)
            answer['plan']['items'] = answer['plan']['items'][:1]
            return answer, usage
        self.invoke.side_effect = one
        for _ in range(8):
            self.cycle()
        # 40 videos, 35 a turn: after five turns the rest fits in one, its skipped videos are "handled" and the calls stop.
        self.assertEqual(self.invoke.call_count, 6)
        self.assertEqual(len(self.schedules()), 6)

    def test_an_ai_error_in_a_later_turn_stops_the_auto_mode_and_keeps_what_is_scheduled(self):
        self.start()
        self.add_videos(range(2, 7), length=900)
        with patch.object(page_ai, 'MAX_CONTEXT', self.limit_for(3)):
            self.cycle()
            self.invoke.side_effect = RuntimeError('hết hạn mức Codex')
            self.cycle()
            self.cycle()
        self.assertEqual(self.invoke.call_count, 2)
        self.assertEqual(self.scheduled(), [1, 2, 3])
        self.assertIs(self.auto_on(), False)

    def test_a_request_too_long_even_for_one_video_still_stops_before_the_ai(self):
        self.start()
        self.add_videos(range(2, 4))
        with patch.object(page_ai, 'MAX_CONTEXT', 1000):
            self.cycle()
        self.assertEqual(self.invoke.call_count, 0)
        self.assertEqual(self.runs()[0]['state'], 'needs_attention')
        self.assertIn('rút gọn mục tiêu, ghi chú hoặc caption mẫu', self.runs()[0]['message'])
        self.assertIs(self.auto_on(), False)


class FitTests(ManyVideos):
    def test_a_request_that_fits_is_not_touched(self):
        task = self.task()
        context = self.store.context(task, '')
        self.assertIs(fit_videos(task, context), context)

    def test_the_scheduled_ai_is_cut_too_and_keeps_its_own_times(self):
        task = slot_fixtures.FixedSlotAITests.slot_task(self)
        self.add_videos(range(2, 7), length=900)
        context = self.store.context(task, '')
        full = len(make_prompt(task, context))
        with patch.object(page_ai, 'MAX_CONTEXT', full-100):
            fitted = fit_videos(task, context)
            self.assertLessEqual(len(make_prompt(task, fitted)), full-100)
        self.assertEqual(fitted['videos'], context['videos'][:len(context['videos'])-1])
        self.assertEqual(fitted['required_slots'], context['required_slots'])
        self.assertEqual(len(context['videos']), 6)  # The full list itself is not changed.

    def test_no_video_and_too_long_is_told(self):
        task = self.task()
        context = dict(self.store.context(task, ''), videos=[])
        with patch.object(page_ai, 'MAX_CONTEXT', 1000):
            self.assertIs(fit_videos(task, context), context)
            with self.assertRaisesRegex(ValueError, 'vượt giới hạn'):
                make_prompt(task, context)


if __name__ == '__main__':
    unittest.main()
