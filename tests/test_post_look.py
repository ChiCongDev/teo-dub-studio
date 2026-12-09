"""08/12/2026 owner ("tôi muốn sau mỗi lần đăng bài là nó kiểm tra 1 lần", approved "duyệt"): a few minutes after every post, whoever put it out,
Tèo looks on Facebook once: is the post on its Page, and does Facebook still have every post scheduled there?

What these tests check:
- Everything there → written down, nobody is disturbed.
- The post is not there → looked for again 15 minutes later; still not there → told, counted ✘, and NEVER posted again by itself.
- A scheduled post Facebook had is gone → told, with the button "Hẹn lại"; nothing is sent before the owner presses it, and then once.
- Facebook cannot be read → three tries, then "chưa kiểm tra được", nobody is disturbed.
- Tèo was closed, or this is its first run: the posts of the last 7 days are looked for.
- Posting goes first; the numbers read takes the look along; nothing in the schedule database changes.
Real schedules in a temp folder, Chrome's answers played by hand; real Chrome only over fixture pages (no Facebook, no user profile)."""
from datetime import datetime
import json
from pathlib import Path
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from teodub import after_post_numbers
from teodub import facebook_schedule_check as checker
from teodub import page_post_look as looks
from teodub import page_schedule_facebook as fb
from teodub.facebook_ui import BrowserSession, posts_today_text
from teodub.page_publish_settings import set_result_checks_enabled
from teodub.page_schedule import campaign_video_source
from teodub.page_schedule_recovery import attempt_label
from teodub.page_schedule_ui import PageSchedulePanel
from tests import test_facebook_schedule_check as check_fixture
from tests import test_facebook_schedule_resend as resend_fixture
from tests import test_page_insights as insights_fixture
from tests import test_page_wait_longer as stopped_fixture

CAPTIONS = ['', 'Con bạch tuộc khổng lồ này nặng hơn hai mươi ký', 'Quán mì trăm tuổi chỉ mở cửa lúc năm giờ sáng',
            'Ông chủ tiệm bánh thức dậy từ nửa đêm để nhào bột', 'Vì sao đàn kiến này chịu đi vòng quanh cả ngày',
            'Cả làng kéo nhau ra biển chỉ để xem con thuyền đó', 'Một tô phở bò mà có tới tám loại thịt khác nhau']
MINUTE = 60
# A list that draws only the rows on screen (each 400 pixels high).
ROWS_ON_SCREEN = '''<!doctype html><meta charset="utf-8"><body style="margin:0"><div id="box" style="position:relative"></div><script>
  window.clicks=0;document.addEventListener('click',()=>window.clicks++,true);
  const posts=POSTS,tall=400;box.style.height=posts.length*tall+'px';
  function draw(){box.innerHTML='';
    for(let i=Math.floor(scrollY/tall);i<posts.length&&i*tall<scrollY+innerHeight;i++){const d=document.createElement('div');
      d.style.cssText='position:absolute;height:'+tall+'px;top:'+i*tall+'px';
      d.innerHTML='<div>'+posts[i][0]+'</div><div>STATUS • Tomorrow at '+posts[i][1]+'</div>';box.append(d);}}
  addEventListener('scroll',draw);setTimeout(draw,DELAY);
</script>'''


def stamp(moment):
    return datetime.fromtimestamp(moment).astimezone().isoformat(timespec='seconds')


class LookBase(resend_fixture.ResendBase):
    def setUp(self):
        super().setUp()
        self.campaign = self.finished(6)
        self.alerts, self.lost, self.answer = [], [], 'queued'
        owner = self.controller.owner
        owner.post_look_notice = lambda title, text, closed: self.alerts.append(SimpleNamespace(title=title, text=text, closed=closed))
        owner.facebook_lost_notice = lambda title, text, choices, tail, again, closed: self.lost.append(
            SimpleNamespace(title=title, text=text, ids=[ident for ident, _ in choices], lines=[line for _, line in choices], again=again,
                            closed=closed))
        owner.check_facebook_schedule = lambda account, page, posts, **extra: self.asked.append(
            dict(extra, account=account, page=page, ids=[post['id'] for post in posts])) or self.answer
        self.look(61)

    def now(self):
        return time.time()+self.shift

    def own(self, number=1, ago=0, account=None, page=None, **change):
        """A post Tèo made itself, `ago` seconds before now."""
        account, page = account or self.account, page or self.page
        ident = self.store.create(account, page, campaign_video_source(self.root, self.campaign, number), CAPTIONS[number], '#x',
                                  time.time()+90000+number*600)['id']
        when = self.now()-ago
        self.store.update(ident, **dict(dict(state='submitted', phase='publish', attempted_at=stamp(when-90), finished_at=stamp(when),
                                             due_at=when-100, message='Đã gửi một lần tới Facebook.'), **change))
        return ident

    def waiting(self, number=1, seconds=3600, **change):
        """A post Facebook holds in its own schedule and Tèo has seen there."""
        ident = self.own(number, due_at=self.now()+seconds)
        fb.record_sent(self.store, self.store.get(ident), self.now()+seconds)
        self.scheduler._set(ident, **dict(dict(check='seen', checked_at=stamp(self.now()), numbers=True, sent_at=stamp(self.now()-60)),
                                          **change))
        return ident

    def told(self, found=(), absent=(), shown=(), waiting=(), unclear=(), trouble='', **more):
        self.reply(posted=dict(found=list(found), absent=list(absent), shown=list(shown), waiting=list(waiting), unclear=list(unclear),
                               problem=trouble), **more)

    def entry(self, ident):
        return looks.load(self.store)['rows'].get(ident, {})

    def label(self, ident):
        return PageSchedulePanel.row_state_label(SimpleNamespace(store=self.store, controller=self.controller), self.store.get(ident))

    def today(self, *idents):
        rows = [self.store.get(ident) for ident in idents]
        return posts_today_text(rows, self.now()-86400, self.now()+86400, lambda row: looks.label(self.store, row)
                                or fb.label(self.store, row, self.now()) or attempt_label(self.store, row))

    def posted_ids(self, index=-1):
        return [post['id'] for post in self.asked[index].get('posted', [])]


