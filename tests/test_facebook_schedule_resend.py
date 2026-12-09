"""08/12/2026 owner ("duyệt, làm thêm phần tự hẹn lại đi"): a post Tèo scheduled on Facebook that Facebook does not have is scheduled again by
Tèo at its own time, ONCE, after a third look right before.

What these tests check:
- Third look: not in the Scheduled list and, proven, not among the published posts → one fresh row at the same time, sent the usual way.
- Found anywhere, or not sure → nothing is sent; the owner is told.
- Never a second time for one video, never for a row the owner removed, never for a usual post.
- The old row, its post and its events stay as they were.
Real schedules and campaigns in a temp folder, the Chrome worker played by hand; real Chrome only over fixture pages."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from teodub import facebook_schedule_check as checker
from teodub import page_schedule_facebook as fb
from teodub import page_schedule_new_attempt as attempts
from teodub.page_schedule import campaign_video_source
from tests import test_facebook_schedule as fixture
from tests import test_facebook_schedule_check as check_fixture


class ResendBase(fixture.Base):
    run_to = fixture.ControllerTests.run_to
    prepared = fixture.ControllerTests.prepared
    sent = fixture.ControllerTests.sent

    def setUp(self):
        super().setUp()
        self.shift = 0.0  # The scheduler's clock runs ahead of the real one by this much.
        self.enterContext(patch.object(fb, 'time', SimpleNamespace(time=lambda: time.time()+self.shift, monotonic=time.monotonic)))
        owner = self.controller.owner
        self.calls, self.notices, self.logs, self.asked = [], [], [], []
        self.session = SimpleNamespace(post_actions={}, loading_pages=False, pending=True)
        owner.sessions = {self.account: self.session}

        def submit(account_id, page_key, post_id, operation, *, request_id, **extra):
            self.calls.append((operation, extra))
            self.session.post_actions[request_id] = dict(state='queued', operation=operation, post_id=post_id, message='')
            return request_id
        owner.submit_page_browser = submit
        owner.facebook_schedule_notice = lambda title, text: self.notices.append((title, text))
        owner.chrome_log = lambda account, text: self.logs.append(text)
        owner.close_if_idle = Mock()
        owner.check_facebook_schedule = lambda account, page, posts, **extra: self.asked.append(
            dict(extra, ids=[post['id'] for post in posts])) or 'queued'
        self.scheduler = fb.FacebookScheduler(self.controller)
        self.controller.facebook = self.scheduler
        fb.enable(self.store, self.account, self.page, 3)
        fb.set_status(self.store, self.account, self.page, 'ok', '', retry_at=1e12)  # No block of its own in these tests.
        self.campaign = self.finished(2)
        self.at = (int(time.time()//300)+40)*300.0  # About 3 hours ahead, on a 5-minute mark.
        self.look(1)

    def look(self, seconds):
        self.shift += seconds
        self.scheduler.tick(time.monotonic()+self.shift)

    def go_to(self, seconds_before):
        """The clock stands `seconds_before` the post's time."""
        self.shift = self.at-seconds_before-time.time()

    def send(self, ident, at):
        """The usual steps of one video to Facebook's own schedule (one "Lên lịch" click)."""
        count = len([c for c in self.calls if c[0] == 'publish'])+1
        self.run_to('prepare', count)
        self.prepared(self.store.get(ident), at)
        self.run_to('publish', count)
        self.sent(self.store.get(ident))
        self.tick()
        self.assertEqual(self.store.get(ident)['state'], 'submitted')
        return ident

    def clicked(self, number=1):
        ident = self.store.create(self.account, self.page, campaign_video_source(self.root, self.campaign, number),
                                  f'Một con bạch tuộc nặng hai mươi ký, số {number}', '#haisan', self.at)['id']
        self.controller.start(ident)
        self.controller.fb_runs[ident] = self.at
        return self.send(ident, self.at)

    def reply(self, *, missing=(), seen=(), published=None, ok=True, message='', **more):
        value = dict(dict(ok=ok, account_id=self.account, page_key=self.page, message=message, seen=list(seen), missing=list(missing), other={},
                          unclear=[], picture='', problem=''), **more)
        if published is not None:  # covered: the published list was read far enough back.
            found = published['found']
            value['published'] = dict(found=found, absent=[i for i in missing if i not in found] if published['covered'] else [],
                                      unclear=[], shown=[])
        self.scheduler.checked(self.account, value)

    def missing(self, number=1):
        """A clicked post Facebook did not show twice."""
        ident = self.clicked(number)
        self.look(61)
        self.reply(missing=[ident])
        self.look(fb.RECHECK_SECONDS+1)
        self.reply(missing=[ident])
        self.assertEqual(self.item(ident)['check'], 'missing')
        return ident

    def third(self, ident):
        self.look(fb.RESEND_WAIT_SECONDS+1)
        self.assertEqual(self.asked[-1]['again'], [ident])

    def item(self, ident):
        return fb.load(self.store)['rows'][ident]

    def fresh(self, old):
        rows = [row for row in self.store.list(self.account, self.page) if row['state'] != 'removed' and row['id'] != old]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def evidence(self, ident):
        row = self.store.get(ident)
        scope = (row['account_id'], row['page_key'], row['post_id'])
        return deepcopy((self.store.activity.post(*scope), self.store.activity.events(*scope)))

    def clicks(self):
        return len([c for c in self.calls if c[0] == 'publish'])

    NOT_POSTED = dict(found=[], covered=True)


