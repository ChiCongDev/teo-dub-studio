"""Dồn lịch cho liền (owner 24/12/2026): the Page's waiting videos move forward into its free posting times.
Synthetic videos and campaigns; no Facebook, Chrome or real schedules."""
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from teodub.common import atomic_json, hash_file
from teodub.facebook_accounts import FacebookAccounts
from teodub.page_schedule import LOCAL_TIME, PageScheduleController, PageScheduleStore, campaign_video_source
from teodub import page_schedule_compact as compact
from teodub.page_schedule_compact import SAFE_SECONDS, apply_plan, build_plan
from teodub.page_schedule_replan import open_gap
from tests import test_page_schedule_ui as ui_fixtures

TIMES = ['06:00', '07:00', '09:00', '11:00', '15:00', '17:20']  # The du lịch toàn cầu Page.
MIDNIGHT = datetime.now(LOCAL_TIME).replace(hour=0, minute=0, second=0, microsecond=0)


def at(day, text):
    """Local time `day` days from today (0 = today) at HH:MM, as an epoch."""
    hour, minute = map(int, text.split(':'))
    return (MIDNIGHT+timedelta(days=day)).replace(hour=hour, minute=minute).timestamp()


CLOCK = at(1, '05:00')  # The planning clock of the tests: tomorrow 05:00 (every fixture time below is ahead of the real now too).


class CompactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.accounts = FacebookAccounts(self.directory)
        self.account = self.accounts.add_account('Fixture A')['id']
        self.page = self.accounts.save_page(self.account, 'Fixture Page', 'facebook.com/profile.php?id=100', '100')['id']
        self.store = PageScheduleStore(self.directory)
        self.owner = SimpleNamespace(studio=SimpleNamespace(data_dir=self.directory), sessions={}, status=Mock())
        self.owner.submit_page_browser = Mock(return_value='request')
        self.controller = PageScheduleController(self.owner)
        self.addCleanup(self.controller.close)
        self.ids = {}
        for target, value in (('teodub.page_schedule_compact.page_times', TIMES),):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch('teodub.page_schedule_compact._facebook_times', return_value=(False, []))
        self.facebook = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(compact, 'time', SimpleNamespace(time=lambda: CLOCK))  # Preview and save both plan at this moment.
        self.addCleanup(patcher.stop)
        self.clock_patcher = patcher

    def video(self, number):
        root = self.directory.resolve()
        campaign_id = f'{number:032x}'
        folder = root/'campaigns'/campaign_id
        job = folder/'jobs'/f'{number:04}'
        output_dir = root/'outputs'/campaign_id
        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir/f'Video {number}.mp4'
        output.write_bytes(b'synthetic video '+str(number).encode())
        outputs = dict(video=str(output))
        atomic_json(job/'state.json', dict(rendered=dict(outputs=outputs, hashes=dict(video=hash_file(output)))))
        item = dict(number=number, status='completed', job=str(job), outputs=outputs)
        atomic_json(folder/'campaign.json', dict(id=campaign_id, name='Synthetic campaign', output_dir=str(output_dir), items=[item]))
        return folder, number

    def armed(self, number, when, *, arm=True):
        source = campaign_video_source(self.directory, *self.video(number))
        row = self.store.create(self.account, self.page, source, f'Caption {number}', '#tag', when)
        if arm:
            self.controller.start(row['id'])
        self.ids[number] = row['id']
        return row['id']

    def text_post(self, number, when):
        """An armed text appointment: a video row whose stored source is turned into a text one (test database only)."""
        ident = self.armed(number, when, arm=False)
        with self.store.database() as conn:
            conn.execute('UPDATE schedules SET source=? WHERE id=?', ('{"kind": "text", "label": "Bai chu"}', ident))
        self.store.update(ident, state='armed')
        return ident

    def due(self, number):
        return self.store.get(self.ids[number])['due_at']

    def plan(self):
        with self.clock_patcher_active():
            return build_plan(self.controller, self.account, self.page)

    def clock_patcher_active(self):
        return patch.object(compact, 'time', SimpleNamespace(time=lambda: CLOCK))

    def apply(self, plan):
        with self.clock_patcher_active():
            return apply_plan(self.controller, self.account, self.page, plan)

    def screenshot_rows(self):
        """The owner's Page on 24/12: holes on 25/12 and 26/12, four videos waiting from 27/12."""
        self.armed(95, at(3, '06:00'))
        self.armed(93, at(3, '17:20'))
        self.armed(88, at(4, '11:00'))
        self.armed(97, at(5, '17:20'))

    def test_the_owners_page_is_pulled_forward_into_the_free_times_in_the_same_order(self):
        self.screenshot_rows()
        plan = self.plan()
        self.assertEqual(plan['changed'], 4)
        self.apply(plan)
        self.assertEqual([self.due(n) for n in (95, 93, 88, 97)],
                         [at(1, '06:00'), at(1, '07:00'), at(1, '09:00'), at(1, '11:00')])

    def test_nothing_ever_moves_later_and_each_new_time_is_a_posting_time_of_the_page(self):
        self.screenshot_rows()
        old = {n: self.due(n) for n in self.ids}
        plan = self.plan()
        self.apply(plan)
        for number, was in old.items():
            self.assertLessEqual(self.due(number), was)
            moment = datetime.fromtimestamp(self.due(number), LOCAL_TIME)
            self.assertIn(moment.strftime('%H:%M'), TIMES)
        stamps = sorted(self.due(n) for n in self.ids)
        self.assertTrue(all(b-a >= open_gap(TIMES) for a, b in zip(stamps, stamps[1:])))

    def test_a_page_that_is_already_compact_changes_nothing(self):
        for number, text in enumerate(TIMES, 1):
            self.armed(number, at(1, text))
        plan = self.plan()
        self.assertEqual(plan['changed'], 0)
        before = {n: self.due(n) for n in self.ids}
        self.assertEqual(self.apply(plan), 0)
        self.assertEqual({n: self.due(n) for n in self.ids}, before)
        with self.store.database() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM schedule_reorders').fetchone()[0], 0)

    def test_it_is_safe_to_run_twice(self):
        self.screenshot_rows()
        self.apply(self.plan())
        again = self.plan()
        self.assertEqual(again['changed'], 0)

    def test_a_video_off_the_page_times_that_would_only_get_a_later_time_stays(self):
        self.armed(1, at(1, '06:00'))
        self.armed(2, at(1, '06:20'))  # Not a Page time; the next free Page time (07:00) is LATER, so it is not moved.
        self.armed(3, at(3, '09:00'))
        self.apply(self.plan())
        self.assertEqual(self.due(1), at(1, '06:00'))
        self.assertEqual(self.due(2), at(1, '06:20'))
        self.assertEqual(self.due(3), at(1, '07:00'))  # Behind video 2 (06:20) and 30+ minutes from it; still earlier than before.

    def test_times_taken_by_other_posts_of_the_page_are_never_used(self):
        sent = self.armed(10, at(1, '07:00'), arm=False)
        self.store.update(sent, state='submitted', attempted_at='x', finished_at='x')
        text = dict(id=self.text_post(11, at(1, '09:00')))
        self.facebook.return_value = (False, [at(1, '11:00')])  # Facebook holds this minute.
        for number in (1, 2, 3):
            self.armed(number, at(4, '06:00')+number*3600)
        self.apply(self.plan())
        used = {self.due(n) for n in (1, 2, 3)}
        self.assertEqual(used, {at(1, '06:00'), at(1, '15:00'), at(1, '17:20')})
        self.assertEqual(self.store.get(sent)['due_at'], at(1, '07:00'))
        self.assertEqual(self.store.get(text['id'])['due_at'], at(1, '09:00'))

    def test_a_post_a_few_minutes_from_a_time_blocks_that_time(self):
        busy = self.armed(10, at(1, '09:10'), arm=False)  # Stopped (not armed): keeps its time, 10 minutes from 09:00.
        self.store.update(busy, state='paused')
        for number in (1, 2, 3, 4):
            self.armed(number, at(4, '06:00')+number*3600)
        self.apply(self.plan())
        got = sorted(self.due(n) for n in (1, 2, 3, 4))
        self.assertEqual(got, [at(1, '06:00'), at(1, '07:00'), at(1, '11:00'), at(1, '15:00')])  # 09:00 is within 30 minutes of 09:10.

    def test_text_posts_touched_paused_soon_due_and_waiting_for_a_voice_keep_their_place(self):
        self.armed(1, at(3, '06:00'))
        touched = self.armed(2, at(3, '07:00'))
        self.store.update(touched, attempted_at='synthetic attempted')
        paused = self.armed(3, at(3, '09:00'))
        self.controller.pause(paused)
        soon = self.armed(4, at(1, '05:10'))  # 10 minutes after the planning clock: inside SAFE_SECONDS.
        voice = self.armed(5, at(3, '11:00'))
        text = dict(id=self.text_post(12, at(3, '15:00')))
        late = self.armed(6, at(3, '17:20'))
        with patch('teodub.page_schedule_voice.blocked_reason', side_effect=lambda row, manifests=None: 'Video chưa có bản giọng mới'
                   if row['id'] == self.ids[5] else ''):
            plan = self.plan()
        self.assertEqual({entry['id'] for entry in plan['entries']}, {self.ids[1], self.ids[6]})
        self.assertEqual(plan['skipped'], {'busy': 1, 'soon': 1, 'voice': 1, 'text': 1})
        before = {n: self.store.get(self.ids[n]) for n in (2, 3, 4, 5)}
        with patch('teodub.page_schedule_voice.blocked_reason', side_effect=lambda row, manifests=None: 'x' if row['id'] == self.ids[5] else ''):
            self.apply(plan)
        for number, row in before.items():
            self.assertEqual(self.store.get(self.ids[number]), row, number)
        self.assertEqual(self.store.get(text['id'])['due_at'], at(3, '15:00'))
        self.assertEqual((self.due(1), self.due(6)), (at(1, '06:00'), at(1, '07:00')))

    def test_each_appointment_keeps_its_video_caption_and_state_and_only_the_time_moves(self):
        self.screenshot_rows()
        before = {n: self.store.get(self.ids[n]) for n in self.ids}
        self.apply(self.plan())
        for number, old in before.items():
            row = self.store.get(self.ids[number])
            for key in ('post_id', 'body', 'snapshot', 'source', 'state', 'attempted_at', 'request_id', 'phase', 'finished_at', 'created_at'):
                self.assertEqual(row[key], old[key], key)
            self.assertNotEqual(row['due_at'], old['due_at'])
            self.assertIn('Đã dồn lịch cho liền', row['message'])
        with self.store.database() as conn:
            rows = conn.execute('SELECT previous_due_at,new_due_at FROM schedule_reorders').fetchall()
        self.assertEqual(sorted(row[0] for row in rows), sorted(old['due_at'] for old in before.values()))  # The old times are kept.
        self.assertEqual(self.controller.active, set(self.ids.values()))  # Still armed in the running controller.
        self.owner.submit_page_browser.assert_not_called()

    def test_the_posts_themselves_are_not_touched(self):
        self.screenshot_rows()
        posts = {n: self.store.activity.post(self.account, self.page, self.store.get(self.ids[n])['post_id']) for n in self.ids}
        self.apply(self.plan())
        for number, post in posts.items():
            self.assertEqual(self.store.activity.post(self.account, self.page, post['id']), post)

    def test_other_pages_are_never_touched(self):
        other = self.accounts.save_page(self.account, 'Other Page', 'facebook.com/profile.php?id=200', '200')['id']
        source = campaign_video_source(self.directory, *self.video(50))
        row = self.store.create(self.account, other, source, 'Other', '#t', at(6, '17:20'))
        self.controller.start(row['id'])
        self.screenshot_rows()
        plan = self.plan()
        self.assertNotIn(row['id'], {entry['id'] for entry in plan['entries']})
        self.apply(plan)
        self.assertEqual(self.store.get(row['id'])['due_at'], at(6, '17:20'))

    def test_a_plan_that_no_longer_matches_changes_nothing(self):
        self.screenshot_rows()
        plan = self.plan()
        self.store.update(self.ids[88], due_at=at(9, '06:00'))  # Someone moved a time after the preview.
        before = {n: self.due(n) for n in self.ids}
        with self.assertRaisesRegex(ValueError, 'đã thay đổi'):
            self.apply(plan)
        self.assertEqual({n: self.due(n) for n in self.ids}, before)
        with self.store.database() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM schedule_reorders').fetchone()[0], 0)

    def test_the_store_moves_all_rows_or_none(self):
        self.screenshot_rows()
        plan = self.plan()
        old = {n: self.due(n) for n in self.ids}
        moves = [entry for entry in plan['entries'] if entry['due_at'] != entry['old_due_at']]
        expected = {entry['id']: entry['old_due_at'] for entry in moves}
        expected[moves[-1]['id']] += 1  # The last row's expected time is wrong: nothing may move.
        with self.assertRaises(ValueError):
            self.store.retime(self.account, self.page, {entry['id']: entry['due_at'] for entry in moves}, expected,
                              {entry['id']: 'x' for entry in moves})
        self.assertEqual({n: self.due(n) for n in self.ids}, old)

    def test_a_page_with_the_facebook_schedule_on_is_refused(self):
        self.screenshot_rows()
        self.facebook.return_value = (True, [])
        with self.assertRaisesRegex(ValueError, 'Hẹn giờ đăng trên Facebook'):
            self.plan()

    def test_a_page_without_posting_times_is_refused(self):
        self.screenshot_rows()
        with patch('teodub.page_schedule_compact.page_times', return_value=[]), self.assertRaisesRegex(ValueError, 'chưa có giờ đăng'):
            self.plan()

    def test_no_waiting_video_is_an_empty_plan(self):
        plan = self.plan()
        self.assertEqual((plan['entries'], plan['changed']), ([], 0))
        self.assertEqual(self.apply(plan), 0)

    # ---- 24/12/2026 "cách 2": a leftover phase 'validate' on a row that was never sent ----------------------------------------
    def stale(self, number, when):
        ident = self.armed(number, when)
        self.store.update(ident, phase='validate')  # What a Tèo stop at the first step leaves behind.
        return ident

    def test_a_leftover_validate_mark_on_a_never_sent_row_is_moved_like_the_owner_does_by_hand(self):
        self.armed(95, at(3, '06:00'))
        self.armed(93, at(3, '17:20'))
        stale = self.stale(88, at(4, '11:00'))
        self.armed(97, at(5, '17:20'))
        before = self.store.get(stale)
        plan = self.plan()
        entry = next(item for item in plan['entries'] if item['id'] == stale)
        self.assertTrue(entry['revive'])
        self.assertEqual((plan['changed'], plan['revived'], plan['skipped']), (4, 1, {}))
        self.assertEqual(self.apply(plan), 4)
        self.assertEqual([self.due(n) for n in (95, 93, 88, 97)],
                         [at(1, '06:00'), at(1, '07:00'), at(1, '09:00'), at(1, '11:00')])  # Order kept, no hole left.
        row = self.store.get(stale)
        self.assertEqual((row['state'], row['attempted_at'], row['request_id'], row['finished_at']), ('armed', '', '', ''))
        self.assertIn(stale, self.controller.active)
        self.assertIn('Đã dồn lịch cho liền', row['message'])
        for key in ('post_id', 'body', 'snapshot', 'source', 'created_at'):
            self.assertEqual(row[key], before[key], key)
        self.owner.submit_page_browser.assert_not_called()

    def test_a_validate_mark_is_refused_when_the_post_was_touched_or_anything_was_sent(self):
        cases = {}
        touched = self.stale(1, at(3, '06:00'))
        scope = (self.account, self.page, self.store.get(touched)['post_id'])
        self.store.activity.transition(*scope, 'preparing', 'Synthetic preparation', expected={'draft'})  # Draft no longer 'draft'.
        cases['post touched'] = touched
        attempted = self.stale(2, at(3, '07:00'))
        self.store.update(attempted, attempted_at='synthetic attempted')
        cases['attempted'] = attempted
        requested = self.stale(3, at(3, '09:00'))
        self.store.update(requested, request_id='synthetic-request')
        cases['request'] = requested
        publish = self.armed(4, at(3, '11:00'))
        self.store.update(publish, phase='publish')  # Only 'validate' qualifies.
        cases['other phase'] = publish
        plan = self.plan()
        self.assertEqual(plan['entries'], [])
        self.assertEqual(plan['skipped'], {'busy': 4})
        before = {name: self.store.get(ident) for name, ident in cases.items()}
        self.assertEqual(self.apply(plan), 0)
        for name, ident in cases.items():
            self.assertEqual(self.store.get(ident), before[name], name)

    def test_a_sent_event_on_the_post_blocks_the_validate_exception(self):
        ident = self.stale(1, at(3, '06:00'))
        row = self.store.get(ident)
        with self.store.activity.database() as conn:
            conn.execute("INSERT INTO events (post_id,at,state,message) VALUES (?,?,?,?)", (row['post_id'], 'x', 'submitting', 'Synthetic'))
        self.assertEqual(self.plan()['entries'], [])

    def test_the_post_touched_after_the_preview_changes_nothing(self):
        ident = self.stale(1, at(3, '06:00'))
        plan = self.plan()
        scope = (self.account, self.page, self.store.get(ident)['post_id'])
        self.store.activity.transition(*scope, 'preparing', 'Synthetic preparation', expected={'draft'})
        before = self.store.get(ident)
        with self.assertRaisesRegex(ValueError, 'đã thay đổi'):
            self.apply(plan)
        self.assertEqual(self.store.get(ident), before)

    def test_when_a_step_fails_the_row_is_armed_again_and_the_others_still_move(self):
        plain = self.armed(1, at(3, '06:00'))
        stale = self.stale(2, at(3, '07:00'))
        plan = self.plan()
        report = []
        with patch.object(self.controller.store, 'reschedule', side_effect=ValueError('Synthetic failure')):
            moved = self.apply_with(plan, report)
        self.assertEqual(moved, 1)  # The ordinary row moved; the stale one did not.
        self.assertEqual(self.due(1), at(1, '06:00'))
        row = self.store.get(stale)
        self.assertEqual((row['state'], row['due_at']), ('armed', at(3, '07:00')))
        self.assertIn(stale, self.controller.active)
        self.assertEqual(len(report), 1)
        self.assertIn('Synthetic failure', report[0])
        self.assertIn('đã bật lại', report[0])

    def test_when_it_cannot_be_armed_again_it_stays_unarmed_and_says_so(self):
        stale = self.stale(1, at(3, '06:00'))
        plan = self.plan()
        report = []
        with patch.object(self.controller.store, 'reschedule', side_effect=ValueError('Synthetic failure')), \
                patch.object(self.controller, 'start', side_effect=ValueError('Synthetic start failure')):
            self.assertEqual(self.apply_with(plan, report), 0)
        self.assertEqual(self.store.get(stale)['state'], 'paused')
        self.assertNotIn(stale, self.controller.active)
        self.assertIn('chưa được bật', report[0])
        again = self.stale(5, at(3, '09:00'))
        plan = self.plan()
        self.assertTrue(plan['entries'][0]['revive'])
        with patch.object(self.controller.store, 'reschedule', side_effect=ValueError('x')), self.assertRaises(ValueError):
            self.apply_with(plan, None)  # Without a report list the failure is raised.
        self.assertEqual(self.store.get(again)['state'], 'armed')

    def apply_with(self, plan, report):
        with self.clock_patcher_active():
            return apply_plan(self.controller, self.account, self.page, plan, report)

    def test_it_never_uses_the_quarter_hour_before_the_planning_clock(self):
        self.armed(1, at(3, '06:00'))
        plan = self.plan()
        self.assertGreater(plan['entries'][0]['due_at'], CLOCK+SAFE_SECONDS-1)