class PostTests(LookBase):
    def test_a_post_that_is_there_is_written_down_and_nobody_is_disturbed(self):
        ident = self.own()
        before = self.store.get(ident)
        self.assertEqual(self.label(ident), 'Đã gửi — chưa xác minh')
        self.look(looks.LOOK_SECONDS)
        self.assertEqual(self.asked, [])  # The numbers read takes it along (look_now); by itself it goes a little later.
        self.look(looks.ALONE_SECONDS+1)
        self.assertEqual(len(self.asked), 1)
        ask = self.asked[0]
        self.assertEqual((ask['account'], ask['page'], ask['ids']), (self.account, self.page, []))
        post = ask['posted'][0]
        self.assertEqual((post['id'], post['body'], post['at']), (ident, before['body'], None))
        self.assertLess(post['since'], post['until'])
        self.told(found=[ident])
        self.assertEqual(self.label(ident), 'Đã đăng — đã thấy trên Page')
        self.assertIn('Tèo đã thấy bài này trên Page', looks.message(self.store, before))
        self.assertEqual(self.today(ident), '✔ 1')
        self.assertEqual((self.notices, self.alerts, self.lost), ([], [], []))
        self.assertIn('thấy 1/1 bài vừa đăng trên Page', self.logs[-1])
        self.assertEqual(self.store.get(ident), before)  # Not a receipt: the schedule itself is as it was.
        for _ in range(4):
            self.look(1800)
        self.assertEqual(len(self.asked), 1)  # Once.

    def test_the_numbers_read_takes_the_look_along_after_three_minutes(self):
        ident = self.own()
        self.shift += looks.LOOK_SECONDS-5
        self.scheduler.look_now(self.account)
        self.assertEqual(self.asked, [])
        self.shift += 6
        self.scheduler.look_now('f'*32)  # Another account's numbers.
        self.assertEqual(self.asked, [])
        self.scheduler.look_now(self.account)
        self.assertEqual(self.posted_ids(), [ident])
        self.scheduler.look_now(self.account)
        self.look(120)
        self.assertEqual(len(self.asked), 1)  # One at a time.

    def test_a_post_that_is_not_there_is_looked_for_again_and_then_told_but_never_posted_again(self):
        ident = self.own()
        rows = len(self.store.list())
        self.look(300)
        self.told(absent=[ident])
        self.assertEqual((self.alerts, self.label(ident)), ([], 'Đã gửi — chưa xác minh'))  # Once is not enough: Facebook may be slow …
        self.assertIn('1 bài chưa thấy, 15 phút nữa xem lại', self.logs[-1])
        self.assertFalse(self.scheduler.check_waiting(self.account))  # … and Chrome need not stay open that long.
        self.look(14*MINUTE)
        self.assertEqual(len(self.asked), 1)
        self.look(2*MINUTE)
        self.assertEqual((len(self.asked), self.posted_ids()), (2, [ident]))
        self.told(absent=[ident])
        self.assertEqual(len(self.alerts), 1)
        alert = self.alerts[0]
        self.assertIn('chưa thấy bài trên Page', alert.title)
        for words in ('Fixture Page:', self.store.get(ident)['source']['label'], 'KHÔNG tự đăng lại', 'Xóa video'):
            self.assertIn(words, alert.text)
        self.assertEqual((self.label(ident), self.today(ident)), ('⚠ Chưa thấy trên Page', '✘ 1'))
        self.assertIn('không tự đăng lại', looks.message(self.store, self.store.get(ident)))
        for _ in range(5):
            self.look(3600)
        self.assertEqual((len(self.asked), len(self.alerts), self.calls, len(self.store.list())), (2, 1, [], rows))
        self.assertEqual((self.store.get(ident)['state'], self.controller.fb_runs, self.scheduler.resends), ('submitted', {}, []))

    def test_the_second_look_may_find_it(self):
        ident = self.own()
        self.look(300)
        self.told(absent=[ident])
        self.look(16*MINUTE)
        self.told(found=[ident])
        self.assertEqual((self.label(ident), self.alerts), ('Đã đăng — đã thấy trên Page', []))

    def test_facebook_that_cannot_be_read_is_tried_three_times_and_only_written_down(self):
        for name, answer in (('no answer', dict(ok=False, message='Mạng chậm')), ('the list failed', dict(trouble='Mạng chậm')),
                             ('not sure', dict())):
            with self.subTest(name):
                self.setUp()
                ident = self.own()
                for number in range(1, looks.TRIES+1):
                    self.look(301)
                    self.assertEqual(len(self.asked), number)
                    if answer.get('ok') is False:
                        self.reply(**answer)
                    else:
                        self.told(**answer)
                    self.assertEqual(self.entry(ident)['state'], 'unread' if number == looks.TRIES else '')
                for _ in range(3):
                    self.look(3600)
                self.assertEqual(len(self.asked), looks.TRIES)
                self.assertEqual((self.label(ident), self.today(ident)), ('Đã gửi — chưa kiểm tra được', '✔ 1'))
                self.assertEqual((self.notices, self.alerts, self.lost), ([], [], []))

    def test_a_caption_that_cannot_be_told_is_not_tried_again(self):
        ident = self.own()
        self.look(300)
        self.told(unclear=[ident])
        self.look(3600)
        self.assertEqual((len(self.asked), self.label(ident), self.alerts), (1, 'Đã gửi — chưa kiểm tra được', []))

    def test_chrome_that_cannot_be_opened_counts_and_a_busy_one_does_not(self):
        ident = self.own()
        self.answer = 'busy'
        for _ in range(10):
            self.look(60)
        self.assertGreater(len(self.asked), 3)
        self.assertEqual((self.entry(ident), self.scheduler.checking), ({}, {}))
        self.answer = 'failed'
        for _ in range(looks.TRIES):
            self.look(301)
        self.assertEqual(self.entry(ident)['state'], 'unread')

    def test_a_later_look_of_the_page_sets_it_right(self):
        first = self.own(1)
        self.look(300)
        self.told(absent=[first])
        self.look(16*MINUTE)
        self.told(absent=[first])
        second = self.own(2)
        self.look(300)
        self.assertEqual(self.posted_ids(), [second])  # The first is not waited for …
        self.assertIn((first, False), [(post['id'], post['proof']) for post in self.asked[-1]['proof']])  # … and proves nothing.
        self.told(found=[second], shown=[first])
        self.assertEqual(self.label(first), 'Đã đăng — đã thấy trên Page')
        self.assertEqual(looks.untold(self.store), [])

    def test_the_owner_is_reminded_until_the_window_is_answered(self):
        ident = self.own()
        self.look(300)
        self.told(absent=[ident])
        self.look(16*MINUTE)
        self.told(absent=[ident])
        self.restart()
        self.assertEqual(len(self.alerts), 2)  # Tèo was closed before it was read.
        self.alerts[-1].closed()
        self.restart()
        self.assertEqual(len(self.alerts), 2)

    def restart(self):
        self.scheduler = self.controller.facebook = fb.FacebookScheduler(self.controller)
        self.look(1)
        self.look(61)

    def test_a_second_absent_post_is_told_together_with_the_first(self):
        first, second = self.own(1), self.own(2)
        for _ in range(2):
            self.look(16*MINUTE)
            self.told(absent=[first, second])
        self.assertEqual(len(self.alerts), 1)
        self.alerts[0].closed()
        third = self.own(3)
        for _ in range(2):
            self.look(16*MINUTE)
            self.told(absent=[third])
        self.assertIn('Video 3', self.alerts[1].text)
        self.assertNotIn('Video 1', self.alerts[1].text)  # Read already.

    def test_a_window_about_many_posts_fits_on_the_screen(self):
        ids = [self.own(1, ago=3600), self.own(2)]
        with patch.object(fb, 'SHOWN_POSTS', 1):
            for _ in range(2):
                self.look(16*MINUTE)
                self.told(absent=ids)
        text = self.alerts[0].text
        for words in ('chưa thấy 2 bài', 'dưới đây là 1 bài mới nhất', 'Video 2'):
            self.assertIn(words, text)
        self.assertNotIn('Video 1', text)
        self.alerts[0].closed()
        self.assertEqual(looks.untold(self.store), [])