class ResendTests(ResendBase):
    def test_a_missing_post_is_scheduled_again_once_at_its_own_time_after_a_third_look(self):
        old = self.missing()
        before, evidence = self.store.get(old), self.evidence(old)
        self.assertIn('TỰ HẸN LẠI', self.notices[-1][1])
        self.assertIn('Đừng tự đăng lại', self.notices[-1][1])
        self.assertTrue(fb.label(self.store, before, now=time.time()).endswith('Tèo đang tự hẹn lại'))
        self.assertIn('thiếu 1 bài (Tèo đang tự hẹn lại)', fb.note(self.store, self.account, self.page))
        self.look(fb.RESEND_WAIT_SECONDS-60)
        self.assertEqual(len(self.asked), 2)  # Facebook gets ten minutes more …
        self.look(61)
        self.assertEqual((len(self.asked), self.asked[-1]['again']), (3, [old]))  # … then the third look …
        self.reply(missing=[old], published=self.NOT_POSTED)
        new = self.fresh(old)
        self.assertEqual((new['state'], new['due_at'], new['body'], new['source']), ('armed', self.at, before['body'], before['source']))
        self.assertTrue(self.scheduler.check_waiting(self.account))  # Chrome stays open for it.
        self.look(3)
        self.look(3)
        self.assertEqual(self.controller.fb_runs, {new['id']: self.at})  # … and it goes to Facebook, at the same time.
        self.send(new['id'], self.at)
        self.assertEqual(self.calls[2], ('prepare', dict(schedule_at=self.at)))
        self.look(3)
        self.look(fb.GAP_SECONDS+1)
        self.assertIsNone(self.scheduler.batch)
        self.look(61)
        self.assertEqual(self.asked[-1], dict(ids=[new['id']]))  # Looked for like any other.
        self.reply(seen=[new['id']])
        self.assertIn('đã hẹn lại', self.notices[-1][0])
        self.assertTrue(fb.label(self.store, self.store.get(new['id'])).startswith('Đã hẹn trên Facebook'))
        self.assertIn('✔ Facebook có đủ 1 bài', fb.note(self.store, self.account, self.page))
        self.assertEqual(self.clicks(), 2)  # One click per row.
        # The old row is out of the list; what happened to it stays.
        self.assertEqual(self.store.get(old)['state'], 'removed')
        self.assertEqual(self.evidence(old), evidence)
        self.assertEqual(self.store.removal_history(old)[0]['previous']['schedule']['state'], 'submitted')
        history = self.store.new_attempt_history(old)
        self.assertEqual([(h['new_schedule_id'], h['checked_unpublished']) for h in history], [(new['id'], False)])  # Not the owner's word.

    def test_never_a_second_time(self):
        old = self.missing()
        self.third(old)
        self.reply(missing=[old], published=self.NOT_POSTED)
        new = self.fresh(old)['id']
        self.look(3)
        self.look(3)
        self.send(new, self.at)
        self.look(3)
        self.look(fb.GAP_SECONDS+1)
        self.look(61)
        self.reply(missing=[new])
        self.look(fb.RECHECK_SECONDS+1)
        self.reply(missing=[new])
        title, text = self.notices[-1]
        self.assertIn('Tèo đã tự hẹn lại một lần mà vẫn thiếu', text)
        self.assertIn('Xóa video', text)
        asked = len(self.asked)
        for _ in range(6):
            self.look(600)
        self.assertEqual((len(self.asked), self.clicks()), (asked, 2))
        self.assertEqual(self.item(new)['resend'], 'no')
        with self.assertRaisesRegex(ValueError, 'một lần'):
            self.store.resend(self.account, self.page, new, self.at, reason='x')

    def test_found_at_the_third_look_nothing_is_sent(self):
        old = self.missing()
        self.third(old)
        self.reply(seen=[old])
        self.assertTrue(fb.label(self.store, self.store.get(old)).startswith('Đã hẹn trên Facebook'))
        self.look(600)
        self.assertEqual((self.clicks(), len(self.asked)), (1, 3))

    def test_a_post_facebook_put_out_at_once_is_not_sent_again(self):
        old = self.missing()
        self.third(old)
        self.reply(missing=[old], published=dict(found=[old], covered=True))
        row = self.store.get(old)
        self.assertEqual((row['state'], fb.label(self.store, row)), ('submitted', fb.POSTED_LABEL))
        self.assertIn('đã đăng luôn', self.notices[-1][1])
        for _ in range(4):
            self.look(600)
        self.assertEqual((self.clicks(), len(self.asked)), (1, 3))

    def test_not_sure_three_times_is_given_back_to_the_owner(self):
        for name, answer in (('not enough read', dict(missing=True, published=dict(found=[], covered=False))),
                             ('no published list', dict(missing=True)), ('not read at all', dict(ok=False, message='Mạng chậm'))):
            with self.subTest(name):
                self.setUp()
                old = self.missing()
                self.third(old)
                for number in range(fb.CHECK_TRIES):
                    if number:
                        self.look(fb.CHECK_RETRY_SECONDS+1)
                    self.assertEqual(len(self.asked), 3+number)
                    self.reply(**dict(answer, missing=[old] if answer.get('missing') else []))
                self.assertIn('chắc là không trùng', self.notices[-1][1])
                self.assertIn('Xóa video', self.notices[-1][1])
                self.look(600)
                self.assertEqual((len(self.asked), self.clicks(), self.store.get(old)['state']), (5, 1, 'submitted'))

    def test_too_close_for_facebook_teo_posts_it_itself(self):
        old = self.missing()
        self.go_to(25*60)  # Facebook needs 36 minutes.
        self.look(1)
        self.assertEqual(self.asked[-1]['again'], [old])
        self.reply(missing=[old], published=self.NOT_POSTED)
        new = self.fresh(old)
        self.assertEqual((new['state'], new['due_at']), ('armed', self.at))
        self.assertIn('Tèo tự đăng lúc', new['message'])
        self.assertIn('Giữ Tèo mở', self.notices[-1][1])
        self.look(3)
        self.look(3)
        self.assertEqual((self.controller.fb_runs, self.scheduler.batch), ({}, None))

    def test_a_page_turned_off_leaves_it_to_teo(self):
        old = self.missing()
        fb.disable(self.store, self.account, self.page)
        self.third(old)
        self.reply(missing=[old], published=self.NOT_POSTED)
        self.look(3)
        self.look(3)
        self.assertEqual((self.fresh(old)['state'], self.controller.fb_runs), ('armed', {}))

    def test_no_time_left_for_the_third_look_is_given_back_to_the_owner(self):
        old = self.missing()
        self.go_to(fb.CHECK_LEAD_SECONDS-5)
        self.look(1)
        self.assertIn('không kịp tự hẹn lại', self.notices[-1][1])
        self.assertEqual((len(self.asked), self.item(old)['resend']), (2, 'no'))

    def test_video_102_missing_since_before_this_version_is_taken_up(self):
        old = self.missing()
        data = fb.load(self.store)
        for name in ('resend', 'resend_after'):
            data['rows'][old].pop(name)
        fb.save(self.store, data)
        self.look(20)
        self.assertEqual(self.asked[-1]['again'], [old])

    def test_a_row_the_owner_removed_is_left_alone(self):
        old = self.missing()
        self.controller.remove_many(self.store.removal_preview([old], account_id=self.account, page_key=self.page),
                                    account_id=self.account, page_key=self.page)
        for _ in range(3):
            self.look(600)
        self.assertEqual((len(self.asked), self.clicks()), (2, 1))

    def test_a_row_removed_during_the_third_look_is_left_alone(self):
        old = self.missing()
        self.third(old)
        self.controller.remove_many(self.store.removal_preview([old], account_id=self.account, page_key=self.page),
                                    account_id=self.account, page_key=self.page)
        self.reply(missing=[old], published=self.NOT_POSTED)
        self.assertEqual([row['state'] for row in self.store.list(self.account, self.page)], ['removed'])

    def test_teo_closing_sends_nothing(self):
        old = self.missing()
        self.third(old)
        self.controller.owner.studio.restart_draining = True
        self.reply(missing=[old], published=self.NOT_POSTED)
        self.assertEqual((self.store.get(old)['state'], self.item(old)['resend']), ('submitted', 'look'))  # Taken up when Tèo is back.

    def test_a_second_send_that_stops_before_its_click_is_posted_by_teo_and_the_pages_blocks_go_on(self):
        old = self.missing()
        settings = fb.entry(self.store, self.account, self.page)
        self.third(old)
        self.reply(missing=[old], published=self.NOT_POSTED)
        new = self.fresh(old)['id']
        self.look(3)
        self.look(3)
        self.run_to('prepare', 2)
        row = self.store.get(new)
        scope = (row['account_id'], row['page_key'], row['post_id'])
        self.store.activity.transition(*scope, 'preparing', 'test', expected={'draft'})
        self.store.activity.transition(*scope, 'failed', 'Bị che', expected={'preparing'})
        self.session.post_actions[row['request_id']].update(state='error', message='Bị che. Bài CHƯA gửi lên Facebook.')
        self.tick()
        self.tick()
        row = self.store.get(new)
        self.assertEqual((row['state'], row['due_at']), ('armed', self.at))  # Tèo's own post, at its time.
        self.look(3)
        self.assertIsNone(self.scheduler.batch)
        self.assertIn('chưa hẹn lại được', self.notices[-1][0])
        after = fb.entry(self.store, self.account, self.page)
        self.assertEqual({k: after[k] for k in ('enabled', 'status', 'retry_at')}, {k: settings[k] for k in ('enabled', 'status', 'retry_at')})

    def test_the_next_block_does_not_move_it(self):
        old = self.missing()
        self.third(old)
        self.reply(missing=[old], published=self.NOT_POSTED)
        new = self.fresh(old)['id']
        fb.set_status(self.store, self.account, self.page, 'ok', '', retry_at=0)
        result = fb.plan(self.store, self.account, self.page, fb.entry(self.store, self.account, self.page))
        self.assertNotIn(new, [item[0] for item in result['batch']]+list(result['assignments']))
        self.assertEqual(result['have'], 0)

    def test_the_posts_the_published_list_is_recognized_by_went_out_before_the_missing_one_was_sent(self):
        old = self.missing()
        other = self.store.create(self.account, self.page, campaign_video_source(self.root, self.campaign, 2),
                                  'Quán mì một trăm năm chỉ bán buổi sáng', '#mi', time.time()+9000)['id']
        sent = datetime.fromisoformat(self.item(old)['sent_at']).timestamp()
        part = (old, self.item(old), self.store.get(old))
        for due, state, expected in ((sent-3600, 'submitted', [other]), (sent-3600, 'paused', []), (sent+60, 'submitted', []),
                                     (sent-30*86400, 'submitted', [])):
            self.store.update(other, due_at=due, state=state)
            self.assertEqual([post['id'] for post in self.scheduler._proof(self.account, self.page, [part])], expected)


