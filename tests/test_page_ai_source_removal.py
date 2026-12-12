"""11/12/2026 (owner): "Bỏ nguồn" in a Page's AI settings takes that campaign's never-sent schedules off this Page; adding the
source again gives the videos back to the AI; a video ever sent never comes back. Disposable stores and synthetic files only: no
browser, no AI, no Facebook."""
from datetime import datetime, timedelta
import json
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import test_page_ai as ai_fixtures
from tests.test_page_ai_hidden import texts
from teodub import page_ai_source_removal as removal
from teodub import page_schedule_facebook as facebook
from teodub.common import atomic_json, hash_file
from teodub.facebook_accounts import FacebookAccounts
from teodub.page_ai_ui import PageAIPanel
from teodub.page_schedule import LOCAL_TIME, campaign_video_source, display_time

FRUIT, FOOD = 'f'*32, 'e'*32
TIMES = ['06:00', '11:00', '17:20']


def day(n, hhmm):
    base = datetime.now(LOCAL_TIME).replace(hour=0, minute=0, second=0, microsecond=0)+timedelta(days=n)
    hour, minute = map(int, hhmm.split(':'))
    return base.replace(hour=hour, minute=minute).timestamp()


def make_campaign(root, campaign_id, name, count):
    root = root.resolve()
    folder = root/'campaigns'/campaign_id
    output_dir = root/'outputs'/campaign_id
    output_dir.mkdir(parents=True, exist_ok=True)
    items = []
    for number in range(1, count+1):
        job = folder/'jobs'/f'{number:04}'
        video = output_dir/f'Video {number}.mp4'
        video.write_bytes(b'synthetic '+campaign_id.encode()+b' '+str(number).encode())
        subtitles = output_dir/f'Video {number}.srt'
        subtitles.write_text('1\n00:00:00,000 --> 00:00:02,000\nCâu thoại thử.\n', encoding='utf-8')
        outputs = dict(video=str(video), subtitles=str(subtitles))
        atomic_json(job/'state.json', dict(rendered=dict(outputs=outputs, hashes={k: hash_file(v) for k, v in outputs.items()})))
        items.append(dict(number=number, status='completed', job=str(job), outputs=outputs, title=f'Video {number}'))
    atomic_json(folder/'campaign.json', dict(id=campaign_id, name=name, output_dir=str(output_dir), items=items))
    return folder


class Fixture(unittest.TestCase):
    def setUp(self):
        ai_fixtures.PageAITests.setUp(self)
        self.root = self.root.resolve()
        self.folders = {FRUIT: make_campaign(self.root, FRUIT, 'video-trái-cây', 12),
                        FOOD: make_campaign(self.root, FOOD, 'món-ăn-ngon', 12)}
        self.numbers = {FRUIT: iter(range(1, 13)), FOOD: iter(range(1, 13))}
        self.schedules = self.scheduler.store
        self.store.save(self.account, self.page, dict(
            campaigns=[FRUIT, FOOD], model='gpt-5.6-luna', effort='low', days=7, videos_per_day=3, texts_per_week=0,
            interval_days=7, goal='Nội dung hữu ích', auto_publish=True, auto_campaign=True, slot_times=TIMES),
            time.time()+30, False)

    def add(self, campaign, due, *, page=None, arm=True):
        source = campaign_video_source(self.root, self.folders[campaign], next(self.numbers[campaign]))
        row = self.schedules.create(self.account, page or self.page, source, 'Caption riêng', '#tag', due)
        if arm:
            self.scheduler.start(row['id'])
        return self.schedules.get(row['id'])

    def fill(self, campaign, days):
        return [self.add(campaign, day(n, text)) for n in days for text in TIMES]

    def rows(self):
        return {row['id']: row for row in self.schedules.list()}