class WhichPostsTests(LookBase):
    def test_the_first_run_looks_for_the_posts_of_the_last_seven_days_in_one_visit(self):
        day = 86400
        old, week, yesterday = self.own(1, ago=9*day), self.own(2, ago=6*day), self.own(3, ago=day)
        removed, unsent, untouched = self.own(4, ago=day), self.own(5, ago=day, state='needs_attention', phase='prepare', finished_at=''), None
        self.controller.remove_many(self.store.removal_preview([removed], account_id=self.account, page_key=self.page),
                                    account_id=self.account, page_key=self.page)
        self.assertFalse(looks.path(self.store).exists())
        self.restart()
        self.assertEqual((len(self.asked), self.posted_ids()), (1, [week, yesterday]))
        proof = {post['id']: post['proof'] for post in self.asked[0]['proof']}
        self.assertEqual(proof, {old: True})  # The list is recognized by older posts; a removed or unsent one is no proof.
        self.told(found=[yesterday], absent=[week])
        self.assertEqual((self.label(yesterday), self.label(week)), ('Đã đăng — đã thấy trên Page', 'Đã gửi — chưa xác minh'))
        self.assertIsNone(looks.label(self.store, self.store.get(old)))

    restart = PostTests.restart

    def test_a_post_made_while_teo_was_closed_is_looked_for_when_it_opens(self):
        ident = self.waiting(1, seconds=3600)
        self.shift += 5*3600
        self.restart()
        self.assertEqual((self.posted_ids(), self.asked[-1]['posted'][0]['at']), ([ident], float(self.item(ident)['at'])))

    def test_a_post_that_stopped_before_its_click_is_not_looked_for_and_one_after_it_is(self):
        scope = stopped_fixture.LateStopTests('test_it_still_needs_both_confirmations')
        scope.setUp()
        self.addCleanup(scope.doCleanups)
        late, sent, unclear = scope.stopped('a'*32), scope.stopped('b'*32, up_to='processing'), scope.stopped('c'*32, up_to='submitting')
        events = scope.store.activity.events
        with patch.object(scope.store.activity, 'events', side_effect=events) as read:
            posts = [looks.describe(scope.store, row, None) for row in (late, sent, unclear)]
            self.assertEqual([post and post['id'] for post in posts], [None, sent['id'], unclear['id']])
            self.assertGreater(posts[1]['until'], time.time()-60)  # Looked for from its click on.
            count = read.call_count
            looks.describe(scope.store, late, None)
            self.assertEqual(read.call_count, count)  # Known by now: not read at every look.
        found = looks.due(scope.store, time.time()+400)
        self.assertEqual({post['id'] for posts in found.values() for post in posts}, {sent['id'], unclear['id']})
        looks.record(scope.store, found[(scope.account, scope.page)], dict(found=[sent['id']], absent=[unclear['id']]), time.time())
        self.assertEqual([looks.label(scope.store, row) for row in (late, sent, unclear)], [None, 'Đã đăng — đã thấy trên Page', None])
        self.assertEqual(attempt_label(scope.store, sent), 'Chưa xác minh đã đăng')

    def test_a_facebook_send_that_ended_unclear_is_looked_for_after_its_own_time(self):
        scope = stopped_fixture.LateStopTests('test_it_still_needs_both_confirmations')
        scope.setUp()
        self.addCleanup(scope.doCleanups)
        row = scope.stopped('b'*32, up_to='processing')
        at = time.time()+7200
        with patch.object(looks, '_scheduled_for', return_value=at):
            post = looks.describe(scope.store, row, None)
            self.assertEqual((post['until'], post['at']), (at, at))
            self.assertEqual(looks.due(scope.store, time.time()+3600), {})

    def test_a_post_with_a_receipt_needs_no_look_unless_facebook_holds_others(self):
        ident = self.own(1, state='published')
        self.look(looks.ALONE_SECONDS+1)
        self.assertEqual((self.asked, self.entry(ident)['state']), ([], 'seen'))
        self.assertEqual(self.label(ident), 'Đã xác nhận đăng')
        held, other = self.waiting(2, seconds=7200), self.own(3, state='published')
        self.look(looks.ALONE_SECONDS+1)
        self.assertEqual((len(self.asked), self.asked[0]['ids'], 'posted' in self.asked[0]), (1, [held], False))
        self.reply(seen=[held])
        self.assertEqual(self.entry(other)['state'], 'seen')

    def test_a_page_the_owner_removed_from_teo_is_not_visited(self):
        self.own()
        with patch.object(self.store.activity, 'page', side_effect=ValueError('Page không còn')):
            self.look(400)
        self.assertEqual(self.asked, [])

    def test_posts_of_several_accounts_are_looked_for_one_account_after_another(self):
        account = self.accounts.add_account('Fixture B')['id']
        page = self.accounts.save_page(account, 'Trang B', 'facebook.com/profile.php?id=200', '200')['id']
        first, second = self.own(1), self.own(2, account=account, page=page)
        self.look(400)
        self.look(60)
        self.assertEqual(len(self.asked), 1)
        begun = self.asked[0]['account']
        self.scheduler.checked(begun, dict(ok=True, page_key=self.asked[0]['page'], posted=dict(found=[first, second])))
        self.look(60)
        self.assertEqual({ask['account'] for ask in self.asked}, {self.account, account})

    def test_a_block_being_sent_goes_first(self):
        ident = self.own()
        fb.set_status(self.store, self.account, self.page, 'ok', '')
        self.scheduler.batch = dict(account_id=self.account, page_key=self.page, queue=[('x'*32, 1)], current=None, done=[], skipped=[],
                                    next_at=1e12, total=2)
        self.look(600)
        self.assertEqual(self.asked, [])
        self.scheduler.batch = None
        fb.set_status(self.store, self.account, self.page, 'ok', '', retry_at=1e12)
        self.look(60)
        self.assertEqual(self.posted_ids(), [ident])

    def test_chrome_stays_open_for_a_look_that_comes_soon(self):
        self.own()
        self.assertFalse(self.scheduler.check_waiting(self.account))  # Its numbers keep Chrome meanwhile.
        self.shift += 60
        self.assertTrue(self.scheduler.check_waiting(self.account))
        self.assertFalse(self.scheduler.check_waiting('f'*32))

    def test_teo_closing_starts_no_look(self):
        self.own()
        self.controller.owner.studio.closing = True
        self.look(600)
        self.scheduler.look_now(self.account)
        self.assertEqual(self.asked, [])

    def test_a_schedule_posted_the_usual_way_end_to_end(self):
        set_result_checks_enabled(self.root, False)
        ident = self.store.create(self.account, self.page, campaign_video_source(self.root, self.campaign, 1), CAPTIONS[1], '#x',
                                  time.time()+3600)['id']
        self.controller.start(ident)
        self.store.update(ident, due_at=time.time()-5)
        self.run_to('prepare', 1)
        self.prepared(self.store.get(ident), None)
        self.run_to('publish', 1)
        self.sent(self.store.get(ident))
        self.tick()
        self.assertEqual(self.store.get(ident)['state'], 'submitted')
        self.assertNotIn(ident, fb.load(self.store)['rows'])
        self.shift = looks.LOOK_SECONDS+looks.ALONE_SECONDS+5
        self.look(60)
        self.assertEqual(self.posted_ids(), [ident])
        self.told(found=[ident])
        self.assertEqual(self.label(ident), 'Đã đăng — đã thấy trên Page')


