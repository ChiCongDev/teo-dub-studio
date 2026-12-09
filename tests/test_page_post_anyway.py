"""30/11/2026 owner ("nó phải đăng được bài ấy"): on the F2 PC, 29/11, two posts of one account were never posted.
19:00 Sài Thật Nói Thật: prepared, then the check of the chosen Page just before Publish opened Facebook in a scratch tab, Facebook did
not load it in 45 s, and the post stopped (Publish never clicked). Its composer stayed open, so at 19:05 Vợ Chồng A Lý (same account)
could not switch Page ("Tài khoản đang có hộp soạn bài chưa đóng") and stopped too.
Now: (1) that check opens Facebook up to 3 times; (2) the composer of Tèo's own attempt that stopped before Publish is closed when the
account's next post starts; (3) a post that stopped before Publish gets a new attempt 15 minutes later, 3 times at most.
Real Chromium over fixture pages (no Facebook, no user profile) and disposable schedule stores; never a real post."""
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from tests import test_page_schedule as fixtures
from tests.test_facebook_page_identity import fixture_24_10
from teodub import facebook_page_identity as identity
from teodub.facebook_accounts import FacebookAccounts
from teodub.facebook_page_identity import open_editor
from teodub.facebook_web_post import BrowserPagePublisher
from teodub.page_schedule import AUTO_RETRY_SECONDS
from teodub.page_schedule_recovery import AUTO_RETRY_LIMIT

STOPPED = 'Tài khoản đang có hộp soạn bài chưa đóng. Hoàn tất hoặc đóng hộp đó trước khi chuyển sang Page khác; Tèo giữ nội dung đang soạn.'
SLOW_CHECK = ('Page.goto: Timeout 45000ms exceeded.\nCall log:\n  - navigating to "https://www.facebook.com/", '
              'waiting until "domcontentloaded"\n Kiểm tra Chrome/Page; không tự đăng lại.')


class CheckBeforePublishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = sync_playwright().start()
        cls.browser = cls.runtime.chromium.launch(channel='chrome', headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.runtime.stop()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        registry = FacebookAccounts(self.temp.name)
        self.account = registry.add_account('Test account')
        self.target = registry.save_page(self.account['id'], 'Page Demo', 'facebook.com/profile.php?id=123', '123')
        self.publisher = BrowserPagePublisher(self.temp.name)
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.homes = 0  # Openings of https://www.facebook.com/ (only the check before Publish opens it).
        self.slow_homes = 0  # How many of them never answer.
        self.held = []
        def route(request_route):
            request = request_route.request
            parts = urlsplit(request.url)
            if parts.hostname != 'www.facebook.com':
                request_route.continue_()
                return
            if request.is_navigation_request() and parts.path == '/':
                self.homes += 1
                if self.homes <= self.slow_homes:
                    self.held.append(request_route)  # Never answered: Facebook still loading.
                    return
            request_route.fulfill(status=200, content_type='text/html', body=fixture_24_10())
        self.context.route('**/*', route)
        self.addCleanup(self.release_held)
        patcher = patch.object(identity, 'ACTOR_CHECK_SECONDS', 1)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tab = self.context.new_page()  # A tab Tèo did not open for a post.
        self.tab.goto(self.target['url'])
        self.progress = []

    def release_held(self):
        for held in self.held:
            try:
                held.abort()
            except Exception:
                pass

    def draft(self, body='Nội dung đã duyệt'):
        return self.publisher.store.save_draft(self.account['id'], self.target['id'], body,
                                               delivery_mode='browser', browser_finish_mode='tool')

    def prepare(self, post):
        return self.publisher.prepare(self.context, self.account['id'], self.target['id'], post['id'])

    def publish(self, post):
        return self.publisher.publish(self.context, self.account['id'], self.target['id'], post['id'],
                                      progress=self.progress.append)

    def saved(self, post):
        return self.publisher.store.post(self.account['id'], self.target['id'], post['id'])

    def events(self, post):
        return [event['state'] for event in self.publisher.store.events(self.account['id'], self.target['id'], post['id'])]

    def attempt_tab(self, post):
        key = self.publisher._key(self.account['id'], self.target['id'], post['id'])
        tabs = [entry['tab'] for entry in self.publisher._post_tabs(self.context) if entry['key'] == key]
        self.assertEqual(len(tabs), 1)
        return tabs[0]

    def posts(self):
        return self.tab.evaluate('localStorage.posts')

    def test_facebook_slow_once_at_the_check_is_opened_again_and_the_post_goes_out_once(self):
        post = self.draft()
        self.assertEqual(self.prepare(post)['state'], 'review')
        self.slow_homes = self.homes+1
        self.assertEqual(self.publish(post)['state'], 'published')
        self.assertEqual(self.homes, 2)  # The slow opening and one more.
        self.assertEqual(self.posts(), '1')
        self.assertTrue(any('tải chậm' in line for line in self.progress))

    def test_facebook_that_stays_slow_stops_after_three_openings_without_publishing(self):
        post = self.draft()
        self.prepare(post)
        self.slow_homes = 99
        with self.assertRaisesRegex(ValueError, 'chưa tải xong sau 3 lần mở.*chưa bấm Đăng'):
            self.publish(post)
        self.assertEqual(self.homes, 3)
        self.assertEqual(self.saved(post)['state'], 'unknown')
        self.assertNotIn('submitting', self.events(post))  # Publish was never clicked.
        self.assertIsNone(self.posts())

    def test_29_11_the_stopped_composer_no_longer_blocks_the_next_post_of_the_account(self):
        # 19:00: prepared, then the check before Publish never loaded; the composer stayed open in the post's own tab.
        first = self.draft('Sài Thật Nói Thật 19:00')
        self.prepare(first)
        self.slow_homes = 99
        with self.assertRaises(ValueError):
            self.publish(first)
        first_tab = self.attempt_tab(first)
        self.assertIs(open_editor(first_tab), True)
        # 19:05: the account must switch Page (another profile is the chosen one now).
        self.slow_homes = 0
        self.tab.evaluate("localStorage.actor='Phú thọ'")
        switches = int(self.tab.evaluate('localStorage.switches'))
        second = self.draft('Vợ Chồng A Lý 19:05')
        self.assertEqual(self.prepare(second)['state'], 'review')
        self.assertTrue(first_tab.is_closed())  # Tèo's own composer that never reached Publish: closed.
        self.assertFalse(self.tab.is_closed())  # A tab Tèo did not open is never closed.
        self.assertEqual(int(self.tab.evaluate('localStorage.switches')), switches+1)  # Switched once to the post's Page.
        self.assertIsNone(self.posts())  # Closing the old composer sent nothing.
        self.assertEqual(self.publish(second)['state'], 'published')
        self.assertEqual(self.posts(), '1')
        self.assertEqual(self.saved(first)['state'], 'unknown')  # Its own history is untouched.

    def test_a_composer_waiting_for_its_publish_click_still_blocks_the_switch(self):
        waiting = self.draft('Đang chờ bấm Đăng')
        self.prepare(waiting)
        waiting_tab = self.attempt_tab(waiting)
        self.tab.evaluate("localStorage.actor='Phú thọ'")
        with self.assertRaisesRegex(ValueError, 'chưa đóng'):
            self.prepare(self.draft('Bài kế tiếp'))
        self.assertFalse(waiting_tab.is_closed())
        self.assertEqual(self.saved(waiting)['state'], 'review')
        self.assertIsNone(self.posts())

    def test_a_composer_after_a_publish_click_is_never_closed(self):
        sent = self.draft('Đã bấm Đăng')
        self.prepare(sent)
        self.assertEqual(self.publish(sent)['state'], 'published')
        sent_tab = self.attempt_tab(sent)
        sent_tab.get_by_role('button', name="What's on your mind?").click()
        sent_tab.get_by_role('textbox').fill('Ai đó đang viết ở đây')
        self.assertEqual(self.prepare(self.draft('Bài kế tiếp'))['state'], 'review')
        self.assertFalse(sent_tab.is_closed())
        self.assertEqual(sent_tab.get_by_role('textbox').inner_text(), 'Ai đó đang viết ở đây')

    def test_the_owner_numbers(self):
        self.assertEqual(identity.ACTOR_CHECK_TRIES, 3)
        self.assertEqual(AUTO_RETRY_SECONDS, 15*60)
        self.assertEqual(AUTO_RETRY_LIMIT, 3)


class AutoRetryTests(unittest.TestCase):
    setUp = fixtures.ScheduleTests.setUp
    video = fixtures.ScheduleTests.video
    schedule = fixtures.ScheduleTests.schedule
    submit = fixtures.ScheduleTests.submit
    tick = fixtures.ScheduleTests.tick
    reply = fixtures.ScheduleTests.reply
    ready_for_validation = fixtures.ScheduleTests.ready_for_validation

    def scope(self, row):
        return (row['account_id'], row['page_key'], row['post_id'])

    def request(self, row):
        return self.owner.sessions[row['account_id']].post_actions[row['request_id']]

    def stop_in_prepare(self, row, message=STOPPED):
        """What the publisher does when the Page switch is refused: draft -> preparing -> failed, then the worker's error."""
        self.store.activity.transition(*self.scope(row), 'preparing', 'Đang chuẩn bị', expected={'draft'})
        self.store.activity.transition(*self.scope(row), 'failed', message, expected={'preparing'})
        self.request(row).update(state='error', message=message)

    def to_publish(self, row):
        self.reply(row, 'done', 'review')
        self.tick()
        row = self.store.get(row['id'])
        self.assertEqual(row['state'], 'submitting')
        return row

    def run_again(self, row):
        """The armed new attempt reaches its time: validation, then the prepare request."""
        self.store.update(row['id'], due_at=time.time()-1)
        with patch('teodub.page_schedule.threading.Thread') as thread:
            thread.return_value.start.side_effect = lambda: self.controller.validate_video(self.store.get(row['id']))
            self.tick()
        self.tick()
        row = self.store.get(row['id'])
        self.assertEqual(row['state'], 'preparing')
        return row

    def test_19_05_a_post_stopped_before_publish_is_posted_again_15_minutes_later(self):
        row = self.ready_for_validation(self.schedule())
        old_post = row['post_id']
        self.stop_in_prepare(row)
        started = time.time()
        self.tick()  # The stop is seen: "Cần kiểm tra" for now.
        self.assertEqual(self.store.get(row['id'])['state'], 'needs_attention')
        self.tick()  # The next look gives it a new attempt.
        again = self.store.get(row['id'])
        self.assertEqual(again['state'], 'armed')
        self.assertIn(row['id'], self.controller.active)
        self.assertNotEqual(again['post_id'], old_post)
        self.assertGreaterEqual(again['due_at'], started+AUTO_RETRY_SECONDS)
        self.assertLess(again['due_at'], time.time()+AUTO_RETRY_SECONDS+2)
        self.assertIn('Facebook chưa nhận bài', again['message'])
        self.assertIn('Tèo tự đăng lại lúc', again['message'])
        self.assertIn('(lần 1/3)', again['message'])
        self.assertEqual([call[-1] for call in self.calls], ['prepare'])  # Nothing is sent before its new time.
        new_post = self.store.activity.post(self.account, self.page, again['post_id'])
        self.assertEqual(new_post['state'], 'draft')
        self.assertEqual(new_post['body'], row['body'])
        old = self.store.activity.post(self.account, self.page, old_post)
        self.assertEqual((old['state'], old['archived']), ('failed', 1))  # The stopped attempt stays as evidence.
        retries = self.store.auto_retries(row['id'])
        self.assertEqual([(r['number'], r['old_post_id'], r['new_post_id']) for r in retries], [(1, old_post, again['post_id'])])
        self.assertEqual(retries[0]['reason'], STOPPED)
        history = self.store.recovery_history(row['id'])
        self.assertEqual(len(history), 1)
        self.assertFalse(history[0]['checked_unpublished'])  # Not the owner's confirmation: Tèo's own new attempt.
        # At its new time it goes the usual way: validation, then one prepare request.
        self.run_again(again)
        self.assertEqual([call[-1] for call in self.calls], ['prepare', 'prepare'])
        self.assertEqual(self.calls[-1][2], again['post_id'])

    def test_19_00_a_post_stopped_at_the_check_before_publish_is_posted_again(self):
        row = self.to_publish(self.ready_for_validation(self.schedule()))
        self.store.activity.transition(*self.scope(row), 'unknown', SLOW_CHECK, expected={'review'})
        self.request(row).update(state='error', message=SLOW_CHECK)
        self.tick(); self.tick()
        again = self.store.get(row['id'])
        self.assertEqual(again['state'], 'armed')
        self.assertNotEqual(again['post_id'], row['post_id'])
        self.assertIn('Trang Facebook chưa tải xong sau 45 giây.', again['message'])  # The short form of the stop...
        self.assertNotIn('không tự đăng lại', again['message'])  # ...without its words that are no longer true.

    def test_a_post_whose_publish_was_clicked_is_never_posted_again(self):
        row = self.to_publish(self.ready_for_validation(self.schedule()))
        for state in ('submitting', 'processing', 'unknown'):
            self.store.activity.transition(*self.scope(row), state, 'fixture '+state)
        self.request(row).update(state='error', message='Đã bấm Đăng một lần; chưa rõ kết quả.')
        self.tick(); self.tick(); self.tick()
        after = self.store.get(row['id'])
        self.assertEqual(after['state'], 'needs_attention')
        self.assertEqual(after['post_id'], row['post_id'])
        self.assertEqual(self.store.auto_retries(row['id']), [])
        self.assertNotIn(row['id'], self.controller.active)

    def test_three_new_attempts_at_most(self):
        row = self.ready_for_validation(self.schedule())
        for number in range(1, AUTO_RETRY_LIMIT+1):
            self.stop_in_prepare(row)
            self.tick(); self.tick()
            row = self.store.get(row['id'])
            self.assertEqual(row['state'], 'armed')
            self.assertIn(f'(lần {number}/3)', row['message'])
            row = self.run_again(row)
        self.stop_in_prepare(row)
        self.tick(); self.tick(); self.tick()
        last = self.store.get(row['id'])
        self.assertEqual(last['state'], 'needs_attention')
        self.assertIn('đã tự đăng lại 3 lần', last['message'])
        self.assertEqual(len(self.store.auto_retries(row['id'])), 3)
        self.assertNotIn(row['id'], self.controller.active)

    def test_a_post_the_owner_paused_is_not_posted_again(self):
        row = self.ready_for_validation(self.schedule())
        self.controller.pause(row['id'])
        self.stop_in_prepare(row, 'Đã dừng theo yêu cầu.')
        self.tick(); self.tick()
        self.assertEqual(self.store.auto_retries(row['id']), [])
        self.assertNotEqual(self.store.get(row['id'])['state'], 'armed')

    def facebook_send_stopped(self, at):
        row = self.ready_for_validation(self.schedule())
        self.controller.fb_runs[row['id']] = at
        self.stop_in_prepare(row, 'Chưa hẹn: nút Lựa chọn lịch đăng bị một ô của Facebook che hơn 30 giây. Bài CHƯA gửi lên Facebook.')
        self.tick(); self.tick()
        return self.store.get(row['id'])

    def test_08_12_a_facebook_schedule_send_stopped_before_its_click_is_posted_by_teo_at_its_own_time(self):
        """Owner 08/12/2026 (Video 75, Thích ăn ngon): "Bài chưa gửi được như Video 75 thì Tèo tự đăng đúng giờ"."""
        at = float(int(time.time())+7200)
        row = self.facebook_send_stopped(at)
        self.assertEqual((row['state'], row['due_at']), ('armed', at))
        self.assertIn('Tèo tự đăng bài này lúc', row['message'])
        self.assertIn('bị một ô của Facebook che', row['message'])
        self.assertEqual(len(self.store.auto_retries(row['id'])), 1)
        self.assertEqual((self.controller.fb_runs, self.controller.facebook_unsent), ({}, {}))  # A usual post of Tèo's own now.

    def test_08_12_when_its_time_is_over_teo_posts_it_15_minutes_later(self):
        started = time.time()
        row = self.facebook_send_stopped(started+20)
        self.assertEqual(row['state'], 'armed')
        self.assertGreaterEqual(row['due_at'], started+AUTO_RETRY_SECONDS)

    def test_a_facebook_schedule_send_whose_button_was_clicked_is_never_posted_again(self):
        row = self.to_publish(self.ready_for_validation(self.schedule()))
        self.controller.fb_runs[row['id']] = time.time()+7200
        for state in ('submitting', 'processing', 'unknown'):
            self.store.activity.transition(*self.scope(row), state, 'fixture '+state)
        self.request(row).update(state='error', message='Đã bấm Lên lịch một lần; hộp bài vẫn mở.')
        self.tick(); self.tick(); self.tick()
        after = self.store.get(row['id'])
        self.assertEqual((after['state'], after['post_id']), ('needs_attention', row['post_id']))
        self.assertEqual(self.store.auto_retries(row['id']), [])

    def test_no_new_attempt_while_teo_restarts(self):
        row = self.ready_for_validation(self.schedule())
        self.stop_in_prepare(row)
        self.tick()
        self.owner.studio.restart_draining = True
        self.tick()
        self.assertEqual(self.store.get(row['id'])['state'], 'needs_attention')
        self.assertEqual(self.store.auto_retries(row['id']), [])

    def test_the_owners_two_confirmations_are_still_needed_by_hand(self):
        row = self.ready_for_validation(self.schedule())
        self.controller.pause(row['id'])  # By hand: no automatic attempt.
        self.stop_in_prepare(row)
        self.tick()
        preview = self.controller.recovery_preview(self.account, self.page, row['id'])
        with self.assertRaisesRegex(ValueError, 'Xác nhận'):
            self.controller.recover_schedule(self.account, self.page, row['id'], time.time()+3600, expected_preview=preview,
                                             checked_unpublished=False, closed_composer=False)


if __name__ == '__main__':
    unittest.main()
