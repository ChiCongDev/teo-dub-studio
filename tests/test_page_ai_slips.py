"""09/12/2026 (owner): in auto mode an AI slip in one post leaves out that post only. The right ones are scheduled, the left-out video
goes to the next turn. Before, one slip refused the whole turn and switched the auto mode off.

Real local stores and a real schedule controller; the AI is a synthetic function that reads the prompt. No inference, browser or
Facebook action."""
import unittest
import uuid

from teodub import page_ai
from tests import test_page_ai_auto as auto_fixtures
from tests import test_page_ai_slots as slot_fixtures
from tests import test_page_ai_turns as turn_fixtures


class SlipCase(turn_fixtures.ManyVideos):
    def begin(self, count=5):
        self.start(videos_per_day=2)
        self.add_videos(range(2, count+1))

    def slip(self, change, *, calls=(1,)):
        """The synthetic AI; `change(plan)` spoils its answer in these calls."""
        def invoke(prompt, schema, **options):
            answer, usage = auto_fixtures.fake_ai(prompt, schema, **options)
            if calls is None or self.invoke.call_count in calls:
                change(answer['plan'])
            return answer, usage
        self.invoke.side_effect = invoke

    def rows(self, action):
        return [row['detail'] for row in self.store.history(self.account, self.page) if row['action'] == action]

    def check_all_once(self, count=5):
        self.assertEqual(sorted(self.scheduled()), list(range(1, count+1)))
        self.assertEqual({row['state'] for row in self.schedules()}, {'armed'})
        self.assertEqual(len({row['due_at'] for row in self.schedules()}), count)
        for row in self.schedules():  # Each video with its own caption.
            number = int(row['source_key'].split(':')[1])
            self.assertIn('Mẹo câu cá' if number == 1 else f'Video {number} ', row['body'])
        before = self.invoke.call_count
        self.cycle()
        self.assertEqual(self.invoke.call_count, before)
        self.assertIs(self.auto_on(), True)


class SlipTests(SlipCase):
    def test_the_owners_case_one_video_used_twice(self):
        self.begin()
        def twice(plan):  # Video 3 is forgotten; the last post is a second one of video 1.
            plan['items'][2], extra = plan['items'][3], dict(plan['items'][2])
            plan['items'][3] = plan['items'][4]
            plan['items'][4] = dict(extra, id='again', video_key=self.key(1), body='Caption thứ hai của video 1')
            slots = sorted(item['due_at'] for item in plan['items'])
            for item, slot in zip(plan['items'], slots):
                item['due_at'] = slot
        self.slip(twice)
        self.cycle()
        self.assertEqual(sorted(self.scheduled()), [2, 4, 5])  # Neither post of video 1: whose caption is right is not known.
        self.assertEqual(self.runs()[0]['state'], 'armed')
        self.assertIn('Còn 2 video; Tèo tự xếp tiếp', self.runs()[0]['message'])
        self.assertEqual(len(self.rows('Bỏ bài AI nhầm')), 1)
        self.assertIn('2 bài: Một video bị dùng hai lần', self.rows('Bỏ bài AI nhầm')[0])
        self.assertIs(self.auto_on(), True)
        self.cycle()
        self.assertEqual(self.sent()[1], [1, 3])
        self.check_all_once()

    def one_wrong(self, change):
        self.begin()
        self.slip(change)
        self.cycle()
        self.assertEqual(sorted(self.scheduled()), [1, 2, 4, 5])
        self.assertEqual(len(self.rows('Bỏ bài AI nhầm')), 1)
        self.cycle()
        self.assertEqual(self.sent()[1], [3])
        self.check_all_once()

    def test_a_wrong_time(self):
        self.one_wrong(lambda plan: plan['items'][2].update(due_at='2031-01-01T10:00:00+07:00'))

    def test_a_time_without_its_zone(self):
        self.one_wrong(lambda plan: plan['items'][2].update(due_at=plan['items'][2]['due_at'][:-6]))

    def test_a_video_code_without_its_number(self):  # As on 07/11.
        self.one_wrong(lambda plan: plan['items'][2].update(video_key=self.campaign))

    def test_a_video_that_was_not_offered(self):
        self.one_wrong(lambda plan: plan['items'][2].update(video_key=self.key(77)))

    def test_a_text_post(self):
        self.one_wrong(lambda plan: plan['items'][2].update(kind='text', video_key=''))

    def test_an_empty_caption(self):
        self.one_wrong(lambda plan: plan['items'][2].update(body='  '))

    def test_the_same_time_twice_keeps_the_first(self):
        self.one_wrong(lambda plan: plan['items'][2].update(due_at=plan['items'][1]['due_at']))

    def test_the_same_code_of_a_post_twice_keeps_the_first(self):
        self.one_wrong(lambda plan: plan['items'][2].update(id=plan['items'][1]['id']))

    def test_the_pages_fixed_caption_left_out_in_one_post(self):
        self.begin()
        self.scheduler.store.save_template(self.account, self.page, 'Mẫu cố định', '')
        def most(plan):
            for item in plan['items'][:4]:
                item['body'] += '\nMẫu cố định'
        self.slip(most)
        self.cycle()
        self.assertEqual(sorted(self.scheduled()), [1, 2, 3, 4])

    def test_a_forgotten_video_alone_is_not_a_slip(self):
        self.begin()
        self.slip(lambda plan: plan['items'].pop(2))
        self.cycle()
        self.assertEqual(sorted(self.scheduled()), [1, 2, 4, 5])
        self.assertEqual(self.rows('Bỏ bài AI nhầm'), [])
        self.cycle()
        self.assertEqual(self.invoke.call_count, 1)  # As before: it goes along with the next new video.

    def test_a_miscopied_plan_code_is_put_right(self):  # 27/11 and 01/12: two Pages stopped for this.
        self.begin()
        self.slip(lambda plan: plan.update(plan_id=plan['plan_id'][:11]+plan['plan_id'][12:]))
        self.cycle()
        self.check_all_once()