class FacebookPostTests(LookBase):
    """Posts Facebook puts out from its own schedule."""

    def test_after_its_time_it_is_looked_for_on_the_page(self):
        ident = self.waiting(1, seconds=600)
        self.look(500)
        self.assertEqual(self.asked, [])
        self.look(101)
        self.assertEqual(fb.label(self.store, self.store.get(ident), self.now()), fb.POSTED_LABEL)
        self.look(looks.LOOK_SECONDS+looks.ALONE_SECONDS)
        self.assertEqual(self.posted_ids(), [ident])
        since = self.asked[0]['posted'][0]['since']
        self.assertAlmostEqual(since, datetime.fromisoformat(self.item(ident)['sent_at']).timestamp())  # It cannot have been out before.
        self.told(found=[ident])
        self.assertEqual((self.label(ident), self.today(ident)), ('Đã đăng — đã thấy trên Page', '✔ 1'))

    def test_not_there_because_facebook_still_holds_it_is_told_so(self):
        ident = self.waiting(1, seconds=60)
        for _ in range(2):
            self.look(17*MINUTE)
            self.told(absent=[ident], waiting=[ident])
        self.assertIn('còn nằm trong mục Nội dung đã lên lịch, đừng đăng lại', self.alerts[0].text)
        row = self.store.get(ident)
        self.assertIn('Đừng đăng lại', looks.message(self.store, row))
        self.assertNotIn('Xóa video', looks.message(self.store, row))
        self.assertEqual((self.label(ident), self.today(ident)), ('⚠ Chưa thấy trên Page', '✘ 1'))

    def test_it_is_never_scheduled_or_posted_again(self):
        ident = self.waiting(1, seconds=60)
        for _ in range(2):
            self.look(17*MINUTE)
            self.told(absent=[ident])
        for _ in range(4):
            self.look(1800)
        self.assertEqual((self.calls, self.scheduler.resends, len(self.asked), self.store.get(ident)['state']), ([], [], 2, 'submitted'))

    def test_one_not_read_says_so(self):
        ident = self.waiting(1, seconds=60)
        self.shift += 400
        for _ in range(looks.TRIES):
            self.look(301)
            self.told(trouble='Mạng chậm')
        self.assertEqual((self.label(ident), self.today(ident)), ('Đã qua giờ hẹn Facebook — chưa kiểm tra được', '✔ 1'))

    def test_one_already_called_missing_is_not_looked_for_but_set_right_when_it_shows(self):
        gone = self.waiting(1, seconds=60, check='missing', resend='no')
        self.look(600)
        self.assertEqual(self.asked, [])
        other = self.own(2)
        self.look(300)
        self.assertEqual(self.posted_ids(), [other])
        self.told(found=[other], shown=[gone])
        self.assertEqual(self.label(gone), fb.POSTED_LABEL)