class SelectionTests(Fixture):
    def test_plain_rules(self):
        self.assertEqual(removal.removed_campaigns(['a', 'b', 'c', 'a'], ['b']), ['a', 'c'])
        self.assertEqual(removal.removed_campaigns([], ['b']), [])
        self.assertEqual(removal.campaign_of(dict(source=dict(kind='text', key='x:1'))), '')
        self.assertEqual(removal.campaign_of(dict(source=dict(kind='video', key=FRUIT+':3'))), FRUIT)
        row = dict(state='armed', source=dict(kind='video', key=FRUIT+':3'), source_key=FRUIT+':3')
        self.assertTrue(removal.never_sent(row))
        for change in (dict(attempted_at='x'), dict(request_id='r'), dict(phase='prepare'), dict(finished_at='y'),
                       dict(state='submitted'), dict(state='published'), dict(state='preparing'), dict(state='removed'),
                       dict(source_key='removed:abc')):
            with self.subTest(change=change):
                self.assertFalse(removal.never_sent(dict(row, **change)))
        # Moving up follows "Xếp lại theo giờ của Page": a check made before Chrome (phase 'validate') may still move.
        self.assertTrue(removal.movable(row))
        self.assertTrue(removal.movable(dict(row, phase='validate')))
        self.assertFalse(removal.never_sent(dict(row, phase='validate')))
        for change in (dict(phase='prepare'), dict(attempted_at='x'), dict(request_id='r'), dict(finished_at='y'),
                       dict(state='paused'), dict(state='scheduled'), dict(source_key='removed:abc')):
            with self.subTest(change=change):
                self.assertFalse(removal.movable(dict(row, **change)))

    def test_only_never_sent_video_schedules_of_the_removed_campaign_on_this_page_are_picked(self):
        armed = [self.add(FRUIT, day(1, '06:00')), self.add(FRUIT, day(1, '11:00'))]
        saved = self.add(FRUIT, day(1, '17:20'), arm=False)
        paused = self.add(FRUIT, day(2, '06:00'), arm=False)
        self.schedules.update(paused['id'], state='paused')
        late = self.add(FRUIT, day(2, '11:00'), arm=False)
        late = self.schedules.update(late['id'], state='needs_attention', due_at=time.time()-3600)
        tried = self.add(FRUIT, day(2, '17:20'), arm=False)
        self.schedules.update(tried['id'], state='needs_attention', attempted_at='2026-12-01T10:00:00+07:00', phase='prepare')
        sent = self.add(FRUIT, day(3, '06:00'), arm=False)
        self.schedules.update(sent['id'], state='submitted', attempted_at='a', phase='verify', finished_at='b')
        posted = self.add(FRUIT, day(3, '11:00'), arm=False)
        self.schedules.update(posted['id'], state='published', attempted_at='a', finished_at='b')
        other_campaign = self.add(FOOD, day(4, '06:00'))
        other_page = FacebookAccounts(self.root).save_page(self.account, 'Other Page', 'facebook.com/profile.php?id=200', '200')['id']
        elsewhere = self.add(FRUIT, day(4, '11:00'), page=other_page)

        found = removal.plan(self.scheduler, self.account, self.page, [FRUIT], {FRUIT: 'video-trái-cây'})
        expected = {row['id'] for row in armed+[saved, paused, late]}
        self.assertEqual({value['id'] for value in found['previews']}, expected)
        [group] = found['campaigns']
        self.assertEqual((group['name'], group['hide'], group['kept'], group['facebook']), ('video-trái-cây', 5, 3, 0))
        self.assertEqual((group['first'], group['last']), (late['due_at'], paused['due_at']))
        self.assertNotIn(other_campaign['id'], expected)
        self.assertNotIn(elsewhere['id'], expected)

    def test_a_post_facebook_holds_is_counted_and_never_picked(self):
        held = self.add(FRUIT, day(1, '06:00'), arm=False)
        self.schedules.update(held['id'], state='submitted', attempted_at='a', phase='publish', finished_at='b')
        facebook.save(self.schedules, dict(pages={}, rows={held['id']: dict(at=day(1, '06:00'), account_id=self.account,
                                                                             page_key=self.page, check='seen')}))
        self.add(FRUIT, day(1, '11:00'))
        found = removal.plan(self.scheduler, self.account, self.page, [FRUIT])
        [group] = found['campaigns']
        self.assertEqual((group['hide'], group['kept'], group['facebook']), (1, 0, 1))
        self.assertNotIn(held['id'], {value['id'] for value in found['previews']})
        self.assertIn('ĐÃ HẸN TRÊN FACEBOOK', removal.describe(found, 'Page'))

    def test_a_draft_touched_from_a_page_window_is_kept(self):
        touched = self.add(FRUIT, day(1, '06:00'))
        with self.schedules.activity.database() as conn:
            conn.execute('UPDATE posts SET browser_review=? WHERE id=?', (json.dumps(dict(seen=True)), touched['post_id']))
        found = removal.plan(self.scheduler, self.account, self.page, [FRUIT])
        self.assertEqual(found['previews'], [])
        self.assertEqual((found['campaigns'][0]['hide'], found['campaigns'][0]['kept']), (0, 1))

    def test_a_row_being_sent_to_facebook_is_left_alone(self):
        row = self.add(FRUIT, day(1, '06:00'))
        self.scheduler.fb_runs[row['id']] = day(1, '06:00')
        self.assertEqual(removal.plan(self.scheduler, self.account, self.page, [FRUIT])['previews'], [])


