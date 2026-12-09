"""Owner request, 24–26/11/2026: "Hẹn giờ đăng trên Facebook" (page_schedule_facebook), without Chrome or Facebook.

What these tests cover:
- A block of N days (today counted) is laid out on the Page's current daily times, in the videos' order.
- A video not ready gives its time to the next ready one and moves to the first time after the block.
- Not enough videos: nothing is sent, the owner is told once, and Tèo looks again later.
- Later blocks go about an hour before their first post. The first block goes at once.
- Each video is sent through the usual steps with Facebook's time. The prepared preview must carry exactly that time.
- A sent video is recorded. 08/12/2026: "Đã hẹn trên Facebook" only once seen there (test_facebook_schedule_check).
- Tèo never posts on a minute Facebook already holds for the Page.
- One failure stops the block. Turning it off stops after the current video.
Local fixtures only (real campaigns and schedules in a temp folder)."""
from copy import deepcopy
from datetime import datetime, timedelta
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from teodub import page_schedule_facebook as fb
from teodub.facebook_ui import posts_today_text
from teodub.facebook_web_post import _shown_clock, _shown_date
from teodub.page_schedule import LOCAL_TIME, campaign_video_source
from tests.test_voice_gate import Gate

TIMES = ['11:00', '17:20']


class Base(Gate):
    def setUp(self):
        super().setUp()
        self.D = (datetime.now(LOCAL_TIME)+timedelta(days=2)).date()  # A day fully in the future.
        self.times = list(TIMES)
        self.enterContext(patch.object(fb, 'page_times', side_effect=lambda *_: list(self.times)))

    def ts(self, offset, text):
        return fb._at(self.D+timedelta(days=offset), text)

    def midnight(self, offset=0, minutes=0):
        return fb._at(self.D+timedelta(days=offset), '00:00')+minutes*60

    def on_slots(self, a, count, start=0):
        """`count` armed videos of link `a` on the daily times from day D on: Video 1 at D 11:00, Video 2 at D 17:20, …"""
        ids = []
        for index in range(count):
            stamp = self.ts((start+index)//len(TIMES), TIMES[(start+index) % len(TIMES)])
            source = campaign_video_source(self.root, a, index+1)
            ident = self.store.create(self.account, self.page, source, f'Caption {index+1}', '#tag', stamp)['id']
            self.controller.start(ident)
            ids.append(ident)
        return ids

    def settings(self, days=3, anchor=0):
        return dict(enabled=True, days=days, anchor=(self.D+timedelta(days=anchor)).isoformat())

    def plan(self, days=3, now=None, anchor=0):
        return fb.plan(self.store, self.account, self.page, self.settings(days, anchor), self.midnight() if now is None else now)


class ReaderTests(Base):
    def test_facebook_dates_and_times_are_read_in_english_and_vietnamese(self):
        self.assertEqual(str(_shown_date('Nov 26, 2026')), '2026-11-26')
        self.assertEqual(str(_shown_date('Friday, November 27, 2026\n27')), '2026-11-27')
        self.assertEqual(str(_shown_date('Thứ Sáu, 27 tháng 11 năm 2026')), '2026-11-27')
        self.assertEqual(str(_shown_date('27/11/2026')), '2026-11-27')
        self.assertIsNone(_shown_date('11:00 AM'))
        self.assertIsNone(_shown_date('Feb 30, 2027'))
        self.assertEqual(_shown_clock('11:00 AM'), (11, 0))
        self.assertEqual(_shown_clock('12:05 AM'), (0, 5))
        self.assertEqual(_shown_clock('5:20 PM'), (17, 20))
        self.assertEqual(_shown_clock('17:20'), (17, 20))
        self.assertEqual(_shown_clock('7:30 CH'), (19, 30))
        self.assertEqual(_shown_clock('Scheduling options Tomorrow at 11:00 AM'), (11, 0))
        self.assertIsNone(_shown_clock('Nov 26, 2026'))


class PlanTests(Base):
    def test_the_block_takes_its_times_in_the_videos_order_and_moves_nothing(self):
        a = self.finished(8)
        ids = self.on_slots(a, 8)
        result = self.plan()
        self.assertEqual((result['need'], result['have'], result['short']), (6, 8, 0))
        self.assertEqual([item[0] for item in result['batch']], ids[:6])
        self.assertEqual([item[1] for item in result['batch']],
                         [self.ts(d, t) for d in range(3) for t in TIMES])
        self.assertEqual(result['assignments'], {})

    def test_a_video_not_ready_gives_its_time_to_the_next_and_moves_after_the_block(self):
        a = self.finished(8)
        v = self.on_slots(a, 8)
        self.mark(a, 3, redo=True)  # Video 3 (D+1 11:00) is being made again.
        result = self.plan()
        self.assertEqual([item[0] for item in result['batch']], [v[0], v[1], v[3], v[4], v[5], v[6]])
        self.assertEqual(result['assignments'], {
            v[3]: self.ts(1, '11:00'), v[4]: self.ts(1, '17:20'), v[5]: self.ts(2, '11:00'), v[6]: self.ts(2, '17:20'),
            v[2]: self.ts(3, '11:00')})  # Video 3 takes the first time after the block; Video 8 keeps its own.
        self.store.retime(self.account, self.page, result['assignments'], result['expected'], result['messages'])
        self.assertIn('Sẽ hẹn lên Facebook', self.store.get(v[3])['message'])
        self.assertIn('khi xếp đợt hẹn giờ Facebook', self.store.get(v[2])['message'])

    def test_not_enough_videos_plans_nothing_and_says_how_many_are_missing(self):
        a = self.finished(4)
        self.on_slots(a, 4)
        result = self.plan()
        self.assertEqual((result['need'], result['have'], result['short']), (6, 4, 2))
        self.assertEqual((result['batch'], result['assignments']), ([], {}))

    def test_new_daily_times_count_for_the_block(self):
        a = self.finished(10)
        v = self.on_slots(a, 10)
        self.times = ['10:00', '15:00', '20:00']
        result = self.plan()
        self.assertEqual([item[0] for item in result['batch']], v[:9])
        self.assertEqual([item[1] for item in result['batch']],
                         [self.ts(d, t) for d in range(3) for t in self.times])
        self.assertEqual(result['assignments'][v[9]], self.ts(3, '11:00'))  # The rest moves up to the first later time.

    def test_sent_times_facebook_times_odd_times_and_near_times_are_left_out(self):
        a = self.finished(8)
        v = self.on_slots(a, 8)
        self.store.update(v[1], state='submitted', attempted_at='x', phase='publish')  # D 17:20 already posted by Tèo.
        fb.record_sent(self.store, self.store.get(v[1]), self.ts(1, '11:00'))  # Facebook holds D+1 11:00.
        self.times = ['11:00', '17:20', '18:03']
        result = self.plan(now=self.midnight(0, 10*60+30))  # 10:30 on day D: 11:00 is closer than LEAD_SECONDS.
        self.assertEqual(result['odd_times'], ['18:03'])
        self.assertEqual(result['slots'], [self.ts(1, '17:20'), self.ts(2, '11:00'), self.ts(2, '17:20')])
        self.assertNotIn(v[0], [item[0] for item in result['batch']])  # Due at 11:00: Tèo posts it itself.

    def test_a_page_without_daily_times_is_refused(self):
        self.times = []
        self.assertIn('chưa có giờ đăng mỗi ngày', self.plan()['error'])


class WindowTests(Base):
    def test_the_first_block_goes_at_once_and_later_blocks_an_hour_before_their_first_post(self):
        settings = self.settings(days=2)
        first = fb.window(settings, TIMES, self.midnight(0, 5))
        self.assertIsNone(first['send_at'])
        self.assertEqual(first['end'], fb._end(self.D+timedelta(days=1)))
        early = fb.window(settings, TIMES, self.midnight(2, 5))  # Day D+2, 00:05: the next block starts today …
        self.assertEqual(early['send_at'], self.ts(2, '10:00'))
        self.assertEqual(early['end'], early['begin'])  # … but goes at 10:00, an hour before 11:00.
        due = fb.window(settings, TIMES, self.ts(2, '10:00'))
        self.assertEqual(due['end'], fb._end(self.D+timedelta(days=3)))

    def test_a_next_block_starting_just_after_midnight_goes_the_evening_before(self):
        settings = self.settings(days=1)
        span = fb.window(settings, ['00:30', '12:00'], self.ts(0, '23:40'))
        self.assertEqual(span['send_next_at'], self.ts(0, '23:30'))
        self.assertEqual(span['end'], fb._end(self.D+timedelta(days=1)))


class GuardTests(Base):
    def test_a_new_or_changed_time_on_a_facebook_minute_is_refused(self):
        a = self.finished(3)
        first, second = self.on_slots(a, 2)
        fb.record_sent(self.store, self.store.get(first), self.ts(0, '11:00'))
        source = campaign_video_source(self.root, a, 3)
        with self.assertRaisesRegex(ValueError, 'trùng với bài đã hẹn trên Facebook'):
            self.store.create(self.account, self.page, source, 'c', '#t', self.ts(0, '11:00')+30)
        self.store.update(second, state='paused')
        with self.assertRaisesRegex(ValueError, 'trùng với bài đã hẹn trên Facebook'):
            self.store.reschedule(second, self.ts(0, '11:00'))
        self.store.reschedule(second, self.ts(0, '11:01'))  # Another minute is fine.

    def test_a_due_post_on_a_facebook_minute_moves_to_the_next_free_time(self):
        a = self.finished(2)
        source = campaign_video_source(self.root, a, 1)
        ident = self.store.create(self.account, self.page, source, 'c', '#t', time.time()+3600)['id']
        self.controller.start(ident)
        self.store.update(ident, due_at=time.time()-5)
        fb.record_sent(self.store, dict(id='f'*32, account_id=self.account, page_key=self.page, source={}), time.time()-5)
        with patch('teodub.page_schedule_replan.page_times', return_value=TIMES):
            self.tick()
        row = self.store.get(ident)
        self.assertEqual(row['state'], 'armed')
        self.assertGreater(row['due_at'], time.time())
        self.assertIn('Trùng phút với bài đã hẹn trên Facebook', row['message'])
        self.controller.owner.submit_page_browser.assert_not_called()


class ControllerTests(Base):
    """One video through the usual steps with Facebook's time (the Chrome worker is played by hand)."""

    def setUp(self):
        super().setUp()
        self.calls = []
        self.session = SimpleNamespace(post_actions={}, loading_pages=False, pending=True)
        self.controller.owner.sessions = {self.account: self.session}

        def submit(account_id, page_key, post_id, operation, *, request_id, **extra):
            self.calls.append((operation, extra))
            self.session.post_actions[request_id] = dict(state='queued', operation=operation, post_id=post_id, message='')
            return request_id
        self.controller.owner.submit_page_browser = submit

    def run_to(self, operation, count):
        deadline = time.monotonic()+10
        while len([c for c in self.calls if c[0] == operation]) < count:
            self.assertLess(time.monotonic(), deadline, 'no '+operation)
            self.tick()
            time.sleep(0.05)

    def prepared(self, row, scheduled_for):
        scope = (row['account_id'], row['page_key'], row['post_id'])
        self.store.activity.transition(*scope, 'preparing', 'test', expected={'draft', 'failed'})
        media = [dict(saved, sha256=row['source']['sha256']) for saved in row['snapshot']['media']]
        snapshot = dict(version=1, account_id=self.account, page_key=self.page, post_id=row['post_id'], body=row['body'],
                        media=media, **{k: row['snapshot'][k] for k in ('target_name', 'target_url', 'target_id', 'browser_finish_mode')},
                        composer=dict(layout='reel_settings'))
        if scheduled_for is not None:
            snapshot['scheduled_for'] = scheduled_for
        self.store.activity.save_browser_review(*scope, snapshot)
        self.session.post_actions[row['request_id']].update(state='done', result=dict(state='review'))

    def sent(self, row):
        scope = (row['account_id'], row['page_key'], row['post_id'])
        self.store.activity.transition(*scope, 'submitting', 'one click', expected={'review'})
        self.store.activity.transition(*scope, 'processing', 'clicked', expected={'submitting'})
        post = self.store.activity.post(*scope)
        self.store.activity.save_browser_tracking(*scope, dict(
            version=1, account_id=self.account, page_key=self.page, post_id=row['post_id'], submitted_at=time.time(),
            deadline_at=time.time()+60, review=deepcopy(post['browser_review']), baseline=dict(statuses=[], articles=[]),
            references=[], notifications={}, tab_url='https://www.facebook.com/'))
        post = self.store.activity.transition(*scope, 'unknown', 'Đã hẹn trên Facebook', expected={'processing'})
        self.session.post_actions[row['request_id']].update(state='done', result=dict(post, verification_paused=True))

    def armed_one(self):
        a = self.finished(1)
        due = (int(time.time()//300)+40)*300.0  # About 3 hours ahead, on a 5-minute mark.
        source = campaign_video_source(self.root, a, 1)
        ident = self.store.create(self.account, self.page, source, 'Caption', '#tag', due)['id']
        self.controller.start(ident)
        return ident, due

    def test_a_facebook_send_carries_its_time_and_ends_as_held_by_facebook(self):
        ident, due = self.armed_one()
        self.controller.fb_runs[ident] = due
        self.run_to('prepare', 1)
        self.assertEqual(self.calls[0], ('prepare', dict(schedule_at=due)))
        self.prepared(self.store.get(ident), due)
        self.run_to('publish', 1)
        self.assertEqual(self.calls[1], ('publish', {}))  # The time is in the prepared preview, not sent again.
        self.sent(self.store.get(ident))
        self.tick()
        row = self.store.get(ident)
        self.assertEqual(row['state'], 'submitted')
        self.assertIn('Đã bấm Lên lịch trên Facebook — đăng lúc', row['message'])  # 08/12/2026: clicked, not yet seen there.
        self.assertNotIn(ident, self.controller.fb_runs)
        self.assertNotIn(ident, self.controller.guards)
        self.assertEqual(fb.held(self.store, row), due)
        self.assertTrue(fb.label(self.store, row).startswith('Đã bấm hẹn — chờ kiểm tra trên Facebook (đăng lúc'))
        self.assertEqual(fb.label(self.store, row, now=due+1), fb.PASSED_LABEL)
        fb._change(self.store, lambda data: data['rows'][ident].update(check='seen'))  # Seen in Facebook's list.
        self.assertTrue(fb.label(self.store, row).startswith('Đã hẹn trên Facebook — đăng lúc'))
        self.assertEqual(fb.label(self.store, row, now=due+1), fb.POSTED_LABEL)

    def test_a_preview_without_the_facebook_time_is_never_sent(self):
        ident, due = self.armed_one()
        self.controller.fb_runs[ident] = due
        self.run_to('prepare', 1)
        self.prepared(self.store.get(ident), None)  # Chrome prepared a usual "Đăng" post.
        self.tick()
        self.assertEqual(self.store.get(ident)['state'], 'needs_attention')
        self.assertIn('Giờ hẹn trên Facebook trong Chrome không khớp', self.store.get(ident)['message'])
        self.assertEqual([c[0] for c in self.calls], ['prepare'])

    def test_a_usual_post_with_a_facebook_time_in_its_preview_is_never_sent(self):
        ident, due = self.armed_one()
        self.store.update(ident, due_at=time.time()-5)
        self.run_to('prepare', 1)
        self.assertEqual(self.calls[0], ('prepare', {}))
        self.prepared(self.store.get(ident), due)
        self.tick()
        self.assertEqual(self.store.get(ident)['state'], 'needs_attention')
        self.assertEqual([c[0] for c in self.calls], ['prepare'])

    def test_a_send_that_became_too_close_goes_back_to_tèo_posting_it(self):
        ident, due = self.armed_one()
        self.controller.fb_runs[ident] = due
        with patch.object(fb, 'FACEBOOK_LEAD_SECONDS', 6*3600):
            self.tick()
        self.assertNotIn(ident, self.controller.fb_runs)
        row = self.store.get(ident)
        self.assertEqual(row['state'], 'armed')
        self.assertIn('Tèo tự đăng lịch này như cũ', row['message'])
        self.assertEqual(self.calls, [])

    def test_the_count_of_today_waits_until_the_facebook_time(self):
        rows = [dict(state='submitted', due_at=100.0), dict(state='submitted', due_at=200.0)]
        labels = {100.0: fb.WAITING_LABEL+' — đăng lúc 11:00 26/11', 200.0: fb.POSTED_LABEL}
        self.assertEqual(posts_today_text(rows, 0, 1000, lambda row: labels[row['due_at']]), '✔ 1 · ⏳ 1')


class SchedulerTests(Base):
    """The block, the shortage message, the failure stop and the off switch, with the Facebook module's clock set to day D."""

    def setUp(self):
        super().setUp()
        self.now = self.midnight(0, 5)
        self.enterContext(patch.object(fb, 'time', SimpleNamespace(time=lambda: self.now, monotonic=time.monotonic)))
        self.notices = []
        self.controller.owner.facebook_schedule_notice = lambda title, text: self.notices.append(text)
        self.controller.owner.close_if_idle = Mock()
        self.scheduler = fb.FacebookScheduler(self.controller)
        self.controller.facebook = self.scheduler
        self.clock = 1000.0

    def look(self, seconds=61):
        self.clock += seconds
        self.scheduler.tick(self.clock)

    def test_short_of_videos_sends_nothing_tells_once_and_looks_again_later(self):
        a = self.finished(4)
        ids = self.on_slots(a, 4)
        before = [self.store.get(i) for i in ids]
        fb.enable(self.store, self.account, self.page, 3, now=self.now)
        self.look()
        self.assertIsNone(self.scheduler.batch)
        self.assertEqual(len(self.notices), 1)
        self.assertIn('thiếu 2 video (cần 6, có 4)', self.notices[0])
        self.assertEqual([self.store.get(i) for i in ids], before)
        self.assertEqual(fb.entry(self.store, self.account, self.page)['status'], 'short')
        self.now += fb.SHORT_RETRY_SECONDS+1
        self.look()
        self.assertEqual(len(self.notices), 1)  # Told once for this block.
        self.assertIn('thiếu 2 video', fb.note(self.store, self.account, self.page, now=self.now))

    def test_a_block_is_sent_one_video_after_another(self):
        a = self.finished(7)
        ids = self.on_slots(a, 7)
        fb.enable(self.store, self.account, self.page, 3, now=self.now)
        self.look()
        self.assertEqual([item[0] for item in self.scheduler.batch['queue']], ids[:6])
        self.look(2)
        self.assertEqual(self.controller.fb_runs, {ids[0]: self.ts(0, '11:00')})
        self.assertIn('Đang hẹn lên Facebook', self.store.get(ids[0])['message'])
        # The usual steps end it as sent (played by hand here).
        self.store.update(ids[0], state='submitted', attempted_at='x', phase='publish')
        fb.record_sent(self.store, self.store.get(ids[0]), self.ts(0, '11:00'))
        self.controller.fb_runs.pop(ids[0])
        self.look(2)
        self.assertEqual(self.scheduler.batch['done'], [ids[0]])
        self.look(2)
        self.assertEqual(self.controller.fb_runs, {})  # The pause between two videos …
        self.look(fb.GAP_SECONDS)
        self.assertEqual(self.controller.fb_runs, {ids[1]: self.ts(0, '17:20')})  # … then the next one.

    def test_a_failure_stops_the_block_and_the_rest_stay_teos_own(self):
        a = self.finished(6)
        ids = self.on_slots(a, 6)
        fb.enable(self.store, self.account, self.page, 3, now=self.now)
        self.look()
        self.look(2)
        self.controller.fail(ids[0], 'Không tìm thấy ngày trong lịch của Facebook; chưa hẹn.')
        self.look(2)
        self.assertIsNone(self.scheduler.batch)
        self.assertIn('Dừng ở', self.notices[-1])
        self.assertIn('Đã hẹn được 0/6', self.notices[-1])
        self.assertEqual(fb.entry(self.store, self.account, self.page)['status'], 'error')
        self.assertTrue(all(self.store.get(i)['state'] == 'armed' for i in ids[1:]))
        self.look(fb.CHECK_SECONDS+1)
        self.assertIsNone(self.scheduler.batch)  # Never retried by itself.
        self.controller.owner.close_if_idle.assert_called_with(self.account)

    def test_turning_it_off_stops_after_the_current_video(self):
        a = self.finished(6)
        ids = self.on_slots(a, 6)
        fb.enable(self.store, self.account, self.page, 3, now=self.now)
        self.look()
        self.look(2)
        fb.disable(self.store, self.account, self.page)
        self.scheduler.stop_page(self.account, self.page)
        self.store.update(ids[0], state='submitted', attempted_at='x', phase='publish')
        fb.record_sent(self.store, self.store.get(ids[0]), self.ts(0, '11:00'))
        self.controller.fb_runs.pop(ids[0])
        for _ in range(3):
            self.look(fb.GAP_SECONDS+1)
        self.assertIsNone(self.scheduler.batch)
        self.assertEqual(self.controller.fb_runs, {})
        self.assertTrue(all(self.store.get(i)['state'] == 'armed' for i in ids[1:]))
        self.assertEqual(fb.note(self.store, self.account, self.page)[:6], 'Đã tắt')

    def test_numbers_are_read_after_each_facebook_time(self):
        hook = Mock()
        self.controller.owner.numbers_after_post = hook
        fb.record_sent(self.store, dict(id='e'*32, account_id=self.account, page_key=self.page, source={}),
                       self.now-fb.NUMBERS_SECONDS-1)
        fb.record_sent(self.store, dict(id='d'*32, account_id=self.account, page_key=self.page, source={}), self.now+3600)
        self.scheduler.numbers_looked = -1e9
        self.look(2)
        hook.assert_called_once_with(self.account, self.page, 'đã tới giờ đăng theo lịch Facebook', 0)
        self.assertTrue(fb.load(self.store)['rows']['e'*32]['numbers'])
        self.assertFalse(fb.load(self.store)['rows']['d'*32]['numbers'])

    def test_the_note_counts_the_days_down(self):
        a = self.finished(1)
        self.on_slots(a, 1)
        fb.enable(self.store, self.account, self.page, 3, now=self.now)
        self.assertIn('đợt', fb.note(self.store, self.account, self.page, now=self.now))
        self.assertIn('còn 3 ngày', fb.note(self.store, self.account, self.page, now=self.now))
        self.assertIn('còn 1 ngày', fb.note(self.store, self.account, self.page, now=self.midnight(2, 60)))
        later = fb.note(self.store, self.account, self.page, now=self.midnight(3, 60))
        self.assertIn('còn 3 ngày', later)
        self.assertIn('đợt này gửi lên Facebook khoảng 10:00', later)