class CompactDialogTests(unittest.TestCase):
    """The button and the dialog on the Page's schedule tab (hidden Tk, synthetic rows)."""
    setUp = ui_fixtures.PageScheduleUITests.setUp
    start_schedule = ui_fixtures.PageScheduleUITests.start_schedule
    pause_schedule = ui_fixtures.PageScheduleUITests.pause_schedule
    cancel_schedule = ui_fixtures.PageScheduleUITests.cancel_schedule
    panel = ui_fixtures.PageScheduleUITests.panel

    def waiting(self, count):
        rows = []
        for number in range(1, count+1):
            source = dict(self.source, number=number, key='c'*32+':'+str(number), label='Synthetic campaign · Video '+str(number))
            self.sources[number] = source
            row = self.store.create(self.a, self.p, source, 'Caption '+str(number), '#Saved', time.time()+(2+number)*86400)
            self.controller.start(row['id'])
            rows.append(row['id'])
        return rows

    def open_dialog(self, *, facebook=(False, [])):
        panel = self.panel()
        self.assertEqual(str(panel.compact_button['state']), 'normal')
        with patch('teodub.page_schedule_compact.page_times', return_value=TIMES), \
                patch('teodub.page_schedule_compact._facebook_times', return_value=facebook):
            panel.open_compact()
        dialog = panel.compact_window
        self.assertIsNotNone(dialog)
        dialog.withdraw()
        return panel, dialog

    def test_the_button_is_there_and_the_preview_changes_nothing(self):
        ids = self.waiting(3)
        before = {ident: self.store.get(ident) for ident in ids}
        panel, dialog = self.open_dialog()
        self.assertEqual(panel.compact_button['text'], 'Dồn lịch cho liền…')
        self.assertEqual(len(dialog.tree.get_children()), 3)
        self.assertEqual(str(dialog.save_button['state']), 'normal')
        self.assertEqual({ident: self.store.get(ident) for ident in ids}, before)  # A preview never writes.
        with self.store.database() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM schedule_reorders').fetchone()[0], 0)

    def test_save_moves_the_times_earlier_updates_the_panel_and_closes(self):
        ids = self.waiting(3)
        old = {ident: self.store.get(ident)['due_at'] for ident in ids}
        panel, dialog = self.open_dialog()
        with patch('teodub.page_schedule_compact.page_times', return_value=TIMES), \
                patch('teodub.page_schedule_compact._facebook_times', return_value=(False, [])):
            dialog.save()
        for ident in ids:
            row = self.store.get(ident)
            self.assertLess(row['due_at'], old[ident])
            self.assertEqual(row['state'], 'armed')
        self.assertIn('Đã dồn lịch cho liền: 3 lịch', panel.status.get())
        self.assertFalse(dialog.winfo_exists())
        self.owner.submit_page_browser.assert_not_called()

    def test_a_page_with_the_facebook_schedule_on_shows_the_reason_and_cannot_save(self):
        ids = self.waiting(2)
        before = {ident: self.store.get(ident) for ident in ids}
        panel, dialog = self.open_dialog(facebook=(True, []))
        self.assertEqual(str(dialog.save_button['state']), 'disabled')
        self.assertIn('Hẹn giờ đăng trên Facebook', dialog.status.get())
        self.assertEqual({ident: self.store.get(ident) for ident in ids}, before)

    def test_a_compact_page_says_so_and_the_window_follows_the_panel(self):
        ids = self.waiting(1)
        with patch('teodub.page_schedule_compact.page_times', return_value=TIMES), \
                patch('teodub.page_schedule_compact._facebook_times', return_value=(False, [])):
            plan = build_plan(self.controller, self.a, self.p)
            apply_plan(self.controller, self.a, self.p, plan)
        panel, dialog = self.open_dialog()
        self.assertEqual(str(dialog.save_button['state']), 'disabled')
        self.assertIn('không có gì để dồn', dialog.summary.get())
        panel.destroy()
        self.assertFalse(dialog.winfo_exists())

    def test_a_leftover_validate_mark_is_listed_saved_and_a_failure_keeps_the_window_open(self):
        ids = self.waiting(2)
        self.store.update(ids[1], phase='validate')
        panel, dialog = self.open_dialog()
        self.assertIn('dấu "đang kiểm tra" cũ', dialog.summary.get())
        self.assertIn('(dọn dấu cũ)', ' '.join(str(dialog.tree.item(i, 'values')) for i in dialog.tree.get_children()))
        patches = (patch('teodub.page_schedule_compact.page_times', return_value=TIMES),
                   patch('teodub.page_schedule_compact._facebook_times', return_value=(False, [])),
                   patch.object(self.store, 'reschedule', side_effect=ValueError('Synthetic failure')))
        with patches[0], patches[1], patches[2]:
            dialog.save()
        self.assertTrue(dialog.winfo_exists())  # The owner reads what could not move.
        self.assertIn('Synthetic failure', dialog.status.get())
        self.assertIn('Chưa xong', panel.status.get())
        self.assertEqual(str(dialog.save_button['state']), 'disabled')


if __name__ == '__main__':
    unittest.main()