class ApplyTests(Fixture):
    def test_the_schedules_leave_the_list_like_xoa_video_and_everything_else_stays_as_it_was(self):
        fruit = self.fill(FRUIT, [1, 2])
        posted = self.add(FRUIT, day(3, '06:00'), arm=False)
        self.schedules.update(posted['id'], state='submitted', attempted_at='a', phase='verify', finished_at='b')
        food = self.fill(FOOD, [4])
        before = self.rows()
        result = removal.apply(self.scheduler, self.account, self.page, [FRUIT])
        self.assertEqual(sorted(result['removed']), sorted(row['id'] for row in fruit))
        self.assertEqual(result['skipped'], {})
        after = self.rows()
        for row in fruit:
            self.assertEqual(after[row['id']]['state'], 'removed')
            self.assertEqual(after[row['id']]['source_key'], 'removed:'+row['id'])
            self.assertEqual((after[row['id']]['body'], after[row['id']]['due_at']), (row['body'], row['due_at']))
            [record] = self.schedules.removal_history(row['id'])
            self.assertTrue(record['source_released'])
            self.assertNotIn(row['id'], self.scheduler.active)
        for ident in [posted['id']]+[row['id'] for row in food]:
            self.assertEqual(after[ident], before[ident])
        self.assertEqual({row['id'] for row in food} <= self.scheduler.active, True)
        self.assertIn('Đã ẩn 6 lịch chưa đăng', removal.summary(result))

    def test_the_videos_go_back_to_the_ai_when_the_source_is_added_again_but_a_sent_one_never(self):
        fruit = self.fill(FRUIT, [1])
        posted = self.add(FRUIT, day(2, '06:00'), arm=False)
        self.schedules.update(posted['id'], state='published', attempted_at='a', finished_at='b')
        config = dict(campaigns=[FRUIT])
        free = {FRUIT+':'+str(number) for number in range(5, 13)}  # Never scheduled on this Page at all.
        self.assertEqual(set(self.store.auto_ready(self.account, self.page, config)), free)
        removal.apply(self.scheduler, self.account, self.page, [FRUIT])
        back = set(self.store.auto_ready(self.account, self.page, config))
        self.assertEqual(back, free | {row['source']['key'] for row in fruit})
        self.assertNotIn(posted['source']['key'], back)

    def test_a_schedule_that_started_meanwhile_is_not_taken_off(self):
        first, second = self.add(FRUIT, day(1, '06:00')), self.add(FRUIT, day(1, '11:00'))
        removal.plan(self.scheduler, self.account, self.page, [FRUIT])  # What the owner saw.
        self.schedules.update(first['id'], state='preparing', attempted_at='a', phase='prepare')
        result = removal.apply(self.scheduler, self.account, self.page, [FRUIT])
        self.assertEqual(result['removed'], [second['id']])
        self.assertEqual(self.schedules.get(first['id'])['state'], 'preparing')

    def test_a_refusal_for_one_schedule_does_not_stop_the_others(self):
        first, second = self.add(FRUIT, day(1, '06:00')), self.add(FRUIT, day(1, '11:00'))
        self.owner.sessions[self.account] = type('Session', (), dict(post_actions={'x': dict(state='running', post_id=first['post_id'])}))()
        result = removal.apply(self.scheduler, self.account, self.page, [FRUIT])
        self.assertEqual(result['removed'], [second['id']])
        self.assertIn(first['id'], result['skipped'])
        self.assertEqual(self.schedules.get(first['id'])['state'], 'armed')
        self.assertIn('Giữ lại 1 lịch', removal.summary(result))


