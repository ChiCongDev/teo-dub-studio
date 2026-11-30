"""Owner request, 26/11/2026: the "Hẹn giờ đăng trên Facebook…" and "Tắt hẹn giờ" buttons, the note line and the message window.

What these tests check:
- The buttons sit right after "Mở Shopee" and work on the Page chosen in the list.
- The days are asked for, and nothing starts without the owner's yes.
- Turning it off asks first.
Disposable folders only; no Chrome, no Facebook."""
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from teodub import page_schedule_facebook as fb
from teodub.facebook_ui import FacebookTab


class FacebookScheduleButtonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = tk.Tk()
        self.root.withdraw()
        self.studio = SimpleNamespace(data_dir=Path(self.temp.name), closing=False, closed=False,
                                      login_pending=False, campaign_busy=False, process=None)
        self.enterContext(patch('teodub.facebook_ui.create_page_bridge', return_value=Mock(enabled=False)))
        self.enterContext(patch.object(fb, 'page_times', return_value=['11:00', '17:20']))
        notebook = ttk.Notebook(self.root)
        self.tab = FacebookTab(notebook, self.studio)
        notebook.add(self.tab, text='Quản lý Page')
        self.addCleanup(self.root.destroy)
        with patch('teodub.facebook_ui.simpledialog.askstring', return_value='Nick chính'):
            self.tab.add_account()
        self.page = self.tab.store.save_page(self.tab.account_id, 'du lịch toàn cầu', 'https://www.facebook.com/profile.php?id=555', '555')
        self.tab.reload()

    def choose(self):
        self.tab.tree.selection_set(self.page['id'])
        self.tab.update()
        self.tab.refresh_buttons()

    def test_the_buttons_follow_shopee_and_need_a_chosen_page(self):
        buttons = self.tab.shopee_button.master.pack_slaves()
        at = buttons.index(self.tab.shopee_button)
        self.assertEqual(buttons[at+1:at+3], [self.tab.facebook_schedule_button, self.tab.facebook_schedule_off_button])
        self.assertEqual(self.tab.facebook_schedule_button.cget('text'), 'Hẹn giờ đăng trên Facebook…')
        self.tab.refresh_buttons()
        self.assertEqual(str(self.tab.facebook_schedule_button.cget('state')), 'disabled')
        self.choose()
        self.assertEqual(str(self.tab.facebook_schedule_button.cget('state')), 'normal')
        self.assertEqual(str(self.tab.facebook_schedule_off_button.cget('state')), 'disabled')  # Not on yet.
        self.tab.set_advanced_visible(True)
        buttons = self.tab.shopee_button.master.pack_slaves()
        self.assertEqual(buttons.index(self.tab.facebook_schedule_button), buttons.index(self.tab.shopee_button)+1)

    def test_turning_on_asks_the_days_then_yes_and_shows_the_countdown(self):
        self.choose()
        with patch('teodub.page_schedule_facebook_ui.simpledialog.askinteger', return_value=3) as days, \
                patch('teodub.page_schedule_facebook_ui.messagebox.askyesno', return_value=False) as ask:
            self.assertFalse(self.tab.facebook_schedule_button.invoke())
        self.assertIn('tính cả hôm nay', days.call_args.args[1])
        self.assertIn('chưa đủ video', ask.call_args.args[1])  # No video scheduled on this Page yet.
        self.assertIn('KHÔNG đổi được bài trên Facebook', ask.call_args.args[1])
        self.assertFalse(fb.entry(self.tab.get_page_scheduler().store, self.tab.account_id, self.page['id']).get('enabled'))
        with patch('teodub.page_schedule_facebook_ui.simpledialog.askinteger', return_value=3), \
                patch('teodub.page_schedule_facebook_ui.messagebox.askyesno', return_value=True):
            self.assertTrue(self.tab.facebook_schedule_button.invoke())
        item = fb.entry(self.tab.get_page_scheduler().store, self.tab.account_id, self.page['id'])
        self.assertEqual((item['enabled'], item['days']), (True, 3))
        self.tab.refresh_facebook_schedule_note()
        self.assertIn('Hẹn giờ Facebook — du lịch toàn cầu: Đang bật 3 ngày', self.tab.facebook_schedule_note.get())
        self.assertIn('còn 3 ngày', self.tab.facebook_schedule_note.get())
        self.tab.refresh_buttons()
        self.assertEqual(str(self.tab.facebook_schedule_off_button.cget('state')), 'normal')

    def test_cancelling_the_days_changes_nothing(self):
        self.choose()
        with patch('teodub.page_schedule_facebook_ui.simpledialog.askinteger', return_value=None), \
                patch('teodub.page_schedule_facebook_ui.messagebox.askyesno') as ask:
            self.assertFalse(self.tab.facebook_schedule_button.invoke())
        ask.assert_not_called()
        self.assertEqual(fb.load(self.tab.get_page_scheduler().store)['pages'], {})

    def test_turning_off_asks_first(self):
        self.choose()
        store = self.tab.get_page_scheduler().store
        fb.enable(store, self.tab.account_id, self.page['id'], 2)
        self.tab.refresh_buttons()  # The tab's poll does this every quarter second.
        self.assertEqual(str(self.tab.facebook_schedule_off_button.cget('state')), 'normal')
        with patch('teodub.page_schedule_facebook_ui.messagebox.askyesno', return_value=False) as ask:
            self.assertFalse(self.tab.facebook_schedule_off_button.invoke())
        ask.assert_called_once()
        self.assertTrue(fb.entry(store, self.tab.account_id, self.page['id'])['enabled'])
        with patch('teodub.page_schedule_facebook_ui.messagebox.askyesno', return_value=True) as ask:
            self.assertTrue(self.tab.facebook_schedule_off_button.invoke())
        self.assertIn('vẫn được Facebook đăng', ask.call_args.args[1])
        self.assertFalse(fb.entry(store, self.tab.account_id, self.page['id'])['enabled'])

    def test_a_message_window_does_not_stop_teo_and_the_newest_replaces_the_last(self):
        first = self.tab.facebook_schedule_notice('Hẹn giờ đăng trên Facebook — thiếu video', 'du lịch toàn cầu: thiếu 2 video')
        second = self.tab.facebook_schedule_notice('Hẹn giờ đăng trên Facebook — thiếu video', 'du lịch toàn cầu: thiếu 1 video')
        self.assertFalse(first.winfo_exists())
        self.assertTrue(second.winfo_exists())
        self.assertIsNone(second.grab_current())  # Not modal: Tèo keeps working.


if __name__ == '__main__':
    unittest.main()
