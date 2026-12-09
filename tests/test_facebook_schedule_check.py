"""08/12/2026 owner ("duyệt sửa"): on 07/12 Tèo clicked "Lên lịch" for 8 videos of du lịch toàn cầu; on 08/12 Facebook listed 4 of the 6 still
to come (Video 119 and Video 102 were not there), and Tèo said "Đã hẹn trên Facebook" for all of them.

What these tests check:
- Facebook's Scheduled list is read without a click, and a list that never loaded is never "every post is missing".
- "Đã hẹn trên Facebook" is said only for a post seen in that list.
- A post not seen twice is reported at once (and scheduled again once: test_facebook_schedule_resend).
- The look waits for posts, numbers and Shopee's Chrome, and Tèo keeps its Chrome open for it.
Real Chrome over fixture pages (no Facebook, no user profile) and disposable stores."""
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

from teodub import facebook_schedule_check as checker
from teodub import page_schedule_facebook as fb
from teodub.facebook_accounts import FacebookAccounts
from teodub.facebook_ui import BrowserSession, FacebookTab, posts_today_text
from teodub.page_schedule_recovery import attempt_label
from tests import test_facebook_browser as browser_fixture
from tests.test_facebook_schedule import Base

TOMORROW = (datetime.now()+timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
CAPTIONS = dict(
    v120='Đầu bếp Nhật bỏ bò vào chảo nóng, ai cũng giật mình 😱\n\n#amthuc #dulich',
    v119='Mắt heo nướng: món nhậu lạ khiến khách Tây bỏ chạy 🐷\n\n#amthuc #monla',
    v62='Quán mì 100 năm chỉ bán lúc 5:20 sáng, xếp hàng dài cả phố\n\n#mi #nhatban',
)


def at(hour, minute):
    return TOMORROW.replace(hour=hour, minute=minute).timestamp()


def wanted(*names, times=None):
    times = times or dict(v120=(17, 20), v119=(11, 0), v62=(20, 0))
    return [dict(id=name, body=CAPTIONS[name], at=at(*times[name])) for name in names]


def listed(*posts, emoji=True):
    """The list's text as Facebook shows it: caption and hashtags on one line, then the status line."""
    lines = ['Content library', 'Published', 'Scheduled', 'Drafts', 'Sort by']
    for name, clock in posts:
        caption = ' '.join(CAPTIONS[name].split())
        lines += [caption if emoji else caption.replace('😱', '').replace('🐷', ''), 'Scheduled • Tomorrow at '+clock, 'Boost']
    return '\n'.join(lines)


class FindTests(unittest.TestCase):
    def test_posts_are_found_by_their_caption_and_time(self):
        text = listed(('v120', '5:20 PM'), ('v62', '8:00 PM'), emoji=False)  # Emoji drawn as pictures are not in the text.
        self.assertEqual(checker.find(text, wanted('v120', 'v119', 'v62')), dict(v120='', v62=''))

    def test_another_time_on_facebook_is_told(self):
        self.assertEqual(checker.find(listed(('v120', '6:00 PM')), wanted('v120')), dict(v120='18:00'))

    def test_a_time_inside_the_caption_is_not_facebooks_time(self):
        self.assertEqual(checker.find(listed(('v62', '8:00 PM')), wanted('v62')), dict(v62=''))

    def test_two_posts_with_one_caption_need_two_rows(self):
        twins = [dict(id='a', body=CAPTIONS['v120'], at=at(11, 0)), dict(id='b', body=CAPTIONS['v120'], at=at(17, 20))]
        self.assertEqual(checker.find(listed(('v120', '5:20 PM')), twins), dict(b=''))
        self.assertEqual(checker.find(listed(('v120', '5:20 PM'), ('v120', '11:00 AM')), twins), dict(a='', b=''))

    def test_a_short_caption_cannot_be_told(self):
        self.assertEqual(checker.key_of('Ngon quá'), '')
        self.assertEqual(checker.key_of('1️⃣2️⃣3️⃣ '+CAPTIONS['v62']), checker.key_of(CAPTIONS['v62']))

    def test_the_list_counts_as_shown_only_with_a_post_in_it(self):
        self.assertFalse(checker.list_shown('Content library\nPublished\nScheduled\nDrafts'))
        self.assertTrue(checker.list_shown(listed(('v120', '5:20 PM'))))
        self.assertTrue(checker.list_shown('Đã lên lịch • Ngày mai lúc 17:20'))


PAGE = '''<!doctype html><meta charset="utf-8"><body><div>Content library</div><div>Published</div><div>Scheduled</div><div>Drafts</div>
<div id="list"></div><script>
  window.clicks=0;document.addEventListener('click',()=>window.clicks++,true);
  const posts=POSTS;let shown=0;
  function more(){if(shown>=posts.length)return;const p=posts[shown++];const d=document.createElement('div');
    d.style.minHeight='900px';d.innerHTML='<div>'+p[0]+'</div><div>STATUS • Tomorrow at '+p[1]+'</div>';list.append(d);}
  setTimeout(more,DELAY);window.addEventListener('scroll',()=>{if(shown)more();});
</script>'''


class ReadListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = sync_playwright().start()
        cls.browser = cls.runtime.chromium.launch(channel='chrome', headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.runtime.stop()

    def open(self, *posts, delay=300, redirect='', status='Scheduled'):
        """status: what stands under each post, or {'SCHEDULED': …, 'PUBLISHED': …} by the list asked for."""
        import json
        rows = [[' '.join(CAPTIONS.get(name, name).split()), clock] for name, clock in posts]
        html = PAGE.replace('POSTS', json.dumps(rows, ensure_ascii=False)).replace('DELAY', str(delay))
        context = self.browser.new_context()
        self.addCleanup(context.close)
        self.addresses = []

        def route(request_route):
            url = request_route.request.url
            self.addresses.append(url)
            if redirect and 'professional_dashboard' in url:
                request_route.fulfill(status=302, headers={'location': redirect})
            else:
                word = status if isinstance(status, str) else next((v for k, v in status.items() if url.endswith('='+k)), 'Published')
                request_route.fulfill(status=200, content_type='text/html; charset=utf-8', body=html.replace('STATUS', word))
        context.route('**/*', route)
        self.context = context
        return context.new_page()

    def test_every_post_is_found_while_the_list_loads_and_scrolls_and_nothing_is_clicked(self):
        tab = self.open(('v120', '5:20 PM'), ('v62', '8:00 PM'), ('v119', '11:00 AM'))
        result = checker.read_list(tab, wanted('v120', 'v119', 'v62'))
        self.assertEqual(sorted(result['seen']), ['v119', 'v120', 'v62'])
        self.assertEqual((result['missing'], result['other'], result['unclear']), ([], {}, []))
        self.assertEqual(tab.evaluate('window.clicks'), 0)
        self.assertEqual(self.addresses[0], checker.LIST_URL)

    def test_the_post_facebook_does_not_have_is_named(self):
        tab = self.open(('v120', '5:20 PM'), ('v62', '8:00 PM'))
        with patch.object(checker, 'WAIT_SECONDS', 4):
            result = checker.read_list(tab, wanted('v120', 'v119', 'v62'))
        self.assertEqual(result['missing'], ['v119'])
        self.assertEqual(sorted(result['seen']), ['v120', 'v62'])

    def test_a_list_that_shows_no_post_says_nothing_about_any(self):
        tab = self.open(('v120', '5:20 PM'), delay=60000)  # The tabs are there, the posts never come.
        with patch.object(checker, 'WAIT_SECONDS', 3), self.assertRaisesRegex(ValueError, 'Không thấy bài nào'):
            checker.read_list(tab, wanted('v120', 'v119'))

    def test_another_page_than_the_list_says_nothing_about_any(self):
        tab = self.open(redirect='https://www.facebook.com/login/')
        with self.assertRaisesRegex(ValueError, 'không mở mục Nội dung đã lên lịch'):
            checker.read_list(tab, wanted('v120'))

    def test_the_look_goes_to_the_right_page_first_closes_its_tabs_and_checks_again_when_one_is_missing(self):
        self.open(('v120', '5:20 PM'))
        target = dict(name='du lịch toàn cầu', url='https://www.facebook.com/profile.php?id=555', page_id='555')
        with tempfile.TemporaryDirectory() as folder, \
                patch('teodub.page_activity.PageActivity') as activity, \
                patch('teodub.facebook_page_identity.ensure_page_actor') as ensure, \
                patch('teodub.facebook_page_identity.verify_page_actor') as verify, \
                patch.object(checker, 'WAIT_SECONDS', 3):
            activity.return_value.page.return_value = target
            before = len(self.context.pages)
            result = checker.check(self.context, folder, 'a'*32, 'b'*32, wanted('v120'))
            self.assertEqual((result['seen'], result['picture']), (['v120'], ''))
            self.assertIs(ensure.call_args.args[2], target)
            verify.assert_not_called()
            result = checker.check(self.context, folder, 'a'*32, 'b'*32, wanted('v120', 'v119'))
            self.assertEqual(result['missing'], ['v119'])
            verify.assert_called_once()
            self.assertTrue(Path(result['picture']).is_file())  # What Tèo saw.
            self.assertEqual(len(self.context.pages), before)
            verify.side_effect = ValueError('Danh tính Facebook đã đổi')
            with self.assertRaisesRegex(ValueError, 'Danh tính'):  # Another Page's list: nothing is called missing.
                checker.check(self.context, folder, 'a'*32, 'b'*32, wanted('v120', 'v119'))


class LookTests(Base):
    """The scheduler's side: when it looks, what it says, what it never does."""

    def setUp(self):
        super().setUp()
        self.now = self.midnight(0, 5)
        self.enterContext(patch.object(fb, 'time', SimpleNamespace(time=lambda: self.now, monotonic=time.monotonic)))
        owner = self.controller.owner
        self.notices, self.logs = [], []
        owner.facebook_schedule_notice = lambda title, text: self.notices.append((title, text))
        owner.chrome_log = lambda account, text: self.logs.append(text)
        owner.close_if_idle = Mock()
        owner.sessions = {}
        self.asked = []
        self.answer = 'queued'

        def look(account_id, page_key, posts, **again):
            self.asked.append([post['id'] for post in posts])
            return self.answer
        owner.check_facebook_schedule = look
        self.scheduler = fb.FacebookScheduler(self.controller)
        self.controller.facebook = self.scheduler
        self.clock = 1000.0
        self.ids = self.on_slots(self.finished(3), 3)  # D 11:00, D 17:20, D+1 11:00.
        self.tick_on(1)

    def tick_on(self, seconds=61):
        self.clock += seconds
        self.now += seconds
        self.scheduler.tick(self.clock)

    def send(self, *idents):
        for ident in idents:
            self.store.update(ident, state='submitted', attempted_at='x', phase='publish', finished_at='x')
            self.controller.release(ident)
            fb.record_sent(self.store, self.store.get(ident), self.store.get(ident)['due_at'])

    def reply(self, seen=(), missing=(), other=None, unclear=(), ok=True, message=''):
        self.scheduler.checked(self.account, dict(ok=ok, page_key=self.page, account_id=self.account, message=message, seen=list(seen),
                                                  missing=list(missing), other=other or {}, unclear=list(unclear), picture=''))

    def label(self, ident, now=None):
        return fb.label(self.store, self.store.get(ident), self.now if now is None else now)

    def test_the_label_says_scheduled_only_after_facebook_shows_the_post(self):
        self.send(*self.ids)
        self.assertTrue(self.label(self.ids[0]).startswith('Đã bấm hẹn — chờ kiểm tra trên Facebook (đăng lúc 11:00'))
        self.assertIn('đang chờ kiểm tra 3 bài', fb.note(self.store, self.account, self.page, now=self.now))
        self.tick_on(30)
        self.assertEqual(self.asked, [])  # Not at once: Facebook needs a moment.
        self.tick_on(61)
        self.assertEqual([sorted(ids) for ids in self.asked], [sorted(self.ids)])
        self.assertTrue(self.scheduler.check_waiting(self.account))
        self.tick_on(61)
        self.assertEqual(len(self.asked), 1)  # One look at a time.
        self.reply(seen=self.ids)
        self.assertTrue(self.label(self.ids[0]).startswith('Đã hẹn trên Facebook — đăng lúc 11:00'))
        self.assertEqual(self.label(self.ids[0], now=self.ts(0, '11:00')+1), fb.POSTED_LABEL)
        self.assertIn('Đã hẹn trên Facebook — đăng lúc', self.store.get(self.ids[0])['message'])
        self.assertIn('✔ Facebook có đủ 3 bài', fb.note(self.store, self.account, self.page, now=self.now))
        self.assertEqual(self.notices, [])
        self.assertIn('Facebook có 3/3 bài', self.logs[-1])
        self.tick_on(3600)
        self.assertEqual(len(self.asked), 1)  # Seen: not looked for again.
        self.assertFalse(self.scheduler.check_waiting(self.account))

    def test_08_12_a_post_not_there_twice_is_reported_at_once(self):
        self.send(*self.ids)
        gone = self.ids[1]
        self.tick_on()
        self.reply(seen=[self.ids[0], self.ids[2]], missing=[gone])
        self.assertEqual(self.notices, [])  # Once is not enough …
        self.assertTrue(self.label(gone).startswith('Đã bấm hẹn'))
        self.assertTrue(self.scheduler.check_waiting(self.account))  # … Chrome stays open for the second look …
        self.tick_on(61)
        self.assertEqual(len(self.asked), 1)
        self.tick_on(fb.RECHECK_SECONDS)
        self.assertEqual(len(self.asked), 2)
        before = self.store.get(gone)
        self.reply(seen=[self.ids[0], self.ids[2]], missing=[gone])
        self.assertEqual(len(self.notices), 1)  # … then it is told.
        title, text = self.notices[0]
        self.assertIn('thiếu bài', title)
        self.assertIn('Facebook đang THIẾU 1 bài', text)
        self.assertIn(before['source']['label']+' — 17:20', text)
        self.assertIn('TỰ HẸN LẠI', text)  # Scheduling it again: test_facebook_schedule_resend.
        self.assertTrue(self.label(gone).startswith('⚠ Facebook CHƯA có bài này (hẹn 17:20'))
        self.assertTrue(self.label(gone, now=self.ts(5, '11:00')).startswith('⚠ Facebook CHƯA có bài này'))  # Never "Đã đăng".
        self.assertIn('⚠ Facebook đang thiếu 1 bài', fb.note(self.store, self.account, self.page, now=self.now))
        after = self.store.get(gone)
        self.assertEqual({k: v for k, v in after.items() if k != 'message'}, {k: v for k, v in before.items() if k != 'message'})
        self.assertIn('Tèo đang tự hẹn lại', after['message'])
        self.assertEqual(self.controller.fb_runs, {})
        self.controller.owner.submit_page_browser.assert_not_called()

    def test_a_missing_post_frees_its_minute_for_the_owner_and_warns_nothing_when_deleted(self):
        self.send(self.ids[0])
        self.tick_on()
        self.reply(missing=[self.ids[0]])
        self.tick_on(fb.RECHECK_SECONDS+1)
        self.reply(missing=[self.ids[0]])
        row = self.store.get(self.ids[0])
        self.assertIsNone(fb.held(self.store, row))
        fb.refuse_minute(self.store, self.account, self.page, row['due_at'], 'x')  # No refusal any more.
        self.assertIn('Tèo đang tự hẹn lại', fb.explain(self.store, row))
        fb._change(self.store, lambda data: data['rows'][row['id']].update(resend='no'))
        self.assertIn('sẽ KHÔNG tự đăng', fb.explain(self.store, row))
        result = fb.plan(self.store, self.account, self.page, self.settings(1), self.now)
        self.assertNotIn(row['due_at'], result['slots'])  # Tèo itself never fills that minute.

    def test_the_second_look_may_find_it(self):
        self.send(self.ids[0])
        self.tick_on()
        self.reply(missing=[self.ids[0]])
        self.tick_on(fb.RECHECK_SECONDS+1)
        self.reply(seen=[self.ids[0]])
        self.assertTrue(self.label(self.ids[0]).startswith('Đã hẹn trên Facebook'))
        self.assertEqual(self.notices, [])

    def test_a_missing_post_put_on_facebook_by_hand_is_seen_at_the_next_look(self):
        self.send(self.ids[0])
        self.tick_on()
        self.reply(missing=[self.ids[0]])
        self.tick_on(fb.RECHECK_SECONDS+1)
        self.reply(missing=[self.ids[0]])
        self.send(self.ids[1])
        self.tick_on()
        self.assertEqual(sorted(self.asked[-1]), sorted(self.ids[:2]))
        self.reply(seen=self.ids[:2])
        self.assertTrue(self.label(self.ids[0]).startswith('Đã hẹn trên Facebook'))

    def test_another_time_on_facebook_is_told(self):
        self.send(self.ids[0])
        self.tick_on()
        self.reply(other={self.ids[0]: '12:00'})
        self.assertIn('Facebook ghi 12:00', self.notices[0][1])
        self.assertTrue(self.label(self.ids[0]).startswith('Đã hẹn trên Facebook'))

    def test_a_list_that_cannot_be_read_is_tried_three_times_and_then_told(self):
        self.send(self.ids[2])  # D+1: far enough for three tries.
        for number in range(1, fb.CHECK_TRIES+1):
            self.tick_on()
            self.assertEqual(len(self.asked), number)
            self.reply(ok=False, message='Trang Facebook chưa tải xong sau 45 giây.')
            self.assertFalse(self.scheduler.check_waiting(self.account) and number == fb.CHECK_TRIES)
            self.now += fb.CHECK_RETRY_SECONDS
        self.assertEqual(len(self.notices), 1)
        self.assertIn('chưa kiểm tra được', self.notices[0][0])
        self.assertIn('chưa tải xong', self.notices[0][1])
        self.assertNotIn('THIẾU', self.notices[0][1])
        self.assertTrue(self.label(self.ids[2]).startswith('Đã bấm hẹn — chưa kiểm tra được'))
        self.tick_on(600)
        self.assertEqual(len(self.asked), fb.CHECK_TRIES)

    def test_chrome_that_never_answers_counts_as_not_read(self):
        self.send(self.ids[2])
        self.tick_on()
        self.tick_on(fb.CHECK_LIMIT_SECONDS+1)
        self.assertNotIn(self.account, self.scheduler.checking)
        self.assertIn('Chrome không trả lời', ' '.join(self.logs))
        self.reply(seen=[self.ids[2]])  # Too late an answer changes nothing.
        self.assertTrue(self.label(self.ids[2]).startswith('Đã bấm hẹn'))

    def test_an_answer_about_another_page_is_not_taken(self):
        self.send(self.ids[0])
        self.tick_on()
        self.scheduler.checked(self.account, dict(ok=True, page_key='c'*32, seen=[self.ids[0]]))
        self.assertTrue(self.label(self.ids[0]).startswith('Đã bấm hẹn'))

    def test_a_busy_chrome_is_asked_again_soon_and_costs_no_try(self):
        self.send(self.ids[0])
        self.answer = 'busy'
        for _ in range(5):
            self.tick_on(20)
        self.assertGreater(len(self.asked), 1)
        self.assertEqual(self.scheduler.checking, {})
        self.assertFalse(fb.load(self.store)['rows'][self.ids[0]].get('tries'))
        self.answer = 'queued'
        self.tick_on(20)
        self.assertIn(self.account, self.scheduler.checking)

    def test_posts_sent_before_this_version_are_looked_for_when_teo_opens(self):
        self.send(self.ids[0])
        with fb._LOCK:
            data = fb.load(self.store)
            for name in ('check', 'check_after'):
                data['rows'][self.ids[0]].pop(name)
            data['rows']['9'*32] = dict(data['rows'][self.ids[0]], at=self.now-3600)  # Its time is over: nothing to look for.
            fb.save(self.store, data)
        self.scheduler.started = None
        self.tick_on(1)
        self.tick_on(30)
        self.assertEqual(self.asked, [])  # Not in the first minute.
        self.tick_on(61)
        self.assertEqual(self.asked, [[self.ids[0]]])

    def test_a_post_near_its_time_is_no_longer_looked_for(self):
        self.send(self.ids[0], self.ids[1])
        self.now = self.ts(0, '11:00')-fb.CHECK_LEAD_SECONDS+1
        self.tick_on(61)
        self.assertEqual(self.asked, [[self.ids[1]]])
        self.assertEqual(self.notices, [])
        self.assertIn('không kịp kiểm tra', ' '.join(self.logs))
        self.controller.owner.close_if_idle.assert_called_with(self.account)
        self.assertEqual(self.label(self.ids[0], now=self.ts(0, '11:00')+1), fb.PASSED_LABEL)  # Not "Đã đăng".

    def test_a_post_not_seen_at_its_one_look_is_reported_before_its_time(self):
        self.send(self.ids[0])
        self.now = self.ts(0, '11:00')-fb.CHECK_LEAD_SECONDS-65
        self.tick_on()
        self.reply(missing=[self.ids[0]])
        self.tick_on(61)
        self.assertIn('THIẾU 1 bài', self.notices[0][1])

    def test_a_post_removed_from_teo_is_not_looked_for(self):
        self.send(self.ids[0])
        previews = self.store.removal_preview([self.ids[0]], account_id=self.account, page_key=self.page)
        self.controller.remove_many(previews, account_id=self.account, page_key=self.page)
        self.tick_on()
        self.assertEqual(self.asked, [])
        self.assertNotIn('kiểm tra', fb.note(self.store, self.account, self.page, now=self.now))

    def test_the_look_waits_for_the_block_unless_a_post_is_near(self):
        self.scheduler.batch = dict(account_id=self.account, page_key=self.page, queue=[(self.ids[2], self.ts(1, '11:00'))], current=None,
                                    done=[], skipped=[], next_at=1e9, total=2)
        fb.enable(self.store, self.account, self.page, 3, now=self.now)
        self.send(self.ids[0])
        self.tick_on()
        self.assertEqual(self.asked, [])
        self.now = self.ts(0, '11:00')-fb.CHECK_EARLY_SECONDS
        self.scheduler.batch['next_at'] = self.clock+10000
        self.tick_on()
        self.assertEqual(self.asked, [[self.ids[0]]])
        self.scheduler.batch['next_at'] = 0
        self.tick_on(5)
        self.assertEqual(self.controller.fb_runs, {})  # The next video waits for the look.
        self.reply(seen=[self.ids[0]])
        self.tick_on(5)
        self.assertIn(self.ids[2], self.controller.fb_runs)

    def test_the_count_of_today_follows_what_facebook_has(self):
        self.send(*self.ids)
        rows = [self.store.get(ident) for ident in self.ids]
        label_of = lambda row: fb.label(self.store, row, self.now) or attempt_label(self.store, row)
        start = self.midnight()
        self.assertEqual(posts_today_text(rows, start, start+86400, label_of), '⏳ 2')
        self.tick_on()
        self.reply(seen=[self.ids[0]], missing=[self.ids[1]], unclear=[self.ids[2]])
        self.tick_on(fb.RECHECK_SECONDS+1)
        self.reply(missing=[self.ids[1]])
        self.assertEqual(posts_today_text(rows, start, start+86400, label_of), '✘ 1 · ⏳ 1')
        self.now = self.ts(0, '18:00')
        self.assertEqual(posts_today_text(rows, start, start+86400, label_of), '✔ 1 · ✘ 1')


class WorkerTests(unittest.TestCase):
    """The account's Chrome always answers, and only for its own profile."""
    close_under_lock = browser_fixture.FacebookBrowserTests.close_under_lock
    browse = browser_fixture.FacebookBrowserTests.browse

    def setUp(self):
        browser_fixture.FacebookBrowserTests.setUp(self)
        accounts = FacebookAccounts(self.temp.name)
        self.account, self.other = (accounts.add_account(name)['id'] for name in ('Nick chính', 'Nick phụ'))
        self.profile = accounts.profile_directory(self.account)

    def look(self, **change):
        command = dict(action='check_facebook_schedule', data_dir=self.temp.name, account_id=self.account, page_key='b'*32,
                       wanted=[dict(id='d'*32, body=CAPTIONS['v120'], at=time.time()+7200)])
        self.commands.put(dict(command, **change))
        self.assertEqual(self.browse(), 'finished')
        answers = [value for kind, value in self.messages if kind == 'fb_schedule_checked']
        self.assertEqual(len(answers), 1)
        return answers[0]

    def test_the_look_is_answered_with_what_was_seen(self):
        found = dict(seen=['d'*32], missing=[], other={}, unclear=[], picture='')
        with patch.object(checker, 'check', return_value=found) as check:
            self.assertEqual(self.look(), dict(found, account_id=self.account, page_key='b'*32, ok=True, message=''))
        self.assertEqual(check.call_args.args[2:4], (self.account, 'b'*32))

    def test_a_failure_is_answered_too(self):
        with patch.object(checker, 'check', side_effect=ValueError('Không thấy bài nào')):
            answer = self.look()
        self.assertEqual((answer['ok'], answer['page_key'], answer['message']), (False, 'b'*32, 'Không thấy bài nào'))

    def test_a_request_for_another_profile_or_without_posts_is_refused(self):
        with patch.object(checker, 'check') as check:
            self.assertFalse(self.look(account_id=self.other)['ok'])
            self.messages.clear()
            self.finished.clear()
            self.assertFalse(self.look(wanted=[])['ok'])
        check.assert_not_called()


class ChromeTests(unittest.TestCase):
    """The Quản lý Page tab's side: when Chrome is given the look, and what it does with the answer."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = tk.Tk()
        self.root.withdraw()
        self.studio = SimpleNamespace(data_dir=Path(self.temp.name), closing=False, closed=False, login_pending=False,
                                      campaign_busy=False, process=None)
        self.enterContext(patch('teodub.facebook_ui.create_page_bridge', return_value=Mock(enabled=False)))
        notebook = ttk.Notebook(self.root)
        self.tab = FacebookTab(notebook, self.studio)
        self.addCleanup(self.root.destroy)
        with patch('teodub.facebook_ui.simpledialog.askstring', return_value='Nick chính'):
            self.tab.add_account()
        self.account = self.tab.account_id
        self.page = self.tab.store.save_page(self.account, 'du lịch toàn cầu', 'https://www.facebook.com/profile.php?id=555', '555')['id']
        self.session = self.tab.sessions[self.account] = BrowserSession(self.account, 'Nick chính', opened=True)
        self.posts = [dict(id='d'*32, body=CAPTIONS['v120'], at=time.time()+7200)]

    def ask(self):
        return self.tab.check_facebook_schedule(self.account, self.page, self.posts)

    def test_an_idle_chrome_gets_the_look_and_stays_open_for_it(self):
        self.session.auto_close = True
        self.assertEqual(self.ask(), 'queued')
        command = self.session.commands.get_nowait()
        self.assertEqual((command['action'], command['account_id'], command['page_key'], command['wanted']),
                         ('check_facebook_schedule', self.account, self.page, self.posts))
        self.assertEqual(self.session.facebook_checks, 1)
        self.assertEqual(self.ask(), 'busy')
        with patch.object(self.tab, 'finish_browser') as close:
            self.assertFalse(self.tab.close_if_idle(self.account))
            close.assert_not_called()

    def test_chrome_busy_with_anything_else_is_not_disturbed(self):
        for change in (dict(opened=False), dict(loading_pages=True), dict(insights_running=1),
                       dict(post_actions=dict(r=dict(state='running')))):
            with self.subTest(**change):
                before = {name: getattr(self.session, name) for name in change}
                for name, value in change.items():
                    setattr(self.session, name, value)
                self.assertEqual(self.ask(), 'busy')
                for name, value in before.items():
                    setattr(self.session, name, value)
        with patch.object(self.tab, 'schedule_busy_within', return_value=True):  # A post falls due in a few minutes.
            self.assertEqual(self.ask(), 'busy')
        self.studio.closing = True
        self.assertEqual(self.ask(), 'busy')
        self.studio.closing = False
        self.assertTrue(self.session.commands.empty())

    def test_a_closed_chrome_is_opened_for_it_but_not_over_shopee(self):
        self.session.pending = self.session.opened = False

        def opened(url, account_id):
            self.tab.sessions[account_id] = BrowserSession(account_id, 'Nick chính')
            return True
        with patch.object(self.tab, 'open_browser', side_effect=opened) as browser, patch.object(self.tab, 'shopee_open', return_value=True):
            self.assertEqual(self.ask(), 'busy')
            browser.assert_not_called()
        with patch.object(self.tab, 'open_browser', side_effect=opened), patch.object(self.tab, 'shopee_open', return_value=False):
            self.assertEqual(self.ask(), 'queued')
        session = self.tab.sessions[self.account]
        self.assertTrue(session.auto_close)
        self.assertEqual(session.commands.get_nowait()['action'], 'check_facebook_schedule')
        self.session = self.tab.sessions[self.account] = BrowserSession(self.account, 'Nick chính', pending=False)
        with patch.object(self.tab, 'open_browser', return_value=False), patch.object(self.tab, 'shopee_open', return_value=False):
            self.assertEqual(self.ask(), 'failed')

    def test_the_answer_reaches_the_scheduler_and_chrome_may_close(self):
        self.ask()
        self.tab.get_page_scheduler().facebook = Mock(check_waiting=Mock(return_value=False))
        answer = dict(ok=True, account_id=self.account, page_key=self.page, seen=['d'*32])
        self.session.messages.put(('fb_schedule_checked', answer))
        with patch.object(self.tab, 'close_if_idle') as close:
            self.tab.poll()
        self.tab.get_page_scheduler().facebook.checked.assert_called_once_with(self.account, answer)
        self.assertEqual(self.session.facebook_checks, 0)
        close.assert_called_with(self.account)

    def test_chrome_closing_in_the_middle_is_told_to_the_scheduler(self):
        self.ask()
        self.tab.get_page_scheduler().facebook = Mock(check_waiting=Mock(return_value=False))
        self.session.messages.put(('done', None))
        self.tab.poll()
        (account, value), _ = self.tab.get_page_scheduler().facebook.checked.call_args
        self.assertEqual((account, value['ok']), (self.account, False))
        self.assertEqual(self.session.facebook_checks, 0)


if __name__ == '__main__':
    unittest.main()