class PullTests(Fixture):
    def test_the_other_posts_move_up_in_order_onto_the_page_times_and_are_armed_again(self):
        self.fill(FRUIT, [1, 2])
        food = self.fill(FOOD, [3, 4])
        food[-1] = self.schedules.update(food[-1]['id'], phase='validate')  # Checked once before Chrome, then armed again.
        found = removal.plan(self.scheduler, self.account, self.page, [FRUIT])
        expected = [day(n, text) for n in (1, 2) for text in TIMES]
        self.assertEqual([(entry['id'], entry['new']) for entry in found['pull']['entries']],
                         list(zip([row['id'] for row in food], expected)))
        self.assertEqual(removal.pull_text(found['pull']),
                         f'6 bài, giờ mới từ {display_time(expected[0])} đến {display_time(expected[-1])} (UTC+7).')
        result = removal.apply(self.scheduler, self.account, self.page, [FRUIT], pull=found['pull'])
        self.assertEqual(sorted(result['pull']['moved']), sorted(row['id'] for row in food))
        self.assertEqual(result['pull']['not_armed'], [])
        for row, stamp in zip(food, expected):
            now = self.schedules.get(row['id'])
            self.assertEqual((now['state'], now['due_at'], now['body'], now['source']), ('armed', stamp, row['body'], row['source']))
            self.assertIn(row['id'], self.scheduler.active)
        self.assertIn('Đã kéo 6 bài', removal.summary(result))

    def test_nothing_moves_when_the_schedule_changed_since_the_question(self):
        self.fill(FRUIT, [1])
        food = self.fill(FOOD, [2])
        found = removal.plan(self.scheduler, self.account, self.page, [FRUIT])
        late = self.add(FOOD, day(3, '06:00'))  # A new post after the question.
        result = removal.apply(self.scheduler, self.account, self.page, [FRUIT], pull=found['pull'])
        self.assertEqual(result['pull']['moved'], [])
        self.assertEqual(result['pull']['message'], removal.CHANGED)
        for row in food+[late]:
            now = self.schedules.get(row['id'])
            self.assertEqual((now['state'], now['due_at']), ('armed', row['due_at']))
            self.assertIn(row['id'], self.scheduler.active)

    def test_a_failed_move_arms_every_paused_post_again_at_its_old_time(self):
        self.fill(FRUIT, [1])
        food = self.fill(FOOD, [2])
        found = removal.plan(self.scheduler, self.account, self.page, [FRUIT])
        with patch('teodub.page_ai_source_removal.apply_plan', side_effect=ValueError('Lỗi thử.')):
            result = removal.apply(self.scheduler, self.account, self.page, [FRUIT], pull=found['pull'])
        self.assertIn('Chưa dời bài nào: Lỗi thử.', result['pull']['message'])
        self.assertEqual(result['pull']['not_armed'], [])
        for row in food:
            now = self.schedules.get(row['id'])
            self.assertEqual((now['state'], now['due_at']), ('armed', row['due_at']))

    def test_unsaved_and_paused_posts_and_posts_before_the_gap_keep_their_time(self):
        before = self.add(FOOD, day(1, '06:00'))
        self.add(FRUIT, day(1, '11:00'))
        self.add(FRUIT, day(1, '17:20'))
        saved = self.add(FOOD, day(2, '06:00'), arm=False)
        paused = self.add(FOOD, day(2, '11:00'), arm=False)
        self.schedules.update(paused['id'], state='paused')
        mover = self.add(FOOD, day(2, '17:20'))
        found = removal.plan(self.scheduler, self.account, self.page, [FRUIT])
        self.assertEqual([(entry['id'], entry['new']) for entry in found['pull']['entries']], [(mover['id'], day(1, '11:00'))])
        self.assertNotIn(before['id'], [entry['id'] for entry in found['pull']['entries']])

    def test_a_post_at_a_time_of_its_own_never_goes_later_and_one_already_in_place_is_left_alone(self):
        rows = [dict(id='h', state='armed', due_at=day(1, '05:00'), source=dict(kind='video', key=FRUIT+':1', path='p'),
                     source_key=FRUIT+':1'),
                dict(id='p', state='paused', due_at=day(1, '06:00'), source=dict(kind='video', key=FOOD+':1', path='p'),
                     source_key=FOOD+':1'),
                dict(id='own', state='armed', due_at=day(1, '06:10'), source=dict(kind='video', key=FOOD+':2', path='p'),
                     source_key=FOOD+':2'),
                dict(id='next', state='armed', due_at=day(2, '06:00'), source=dict(kind='video', key=FOOD+':3', path='p'),
                     source_key=FOOD+':3')]
        with patch('teodub.page_ai_source_removal.page_times', return_value=['06:00', '17:00']):
            pull = removal.pull_plan(self.scheduler, self.account, self.page, rows, {'h'}, time.time())
        self.assertEqual([(entry['id'], entry['new']) for entry in pull['entries']], [('next', day(1, '17:00'))])

    def test_no_pull_while_facebook_schedule_is_on_or_without_page_times(self):
        self.fill(FRUIT, [1])
        self.fill(FOOD, [2])
        with patch('teodub.page_ai_source_removal.page_times', return_value=[]):
            self.assertIsNone(removal.plan(self.scheduler, self.account, self.page, [FRUIT])['pull'])
        facebook.save(self.schedules, dict(pages={facebook.key(self.account, self.page): dict(enabled=True, days=2)}, rows={}))
        self.assertIsNone(removal.plan(self.scheduler, self.account, self.page, [FRUIT])['pull'])
        self.assertEqual(removal.pull_text(None), '')