class StoreTests(ResendBase):
    def test_only_a_facebook_send_at_that_time_without_evidence_qualifies(self):
        old = self.clicked()
        with self.assertRaisesRegex(ValueError, 'đúng giờ đó'):
            self.store.resend(self.account, self.page, old, self.at+300, reason='x')
        with self.assertRaisesRegex(ValueError, 'thay đổi'):
            self.store.resend(self.account, 'f'*32, old, self.at, reason='x')
        for state in ('needs_attention', 'armed', 'verifying', 'published'):
            self.store.update(old, state=state)
            with self.assertRaisesRegex(ValueError, 'thay đổi'):
                self.store.resend(self.account, self.page, old, self.at, reason='x')
        self.store.update(old, state='submitted')
        row = self.store.get(old)
        with self.store.activity.database() as conn:
            conn.execute("UPDATE posts SET external_url='https://www.facebook.com/reel/1' WHERE id=?", (row['post_id'],))
        with self.assertRaisesRegex(ValueError, 'chưa có bằng chứng đã đăng'):
            self.store.resend(self.account, self.page, old, self.at, reason='x')
        self.assertEqual(self.store.get(old), row)
        self.assertEqual(self.store.removal_history(old), [])

    def test_nothing_is_saved_when_the_second_half_fails(self):
        old = self.clicked()
        before, evidence = self.store.get(old), self.evidence(old)
        with patch.object(attempts, '_transfer', side_effect=ValueError('đĩa đầy')), self.assertRaises(ValueError):
            self.store.resend(self.account, self.page, old, self.at, reason='x')
        self.assertEqual((self.store.get(old), self.evidence(old), self.store.removal_history(old)), (before, evidence, []))
        self.assertFalse(self.store.resent(old))
        new = self.store.resend(self.account, self.page, old, self.at, reason='x')  # And it works afterwards.
        self.assertEqual((new['state'], new['due_at']), ('scheduled', self.at))
        self.assertTrue(self.store.resent(old) and self.store.resent(new['id']))

    def test_a_video_made_again_meanwhile_is_not_sent(self):
        old = self.clicked()
        with patch('teodub.page_schedule.campaign_video_source', return_value=dict(changed=True)), \
                self.assertRaisesRegex(ValueError, 'Video thành phẩm đã thay đổi'):
            self.store.resend(self.account, self.page, old, self.at, reason='x')
        self.assertEqual(self.store.get(old)['state'], 'submitted')