class HeldPostTests(LookBase):
    """The posts Facebook holds for later: still all there?"""

    def after_a_post(self, number=6):
        ident = self.own(number)
        self.look(300)
        return ident

    def test_all_there_changes_nothing(self):
        held = [self.waiting(1, 7200), self.waiting(2, 9000)]
        before = {ident: self.item(ident) for ident in held}
        out = self.after_a_post()
        self.assertEqual(sorted(self.asked[0]['ids']), sorted(held))
        self.told(found=[out], seen=held)
        self.assertEqual({ident: dict(self.item(ident), checked_at='', shown_at='') for ident in held},
                         {ident: dict(item, checked_at='', shown_at='', tries=0, misses=0) for ident, item in before.items()})
        self.assertEqual((self.notices, self.alerts, self.lost), ([], [], []))
        self.assertIn('Facebook có 2/2 bài', ' '.join(self.logs))
        self.assertIn('✔ Facebook có đủ 2 bài', fb.note(self.store, self.account, self.page, self.now()))

    def test_a_post_whose_time_is_near_is_left_out(self):
        self.waiting(1, seconds=300+fb.CHECK_LEAD_SECONDS-60)
        self.after_a_post()
        self.assertEqual(self.asked[0]['ids'], [])

    def lose(self, seconds=7200):
        """A post Facebook had, not there twice."""
        ident = self.waiting(1, seconds)
        out = self.after_a_post()
        self.told(found=[out], missing=[ident])
        self.assertEqual((self.item(ident)['check'], self.lost), ('doubt', []))  # Once is not enough …
        self.assertTrue(self.scheduler.check_waiting(self.account))
        self.look(fb.RECHECK_SECONDS+1)
        self.assertEqual(self.asked[-1]['ids'], [ident])
        self.reply(missing=[ident])  # … twice is.
        return ident

    def test_one_that_is_gone_is_told_with_the_button_and_nothing_is_sent_by_itself(self):
        ident = self.lose()
        self.assertEqual(len(self.lost), 1)
        self.assertEqual(self.lost[0].ids, [ident])
        self.assertIn('Fixture Page — ', self.lost[0].lines[0])
        self.assertIn('KHÔNG tự đăng', self.lost[0].text)
        self.assertTrue(self.label(ident).startswith('⚠ Facebook KHÔNG CÒN bài này (hẹn '))
        self.assertEqual(self.today(ident), '✘ 1')
        self.assertIn('Facebook đang thiếu 1 bài', fb.note(self.store, self.account, self.page, self.now()))
        self.assertIn('Nếu anh tự xóa hoặc sửa', self.store.get(ident)['message'])
        self.assertIsNone(fb.held(self.store, self.store.get(ident)))
        count = len(self.asked)
        for _ in range(8):
            self.look(600)
        self.assertEqual((len(self.asked), self.calls, self.scheduler.resends, self.store.get(ident)['state']), (count, [], [], 'submitted'))
        self.look(7200)  # Its time is over.
        self.assertTrue(self.label(ident).startswith('⚠ Facebook KHÔNG CÒN bài này'))  # Never "Đã đăng".

    def test_found_at_the_second_look_nothing_is_told(self):
        ident = self.waiting(1, 7200)
        out = self.after_a_post()
        self.told(found=[out], missing=[ident])
        self.look(fb.RECHECK_SECONDS+1)
        self.reply(seen=[ident])
        self.assertEqual((self.item(ident)['check'], self.item(ident)['was_seen'], self.lost), ('seen', False, []))

    def test_gone_once_and_too_close_for_a_second_look_is_told(self):
        ident = self.waiting(1, seconds=300+fb.CHECK_LEAD_SECONDS+60)
        out = self.after_a_post()
        self.told(found=[out], missing=[ident])
        self.look(90)
        self.assertEqual((self.item(ident)['check'], [item.ids for item in self.lost]), ('lost', [[ident]]))

    def test_back_again_is_seen(self):
        ident = self.lose()
        out = self.after_a_post(5)
        self.told(found=[out], seen=[ident])
        self.assertTrue(fb.label(self.store, self.store.get(ident), self.now()).startswith('Đã hẹn trên Facebook'))

    def test_the_button_has_it_scheduled_again_once_after_one_more_look(self):
        ident = self.missing_the_real_way()
        self.lost[0].closed()
        self.lost[0].again([ident])
        self.assertIn('Tèo đang tự hẹn lại', fb.label(self.store, self.store.get(ident), self.now()))
        self.look(3)
        self.assertEqual(self.asked[-1]['again'], [ident])
        self.assertEqual(self.clicks(), 1)
        self.reply(missing=[ident], published=self.NOT_POSTED)
        new = self.fresh(ident)
        self.assertEqual((new['state'], new['due_at'], self.store.get(ident)['state']), ('armed', self.at, 'removed'))
        self.assertTrue(self.store.resent(ident))

    def test_the_button_sends_nothing_when_the_post_is_there_after_all(self):
        ident = self.missing_the_real_way()
        self.lost[0].again([ident])
        self.look(3)
        self.reply(missing=[ident], published=dict(found=[ident], covered=True))
        self.assertEqual((self.clicks(), self.store.get(ident)['state']), (1, 'submitted'))

    def missing_the_real_way(self):
        """As `lose`, with a post that really went through Tèo's steps (one "Lên lịch" click)."""
        ident = self.clicked(1)
        self.look(61)
        self.reply(seen=[ident])
        out = self.after_a_post()
        self.told(found=[out], missing=[ident])
        self.look(fb.RECHECK_SECONDS+1)
        self.reply(missing=[ident])
        self.controller.remove_many(self.store.removal_preview([out], account_id=self.account, page_key=self.page),
                                    account_id=self.account, page_key=self.page)
        self.assertEqual(self.lost[0].ids, [ident])
        return ident

    def test_the_button_is_refused_for_one_scheduled_again_before_or_too_close(self):
        ident = self.lose()
        with patch.object(self.store, 'resent', return_value=True):
            self.lost[0].again([ident])
        self.assertIn('chưa hẹn lại được', self.notices[-1][0])
        self.assertIn('Xóa video', self.notices[-1][1])
        self.shift = float(self.item(ident)['at'])-time.time()-300
        self.lost[0].again([ident])
        self.assertEqual((len(self.notices), self.item(ident)['check']), (2, 'lost'))

    def test_the_owner_is_reminded_until_the_window_is_answered(self):
        ident = self.lose(seconds=86400)
        PostTests.restart(self)
        self.assertEqual([item.ids for item in self.lost], [[ident], [ident]])
        self.lost[-1].closed()
        PostTests.restart(self)
        self.assertEqual(len(self.lost), 2)

    def test_a_list_that_cannot_be_read_leaves_them_as_they_were_and_is_tried_three_times(self):
        held = self.waiting(1, 86400)
        out = self.after_a_post()
        self.told(found=[out], problem='Không thấy bài nào trong mục Nội dung đã lên lịch')
        self.assertEqual((self.entry(out)['state'], self.item(held)['check']), ('seen', 'seen'))
        for number in range(2, looks.TRIES+1):
            self.look(looks.RETRY_SECONDS+1)
            self.assertEqual((len(self.asked), self.asked[-1]['ids'], 'posted' in self.asked[-1]), (number, [held], False))
            self.reply(ok=False, message='Mạng chậm')
        for _ in range(3):
            self.look(1800)
        self.assertEqual((len(self.asked), self.item(held)['check']), (looks.TRIES, 'seen'))
        self.assertEqual((self.notices, self.alerts, self.lost), ([], [], []))
        self.assertIn('lần xem gần nhất chưa đọc được', fb.note(self.store, self.account, self.page, self.now()))
        again = self.after_a_post(5)
        self.told(found=[again], seen=[held])
        self.assertNotIn('chưa đọc được', fb.note(self.store, self.account, self.page, self.now()))

    def test_the_published_list_failing_does_not_cost_the_scheduled_one(self):
        held = self.waiting(1, 7200)
        out = self.after_a_post()
        self.told(trouble='Mạng chậm', missing=[held])
        self.assertEqual((self.entry(out)['tries'], self.item(held)['check']), (1, 'doubt'))

    def test_one_never_read_before_and_not_there_now_is_told_too_and_not_sent_by_itself(self):
        held = self.waiting(1, 86400, check='unread')
        out = self.after_a_post()
        self.told(found=[out], missing=[held])
        self.assertEqual((self.item(held)['check'], self.lost), ('doubt', []))
        self.look(fb.RECHECK_SECONDS+1)
        self.reply(missing=[held])
        self.assertEqual((self.item(held)['check'], [item.ids for item in self.lost]), ('lost', [[held]]))
        for _ in range(4):
            self.look(600)
        self.assertEqual((self.calls, self.scheduler.resends, self.store.get(held)['state']), ([], [], 'submitted'))

    def test_many_are_told_in_windows_that_fit_on_the_screen(self):
        held = [self.waiting(number, 7200+number*600) for number in (1, 2, 3)]
        out = self.after_a_post()
        self.told(found=[out], missing=held)
        self.look(fb.RECHECK_SECONDS+1)
        with patch.object(fb, 'SHOWN_POSTS', 2):
            self.reply(missing=held)
            self.assertEqual([item.ids for item in self.lost], [held[:2]])
            self.assertIn('còn 1 bài nữa', self.lost[0].text)
            self.lost[0].closed()
            self.assertEqual([item.ids for item in self.lost], [held[:2], held[2:]])
            self.lost[1].closed()
        self.assertEqual(len(self.lost), 2)

    def test_another_time_on_facebook_is_told_once(self):
        held = self.waiting(1, 86400)
        for number in (6, 5, 4):
            out = self.after_a_post(number)
            self.told(found=[out], other={held: '12:34'})
        self.assertEqual(len(self.notices), 1)
        self.assertIn('Facebook ghi 12:34', self.notices[0][1])

    def test_one_never_read_before_is_seen_now(self):
        held = self.waiting(1, 86400, check='unread')
        out = self.after_a_post()
        self.told(found=[out], seen=[held])
        self.assertEqual(self.item(held)['check'], 'seen')
        self.assertIn('Đã hẹn trên Facebook', self.store.get(held)['message'])