class PanelTests(Fixture):
    def setUp(self):
        super().setUp()
        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'Tk unavailable: {exc}')
        self.window.withdraw()
        self.addCleanup(self.window.destroy)
        self.manager = SimpleNamespace(owner=self.owner, account_id=self.account, page_key=self.page)
        self.fruit = self.fill(FRUIT, [1, 2])
        self.food = self.fill(FOOD, [3, 4])
        self.panel = PageAIPanel(ttk.Notebook(self.window), self.manager, history_parent=ttk.Frame(self.window))

    def campaigns(self):
        return self.store.policy(self.account, self.page)['config']['campaigns']

    def states(self, rows):
        return [(self.schedules.get(row['id'])['state'], self.schedules.get(row['id'])['due_at']) for row in rows]

    def test_a_save_that_removes_no_source_asks_nothing(self):
        with patch.object(PageAIPanel, 'source_removal_dialog', side_effect=AssertionError('asked')):
            self.panel.save()
        self.assertIn('Đã lưu thiết lập', self.panel.status.get())
        self.assertEqual(self.campaigns(), [FRUIT, FOOD])

    def test_a_removed_source_without_unsent_schedules_asks_nothing(self):
        for row in self.fruit:
            self.schedules.update(row['id'], state='published', attempted_at='a', finished_at='b')
        self.panel.set_sources([FOOD])
        with patch.object(PageAIPanel, 'source_removal_dialog', side_effect=AssertionError('asked')):
            self.panel.save()
        self.assertEqual(self.campaigns(), [FOOD])

    def test_huy_saves_nothing(self):
        before = self.rows()
        self.panel.set_sources([FOOD])
        with patch.object(PageAIPanel, 'source_removal_dialog', return_value=(None, True)):
            self.panel.save()
        self.assertEqual(self.campaigns(), [FRUIT, FOOD])
        self.assertEqual(self.rows(), before)
        self.assertIn('Chưa lưu: bạn đã bấm Hủy', self.panel.status.get())

    def test_khong_only_removes_the_source_as_before(self):
        before = self.rows()
        self.panel.set_sources([FOOD])
        with patch.object(PageAIPanel, 'source_removal_dialog', return_value=('keep', True)):
            self.panel.save()
        self.assertEqual(self.campaigns(), [FOOD])
        self.assertEqual(self.rows(), before)

    def test_co_saves_then_hides_moves_up_and_writes_the_history(self):
        self.panel.set_sources([FOOD])
        with patch.object(PageAIPanel, 'source_removal_dialog', return_value=('hide', True)):
            self.panel.save()
        self.assertEqual(self.campaigns(), [FOOD])
        self.assertEqual([state for state, _ in self.states(self.fruit)], ['removed']*6)
        self.assertEqual(self.states(self.food), [('armed', day(n, text)) for n in (1, 2) for text in TIMES])
        status = self.panel.status.get()
        self.assertIn('Đã ẩn 6 lịch chưa đăng', status)
        self.assertIn('Đã kéo 6 bài', status)
        entry = self.store.history(self.account, self.page)[0]
        self.assertEqual(entry['action'], 'Bỏ nguồn · ẩn lịch chưa đăng')
        self.assertEqual(sorted(json.loads(entry['detail'])['removed']), sorted(row['id'] for row in self.fruit))

    def test_co_without_the_tick_keeps_the_other_times(self):
        self.panel.set_sources([FOOD])
        with patch.object(PageAIPanel, 'source_removal_dialog', return_value=('hide', False)):
            self.panel.save()
        self.assertEqual(self.states(self.food), [('armed', row['due_at']) for row in self.food])
        self.assertNotIn('Đã kéo', self.panel.status.get())

    def test_a_save_that_fails_hides_nothing(self):
        before = self.rows()
        self.panel.set_sources([FOOD])
        with patch.object(PageAIPanel, 'source_removal_dialog', return_value=('hide', True)), \
                patch('teodub.page_ai.PageAIStore.save', side_effect=ValueError('Cấu hình thử sai.')):
            self.panel.save()
        self.assertEqual(self.rows(), before)
        self.assertIn('Chưa lưu: Cấu hình thử sai.', self.panel.status.get())

    def test_while_teo_restarts_nothing_is_saved_or_hidden(self):
        before = self.rows()
        self.owner.studio.restart_draining = True
        self.panel.set_sources([FOOD])
        with patch.object(PageAIPanel, 'source_removal_dialog', side_effect=AssertionError('asked')):
            self.panel.save()
        self.assertEqual((self.campaigns(), self.rows()), ([FRUIT, FOOD], before))
        self.assertIn('đang đóng hoặc khởi động lại', self.panel.status.get())

    def test_saving_is_locked_while_the_question_is_open_and_a_restart_meanwhile_saves_nothing(self):
        before = self.rows()
        self.panel.set_sources([FOOD])

        def answer(found):
            self.assertEqual(str(self.panel.save_button.cget('state')), 'disabled')
            self.owner.studio.restart_draining = True  # Tèo began a safe restart while the question was open.
            return 'hide', True
        with patch.object(PageAIPanel, 'source_removal_dialog', side_effect=answer):
            self.panel.save()
        self.assertEqual(str(self.panel.save_button.cget('state')), 'normal')
        self.assertEqual((self.campaigns(), self.rows()), ([FRUIT, FOOD], before))
        self.assertIn('đang đóng hoặc khởi động lại', self.panel.status.get())

    def test_the_question_shows_the_counts_and_three_answers_with_the_tick_on(self):
        found = removal.plan(self.scheduler, self.account, self.page, [FRUIT], {FRUIT: 'video-trái-cây'})
        window, answer = self.panel.build_source_removal_dialog(found)
        shown = texts(window)
        self.assertIn(removal.describe(found, 'Synthetic Page'), shown)
        self.assertIn('ẩn 6 lịch chưa đăng', removal.describe(found, 'Synthetic Page'))
        self.assertTrue({removal.PULL_LABEL, 'Có, ẩn lịch', 'Không, chỉ bỏ nguồn', 'Hủy'} <= shown)
        buttons = {}
        stack = [window]
        while stack:
            item = stack.pop()
            stack.extend(item.winfo_children())
            if isinstance(item, ttk.Button):
                buttons[item.cget('text')] = item
        buttons['Có, ẩn lịch'].invoke()
        self.assertEqual(answer, dict(choice='hide', pull=True))
        self.assertFalse(window.winfo_exists())
        window, answer = self.panel.build_source_removal_dialog(found)
        window.destroy()  # Closing the window is the same as Hủy.
        self.assertEqual(answer['choice'], None)


if __name__ == '__main__':
    unittest.main()