class FileTests(ResendBase):
    def test_a_second_save_in_the_same_clock_tick_is_read(self):
        import os
        old = self.clicked()
        for tries in (1, 2, 3):
            self.scheduler._set(old, resend_tries=tries)
            os.utime(fb.path(self.store), ns=(10**18, 10**18))  # Same size, same time.
            self.assertEqual(self.item(old)['resend_tries'], tries)


class PublishedTests(unittest.TestCase):
    setUpClass = check_fixture.ReadListTests.__dict__['setUpClass']
    tearDownClass = check_fixture.ReadListTests.__dict__['tearDownClass']
    open = check_fixture.ReadListTests.open

    POSTS = [dict(id=name, body=body, since=100000) for name, body in check_fixture.CAPTIONS.items()]
    OLDER = [dict(id='old', body=check_fixture.CAPTIONS['v62'], until=50000)]

    def post(self, name):
        return next(item for item in self.POSTS if item['id'] == name)

    def answer(self, **lists):
        return dict(dict(found=[], absent=[], unclear=[], shown=[]), **lists)

    def test_a_post_that_is_not_there_once_older_ones_show(self):
        tab = self.open(('v120', '5:20 PM'), ('v62', '8:00 PM'), status='Published')
        self.assertEqual(checker.read_published(tab, [self.post('v119')], self.OLDER), self.answer(absent=['v119'], shown=['old']))
        self.assertEqual(tab.evaluate('window.clicks'), 0)

    def test_a_post_that_is_there(self):
        tab = self.open(('v119', '11:00 AM'), ('v62', '8:00 PM'), status='Published')
        self.assertEqual(checker.read_published(tab, [self.post('v119')], self.OLDER)['found'], ['v119'])

    def test_without_the_older_posts_nothing_is_sure(self):
        tab = self.open(('v120', '5:20 PM'), status='Published')
        with patch.object(checker, 'WAIT_SECONDS', 2):
            self.assertEqual(checker.read_published(tab, [self.post('v119')], self.OLDER), self.answer())
            self.assertEqual([url for url in self.addresses if 'content_library' in url], list(checker.PUBLISHED_URLS))  # Both addresses.
            self.assertEqual(checker.read_published(tab, [self.post('v119')], []), self.answer())  # A new Page.

    def test_two_older_posts_are_needed_when_there_are_two(self):
        older = self.OLDER+[dict(id='x', body=check_fixture.CAPTIONS['v120'], until=40000)]
        tab = self.open(('v62', '8:00 PM'), status='Published')
        with patch.object(checker, 'WAIT_SECONDS', 2):
            self.assertEqual(checker.read_published(tab, [self.post('v119')], older), self.answer(shown=['old']))

    def test_the_whole_look_asks_for_the_published_list_only_for_a_post_about_to_be_sent_again(self):
        self.open(('v120', '5:20 PM'), ('v62', '8:00 PM'), status={'SCHEDULED': 'Scheduled', 'PUBLISHED': 'Published'})
        target = dict(name='du lịch toàn cầu', url='https://www.facebook.com/profile.php?id=555', page_id='555')
        wanted = [dict(post, since=100000) for post in check_fixture.wanted('v120', 'v119')]
        with patch('teodub.page_activity.PageActivity') as activity, patch('teodub.facebook_page_identity.ensure_page_actor'), \
                patch('teodub.facebook_page_identity.verify_page_actor') as verify, patch.object(checker, '_picture', return_value=''), \
                patch.object(checker, 'WAIT_SECONDS', 3):
            activity.return_value.page.return_value = target
            result = checker.check(self.context, 'x', 'a'*32, 'b'*32, wanted)
            self.assertNotIn('published', result)
            result = checker.check(self.context, 'x', 'a'*32, 'b'*32, wanted, again=['v119'], proof=self.OLDER)
            self.assertEqual((result['missing'], result['published']), (['v119'], self.answer(absent=['v119'], shown=['old'])))
            self.assertEqual(verify.call_count, 2)
            result = checker.check(self.context, 'x', 'a'*32, 'b'*32, wanted, again=['v120'], proof=self.OLDER)
            self.assertNotIn('published', result)  # It is in the Scheduled list: nothing to ask.