class FileTests(LookBase):
    def test_a_broken_file_reads_as_empty_and_a_recovered_schedule_starts_anew(self):
        ident = self.own()
        looks.path(self.store).write_text('{broken', encoding='utf-8')
        self.assertEqual(looks.load(self.store), dict(rows={}, lists={}))
        self.look(300)
        self.told(found=[ident])
        self.assertEqual(json.loads(looks.path(self.store).read_text(encoding='utf-8'))['rows'][ident]['state'], 'seen')
        row = dict(self.store.get(ident), post_id='0'*32)  # The same schedule with another post.
        self.assertIsNone(looks.label(self.store, row))

    def test_two_changes_in_one_clock_tick_are_both_read(self):
        import os
        ident = self.own()
        post = looks.describe(self.store, self.store.get(ident), None)
        for tries in (1, 2):
            looks.record(self.store, [post], None, self.now())
            os.utime(looks.path(self.store), ns=(10**18, 10**18))
            self.assertEqual(self.entry(ident)['tries'], tries)

    def test_the_table_shows_what_was_seen(self):
        ident = self.own()
        looks.record(self.store, [looks.describe(self.store, self.store.get(ident), None)], dict(found=[ident]), self.now())
        row = self.store.get(ident)
        self.assertRegex(looks.message(self.store, row), r'^Tèo đã thấy bài này trên Page \(xem lúc \d\d:\d\d \d\d/\d\d\)\.$')
        self.assertEqual(looks.message(self.store, dict(row, state='removed')), None)