class NothingUsableTests(SlipCase):
    def wrong_time(self, plan):
        for item in plan['items']:
            item['due_at'] = '2031-01-01T10:00:00+07:00'

    def test_it_is_asked_again_and_the_next_answer_is_used(self):
        self.begin(1)
        self.slip(self.wrong_time)
        self.cycle()
        self.assertEqual(self.schedules(), [])
        self.assertEqual(self.runs()[0]['state'], 'waiting')
        self.assertIn('AI nhầm nên chưa xếp được bài nào', self.runs()[0]['message'])
        self.assertIn('đã nhầm 1/3 lượt', self.runs()[0]['message'])
        self.assertIs(self.auto_on(), True)
        self.cycle()
        self.check_all_once(1)

    def test_three_turns_in_a_row_stop_the_auto_mode(self):
        self.begin(2)
        self.slip(self.wrong_time, calls=None)
        for _ in range(5):
            self.cycle()
        self.assertEqual(self.invoke.call_count, 3)
        self.assertEqual(self.schedules(), [])
        self.assertIs(self.auto_on(), False)
        self.assertEqual(self.runs()[0]['state'], 'needs_attention')
        self.assertIn('AI nhầm 3 lượt liền', self.runs()[0]['message'])

    def test_a_good_turn_starts_the_count_again(self):
        self.begin(1)
        self.slip(self.wrong_time, calls=(1, 2, 4, 5))
        for _ in range(3):
            self.cycle()
        self.assertEqual(self.scheduled(), [1])
        self.add_video(2)
        for _ in range(3):
            self.cycle()
        self.assertEqual(self.invoke.call_count, 6)
        self.assertEqual(sorted(self.scheduled()), [1, 2])
        self.assertIs(self.auto_on(), True)

    def test_another_page_of_the_plan_is_never_used(self):
        self.begin(2)
        self.slip(lambda plan: plan.update(page_id='999'), calls=None)
        for _ in range(4):
            self.cycle()
        self.assertEqual(self.schedules(), [])
        self.assertEqual(self.invoke.call_count, 3)

    def test_an_ai_that_does_not_answer_still_stops_at_once(self):
        self.begin(2)
        self.invoke.side_effect = RuntimeError('hết hạn mức Codex')
        self.cycle()
        self.cycle()
        self.assertEqual(self.invoke.call_count, 1)
        self.assertIs(self.auto_on(), False)

    def test_an_answer_of_another_shape_is_a_slip_too(self):
        self.begin(2)
        for spoiled in (dict(analysis='x'), dict(analysis='x', plan=None), dict(analysis='x', plan=dict(items='?')), [],
                        dict(analysis='x', plan=dict(items=['?', 5, None, dict(video_key=['?'])]))):
            with self.subTest(str(spoiled)):
                task = dict(plan_uuid=str(uuid.uuid4()), account_id=self.account, page_key=self.page,
                            config=self.store.policy(self.account, self.page)['config'])
                with self.assertRaises(page_ai.AISlip):
                    self.store.usable_plan(task, spoiled, dict(videos=[]))


class ScheduledAIStaysStrictTests(turn_fixtures.ManyVideos):
    """The AI called at the owner's hour (not the auto mode) is as it was: one wrong post refuses the plan, the owner looks."""
    finish = auto_fixtures.ai_fixtures.PageAITests.finish
    answer = auto_fixtures.ai_fixtures.PageAITests.answer

    def test_one_video_twice(self):
        task = slot_fixtures.FixedSlotAITests.slot_task(self)
        context = self.store.context(task, '')
        answer = self.answer(task)
        answer['plan']['items'] = [dict(answer['plan']['items'][0], id=f'v{i}', due_at=slot) for i, slot in enumerate(context['required_slots'][:2])]
        run = self.finish(task, answer)
        self.assertEqual(run['state'], 'needs_attention')
        self.assertIn('hai lần', run['message'])
        self.assertEqual(self.schedules(), [])

    def test_a_miscopied_plan_code(self):
        task = self.task()
        answer = self.answer(task)
        answer['plan']['plan_id'] = answer['plan']['plan_id'][1:]
        self.assertEqual(self.finish(task, answer)['state'], 'needs_attention')
        self.assertEqual(self.invoke.call_count, 1)


if __name__ == '__main__':
    unittest.main()