class PassingOnTests(unittest.TestCase):
    """From the scheduler to Chrome: which posts are about to be sent again travels along."""
    close_under_lock = check_fixture.WorkerTests.close_under_lock
    browse = check_fixture.WorkerTests.browse
    setUp = check_fixture.WorkerTests.setUp
    look = check_fixture.WorkerTests.look

    def test_the_worker_passes_it_to_the_reader(self):
        proof = [dict(id='e'*32, body='Một bài cũ', until=1.0)]
        with patch.object(checker, 'check', return_value=dict(seen=[], missing=[])) as check:
            self.assertTrue(self.look(again=['d'*32], proof=proof)['ok'])
        self.assertEqual((check.call_args.kwargs['again'], check.call_args.kwargs['proof']), (['d'*32], proof))

    def test_a_broken_request_is_refused(self):
        with patch.object(checker, 'check') as check:
            self.assertFalse(self.look(again=['d'*32], proof=[dict(id='e')])['ok'])
        check.assert_not_called()


class TabTests(unittest.TestCase):
    setUp = check_fixture.ChromeTests.setUp

    def test_the_tab_passes_it_to_the_worker(self):
        proof = [dict(id='e'*32, body='Một bài cũ')]
        self.assertEqual(self.tab.check_facebook_schedule(self.account, self.page, self.posts, again=['d'*32], proof=proof), 'queued')
        command = self.session.commands.get_nowait()
        self.assertEqual((command['again'], command['proof']), (['d'*32], proof))


if __name__ == '__main__':
    unittest.main()