class ReaderTests(unittest.TestCase):
    """The Page's published posts, in real Chrome over fixture pages."""
    setUpClass = check_fixture.ReadListTests.__dict__['setUpClass']
    tearDownClass = check_fixture.ReadListTests.__dict__['tearDownClass']
    open = check_fixture.ReadListTests.open
    TARGET = dict(name='du lịch toàn cầu', url='https://www.facebook.com/profile.php?id=555', page_id='555')

    def post(self, number, moment=None, **more):
        """The post with caption `number`; the higher the number the newer."""
        moment = number*10000 if moment is None else moment
        return dict(dict(id=str(number), body=CAPTIONS[number]+' 😱\n\n#x', since=moment, until=moment+100, at=None), **more)

    def page(self, *numbers, status='Published'):
        return self.open(*[(CAPTIONS[number]+' 😱 #x', '8:00 PM') for number in numbers], status=status)  # On one line.

    def test_every_post_of_a_week_is_found_while_the_list_scrolls(self):
        tab = self.page(6, 5, 4, 3, 2, 1)
        started = time.monotonic()
        result = checker.read_published(tab, [self.post(n) for n in (2, 3, 4, 5, 6)], [self.post(1)])
        self.assertEqual(sorted(result['found']), ['2', '3', '4', '5', '6'])
        self.assertEqual(result['absent'], [])
        self.assertLess(time.monotonic()-started, 20)  # No longer than needed.
        self.assertEqual((tab.evaluate('window.clicks'), self.addresses[0]), (0, checker.PUBLISHED_URLS[0]))

    def test_posts_looked_for_prove_each_other(self):
        tab = self.page(6, 4, 3, 2)
        result = checker.read_published(tab, [self.post(n) for n in (2, 3, 4, 5, 6)], [])
        self.assertEqual((sorted(result['found']), result['absent']), (['2', '3', '4', '6'], ['5']))

    def test_a_post_that_may_be_absent_itself_proves_nothing(self):
        tab = self.page(3)
        with patch.object(checker, 'WAIT_SECONDS', 2), patch.object(checker, 'MORE_SECONDS', 0):
            result = checker.read_published(tab, [self.post(5)], [self.post(3, proof=False)])
        self.assertEqual((result['absent'], result['shown']), ([], ['3']))

    def test_a_long_list_is_gone_through_again_before_a_post_is_called_absent(self):
        with patch.object(check_fixture, 'PAGE', ROWS_ON_SCREEN):
            for rows, found, absent in (((6, 5, 4, 3, 2, 1), ['4'], []), ((6, 5, 3, 2, 1), [], ['4'])):
                tab = self.page(*rows)
                result = checker.read_published(tab, [self.post(4)], [self.post(2), self.post(1)])
                self.assertEqual((result['found'], result['absent']), (found, absent))
                self.assertEqual(tab.evaluate('window.clicks'), 0)

    def test_and_before_a_scheduled_one_is_called_missing(self):
        others = [(CAPTIONS[number], '8:00 AM') for number in (1, 2, 3)]
        for middle, missing in (([('v119', '11:00 AM')], []), ([], ['v119'])):
            with patch.object(check_fixture, 'PAGE', ROWS_ON_SCREEN), patch.object(checker, 'WAIT_SECONDS', 3):
                tab = self.open(*others[:2], *middle, others[2], ('v62', '8:00 PM'))
                result = checker.read_list(tab, check_fixture.wanted('v119', 'v62'))
            self.assertEqual((result['missing'], 'v62' in result['seen']), (missing, True))

    def test_posts_still_marked_scheduled_do_not_count(self):
        tab = self.page(5, 2, 1, status='Scheduled')
        with patch.object(checker, 'WAIT_SECONDS', 2):
            result = checker.read_published(tab, [self.post(5)], [self.post(2), self.post(1)])
        self.assertEqual((result['found'], result['absent'], result['shown']), ([], [], []))

    def test_captions_that_cannot_be_told_apart_say_nothing(self):
        tab = self.page(5)
        twin, short = self.post(5, 70000, id='twin'), dict(self.post(4), body='Ngon')
        with patch.object(checker, 'WAIT_SECONDS', 2):
            result = checker.read_published(tab, [self.post(5), short], [twin])
        self.assertEqual((result['found'], result['absent'], sorted(result['unclear'])), ([], [], ['4', '5']))

    def visit(self, wanted=(), posted=(), proof=(), **options):
        with patch('teodub.page_activity.PageActivity') as activity, patch('teodub.facebook_page_identity.ensure_page_actor'), \
                patch('teodub.facebook_page_identity.verify_page_actor') as self.verify, \
                patch.object(checker, '_picture', return_value='x.png') as self.picture, patch.object(checker, 'WAIT_SECONDS', 3):
            activity.return_value.page.return_value = self.TARGET
            return checker.check(self.context, 'x', 'a'*32, 'b'*32, list(wanted), posted=list(posted), proof=list(proof), **options)

    def opened(self):
        return [url for url in self.addresses if 'content_library' in url]

    def test_a_post_that_is_there_costs_one_list(self):
        self.page(5)
        said = []
        result = self.visit(posted=[self.post(5)], progress=said.append)
        self.assertEqual((result['posted']['found'], result['picture'], result['missing']), (['5'], '', []))
        self.assertEqual(self.opened(), [checker.PUBLISHED_URLS[0]])
        self.verify.assert_not_called()
        self.assertEqual(said, ['Đang xem bài vừa đăng trên Page du lịch toàn cầu…'])
        self.assertEqual(len([page for page in self.context.pages if 'content_library' in page.url]), 0)  # Its tab is closed.

    def test_a_post_that_is_absent_has_the_page_checked_again_and_a_picture(self):
        self.page(2, 1)
        result = self.visit(posted=[self.post(5)], proof=[self.post(2), self.post(1)])
        self.assertEqual((result['posted']['absent'], result['picture']), (['5'], 'x.png'))
        self.verify.assert_called_once()
        self.verify.side_effect = ValueError('Danh tính Facebook đã đổi')

    def test_a_facebook_post_not_out_yet_is_found_waiting(self):
        self.page(5, 2, 1, status='Scheduled')
        later = check_fixture.at(20, 0)
        result = self.visit(posted=[self.post(5, at=later)], proof=[self.post(2), self.post(1)])
        self.assertEqual((result['posted']['found'], result['posted']['waiting']), ([], ['5']))
        self.assertEqual((result['seen'], result['other'], result['missing']), ([], {}, []))  # Not one of the posts still to come.
        self.assertEqual(self.opened()[-1], checker.LIST_URL)

    def test_a_list_that_fails_does_not_cost_the_other(self):
        self.page(5)
        held = [dict(id='h', body=CAPTIONS[1], at=check_fixture.at(8, 0), since=0)]
        with patch.object(checker, 'read_list', side_effect=ValueError('Không thấy bài nào')):
            result = self.visit(wanted=held, posted=[self.post(5)])
            self.assertEqual((result['problem'], result['posted']['found'], result['missing']), ('Không thấy bài nào', ['5'], []))
        with patch.object(checker, 'read_published', side_effect=ValueError('Mạng chậm')), \
                patch.object(checker, 'read_list', return_value=dict(seen=['h'], other={}, missing=[], unclear=[])):
            result = self.visit(wanted=held, posted=[self.post(5)])
            self.assertEqual((result['seen'], result['problem'], result['posted']['problem'], result['posted']['found']),
                             (['h'], '', 'Mạng chậm', []))
        for failing in (dict(wanted=held), dict(posted=[self.post(5)]), dict(wanted=held, posted=[self.post(5)])):
            with self.subTest(**failing), patch.object(checker, 'read_list', side_effect=ValueError('Mạng chậm')), \
                    patch.object(checker, 'read_published', side_effect=ValueError('Mạng chậm')), \
                    self.assertRaisesRegex(ValueError, 'Mạng chậm'):
                self.visit(**failing)

    def test_stopping_teo_stops_the_look(self):
        import threading
        from teodub.common import Cancelled
        self.page(5)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Cancelled):
            self.visit(posted=[self.post(5)], finished=stop)


class PassingOnTests(unittest.TestCase):
    """From the scheduler to Chrome."""
    close_under_lock = check_fixture.WorkerTests.close_under_lock
    browse = check_fixture.WorkerTests.browse
    setUp = check_fixture.WorkerTests.setUp
    look = check_fixture.WorkerTests.look
    POSTED = [dict(id='e'*32, body=CAPTIONS[1], since=1.0, until=2.0, at=None)]

    def test_the_worker_passes_the_posts_to_the_reader(self):
        proof = [dict(id='f'*32, body=CAPTIONS[2], until=1.0, proof=True)]
        with patch.object(checker, 'check', return_value=dict(seen=[], posted=dict(found=['e'*32]))) as check:
            answer = self.look(wanted=[], posted=self.POSTED, proof=proof)  # Nothing scheduled there: only the post.
        self.assertTrue(answer['ok'])
        self.assertEqual((check.call_args.kwargs['posted'], check.call_args.kwargs['proof']), (self.POSTED, proof))

    def test_broken_requests_are_refused(self):
        for posted, proof in (([dict(id='e'*32, body='x')], []), ([dict(id='e'*32, since=1)], []), ([], [dict(id='e', body='x')]), ('x', [])):
            with self.subTest(posted=posted, proof=proof), patch.object(checker, 'check') as check:
                self.messages.clear()
                self.finished.clear()
                self.assertFalse(self.look(posted=posted, proof=proof)['ok'])
                check.assert_not_called()


class NumbersTests(insights_fixture.InsightUITests):
    def run(self, result=None):  # Only the tests below, not the inherited ones.
        if self._testMethodName.startswith('test_look_'):
            return super().run(result)
        return unittest.TestResult() if result is None else result

    def scheduler(self):
        controller = self.tab.get_page_scheduler()
        controller.facebook = Mock(check_waiting=Mock(return_value=False))
        return controller.facebook

    def test_look_comes_first_and_the_numbers_right_after_it_in_the_same_chrome(self):
        account, row = self.page()
        posted = [dict(id='e'*32, body=CAPTIONS[1], since=1.0, until=2.0, at=None)]
        self.scheduler().look_now.side_effect = lambda account_id: self.tab.check_facebook_schedule(account_id, row['id'], [], posted=posted)
        self.tab.after_page_published(account, row['id'])
        commands = [self.session.commands.get_nowait() for _ in range(2)]
        self.assertEqual([command['action'] for command in commands], ['check_facebook_schedule', 'read_insights'])
        self.assertEqual((commands[0]['wanted'], commands[0]['posted']), ([], posted))
        self.assertFalse(self.tab.close_if_idle(account))

    def test_look_opens_a_closed_chrome_only_once(self):
        account, row = self.page()
        del self.tab.sessions[account]
        opened = BrowserSession(account, 'Tài khoản chính')
        self.scheduler().look_now.side_effect = lambda account_id: self.tab.check_facebook_schedule(account_id, row['id'], [], posted=[{}])
        with patch.object(self.tab, 'open_browser',
                          side_effect=lambda *a, **k: self.tab.sessions.__setitem__(account, opened) or True) as browser, \
                patch.object(self.tab, 'shopee_open', return_value=False):
            self.tab.after_page_published(account, row['id'])
        browser.assert_called_once()
        self.assertEqual([opened.commands.get_nowait()['action'] for _ in range(2)], ['check_facebook_schedule', 'read_insights'])
        self.assertTrue(opened.auto_close)

    def test_look_that_fails_never_gets_in_the_way_of_the_numbers(self):
        account, row = self.page()
        self.scheduler().look_now.side_effect = RuntimeError('hỏng')
        self.tab.after_page_published(account, row['id'])
        self.assertEqual(self.session.commands.get_nowait()['action'], 'read_insights')
        log = (Path(self.studio.data_dir)/'page-publishing'/'chrome-log.txt').read_text(encoding='utf-8')
        self.assertIn('Kiểm tra sau khi đăng: chưa vào xem được: hỏng', log)
        self.assertTrue(after_post_numbers.waiting(self.studio.data_dir, account))


class WindowTests(unittest.TestCase):
    setUp = check_fixture.ChromeTests.setUp

    def labels(self, window):
        found, todo = [], [window]
        while todo:
            widget = todo.pop()
            todo.extend(widget.winfo_children())
            if isinstance(widget, (tk.ttk.Label, tk.ttk.Checkbutton)):
                found.append(str(widget.cget('text')))
        return found

    def test_a_message_to_answer_is_not_replaced_by_the_usual_ones(self):
        closed = Mock()
        window = self.tab.post_look_notice('Kiểm tra sau khi đăng', 'Chưa thấy Video 1', closed)
        other = self.tab.facebook_schedule_notice('Hẹn giờ đăng trên Facebook — thiếu video', 'thiếu 2 video')
        self.assertTrue(window.winfo_exists() and other.winfo_exists())
        self.assertIsNone(window.grab_current())  # Tèo goes on working.
        again = self.tab.post_look_notice('Kiểm tra sau khi đăng', 'Chưa thấy Video 1, Video 2', closed)
        self.assertFalse(window.winfo_exists())
        closed.assert_not_called()
        self.assertIn('Chưa thấy Video 1, Video 2', self.labels(again))
        again.answers['Đã hiểu'].invoke()
        closed.assert_called_once_with()
        self.assertFalse(again.winfo_exists())

    def test_the_lost_posts_window_sends_only_what_is_still_ticked(self):
        sent, closed = Mock(), Mock()
        window = self.tab.facebook_lost_notice('Bài đã hẹn không còn', 'Các bài này', [('a', 'Video 1'), ('b', 'Video 2')], 'Nếu anh…', sent, closed)
        for words in ('Các bài này', 'Video 1', 'Video 2', 'Nếu anh…'):
            self.assertIn(words, self.labels(window))
        boxes = [widget for widget in window.winfo_children()[0].winfo_children() if isinstance(widget, tk.ttk.Checkbutton)]
        boxes[0].invoke()
        window.answers['Hẹn lại'].invoke()
        sent.assert_called_once_with(['b'])
        closed.assert_called_once_with()

    def test_skipping_or_closing_it_sends_nothing(self):
        for way in ('Bỏ qua', 'x'):
            sent, closed = Mock(), Mock()
            window = self.tab.facebook_lost_notice('t', 'x', [('a', 'Video 1')], '', sent, closed)
            if way == 'x':
                window.tk.call(window.protocol('WM_DELETE_WINDOW'))
            else:
                window.answers[way].invoke()
            sent.assert_not_called()
            closed.assert_called_once_with()

    def test_the_count_of_today_and_the_tab_after_an_answer(self):
        self.tab.get_page_scheduler().facebook = Mock(check_waiting=Mock(return_value=False))
        posted = [dict(id='e'*32, body=CAPTIONS[1], since=1.0, until=2.0, at=None)]
        self.assertEqual(self.tab.check_facebook_schedule(self.account, self.page, [], posted=posted, proof=[]), 'queued')
        self.session.messages.put(('fb_schedule_checked', dict(ok=True, account_id=self.account, page_key=self.page)))
        with patch.object(self.tab, 'refresh_posts_today') as refresh, patch.object(self.tab, 'close_if_idle'):
            self.tab.poll()
        refresh.assert_called()


if __name__ == '__main__':
    unittest.main()
