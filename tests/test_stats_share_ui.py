"""The "Web số liệu…" window (owner 14/12/2026): offline, temp folder, the sender replaced by a stand-in."""
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from teodub import stats_share, stats_share_ui
from tests.test_stats_share import KEY, MACHINE, code_for, write_accounts


class StatsShareWindowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.sender = Mock()
        self.studio = SimpleNamespace(data_dir=self.data, stats_share=self.sender)
        self.errors = self.enterContext(patch('teodub.stats_share_ui.messagebox.showerror'))
        self.sealed = {}
        self.enterContext(patch('teodub.stats_share.seal_key', side_effect=lambda data, machine, key: self.sealed.update({machine: key})))
        self.window = stats_share_ui.open_window(self.root, self.studio)
        self.addCleanup(lambda: self.window.winfo_exists() and self.window.close())

    def test_opened_without_a_code_only_the_code_can_be_given(self):
        self.assertIn('Chưa có mã kết nối', self.window.status.get())
        self.assertEqual(str(self.window.enabled_box.cget('state')), 'disabled')
        self.assertEqual(str(self.window.send_button.cget('state')), 'disabled')
        self.assertEqual(str(self.window.forget_button.cget('state')), 'disabled')
        self.assertEqual(str(self.window.preview_button.cget('state')), 'normal')
        self.assertEqual(self.window.code_entry.cget('show'), '•')
        self.sender.send_now.assert_not_called()
        self.assertFalse((self.data/stats_share.FOLDER).exists())

    def test_a_wrong_code_is_refused_and_nothing_is_saved(self):
        self.window.code.set('TEO1.saima')
        self.window.save_button.invoke()
        self.errors.assert_called_once()
        self.assertFalse((self.data/stats_share.FOLDER).exists())
        self.assertEqual(self.window.code.get(), 'TEO1.saima')
        self.sender.send_now.assert_not_called()

    def test_saving_a_code_turns_sending_on_and_sends_once_now(self):
        self.window.code.set(code_for())
        self.window.save_button.invoke()
        self.errors.assert_not_called()
        self.assertEqual(self.sealed, {MACHINE: KEY})
        settings = stats_share.load_settings(self.data)
        self.assertEqual((settings['enabled'], settings['machine'], settings['url']), (True, MACHINE, 'https://so-lieu.example.com'))
        self.assertEqual(self.window.code.get(), '')  # The key does not stay in the window.
        self.sender.send_now.assert_called_once()
        self.assertTrue(self.window.enabled.get())
        self.assertTrue(self.window.status.get().startswith('Đang gửi… Máy “Máy phòng 1”'))
        self.assertEqual(str(self.window.send_button.cget('state')), 'disabled')
        stats_share.write_status(self.data, dict(result='ok', last_ok=time.time(), last_try=time.time(), pages=3))
        self.window.refresh()
        self.assertNotIn('Đang gửi…', self.window.status.get())
        self.assertIn('(3 Page)', self.window.status.get())
        self.assertEqual(str(self.window.send_button.cget('state')), 'normal')

    def test_the_box_turns_sending_off_and_on(self):
        stats_share.save_settings(self.data, dict(enabled=True, url='https://so-lieu.example.com', machine=MACHINE))
        self.window.refresh()
        self.window.enabled_box.invoke()
        self.assertFalse(stats_share.load_settings(self.data)['enabled'])
        self.sender.send_now.assert_not_called()
        self.window.enabled_box.invoke()
        self.assertTrue(stats_share.load_settings(self.data)['enabled'])
        self.sender.send_now.assert_called_once()

    def test_send_now_asks_the_sender(self):
        stats_share.save_settings(self.data, dict(enabled=False, url='https://so-lieu.example.com', machine=MACHINE))
        self.window.refresh()
        self.window.send_button.invoke()
        self.sender.send_now.assert_called_once()
        self.assertIn('Đang gửi…', self.window.status.get())
        self.window.asked_at = time.time()-stats_share_ui.SEND_WAIT_SECONDS-1
        self.window.refresh()
        self.assertNotIn('Đang gửi…', self.window.status.get())  # Never stuck on "sending".

    def test_forgetting_the_code_asks_first(self):
        stats_share.save_settings(self.data, dict(enabled=True, url='https://so-lieu.example.com', machine=MACHINE))
        (self.data/stats_share.FOLDER/'key.bin').write_bytes(b'sealed')
        self.window.refresh()
        with patch('teodub.stats_share_ui.messagebox.askyesno', return_value=False):
            self.window.forget_button.invoke()
        self.assertTrue((self.data/stats_share.FOLDER/'key.bin').exists())
        with patch('teodub.stats_share_ui.messagebox.askyesno', return_value=True):
            self.window.forget_button.invoke()
        self.assertFalse((self.data/stats_share.FOLDER/'key.bin').exists())
        self.assertEqual(stats_share.load_settings(self.data)['machine'], '')
        self.assertIn('Chưa có mã kết nối', self.window.status.get())
        self.assertEqual(str(self.window.enabled_box.cget('state')), 'disabled')

    def test_preview_shows_exactly_what_would_be_sent(self):
        write_accounts(self.data)
        self.window.preview_button.invoke()
        self.assertEqual(str(self.window.preview_button.cget('state')), 'disabled')
        deadline = time.monotonic()+5
        while self.window.preview_window is None and time.monotonic() < deadline:
            self.window.poll()
            self.root.update()
            time.sleep(.02)
        text = self.window.preview_window.text.get('1.0', 'end')
        self.assertIn('Tài khoản chính · Du lịch toàn cầu (ID 1000000001)', text)
        self.assertIn('Nick phụ · Mẹ Thiên Nhiên', text)
        self.assertIn('Tổng: 3 Page', text)
        self.assertIn('— Nội dung gửi đi, đúng từng chữ —', text)
        sent = json.loads(text.split('— Nội dung gửi đi, đúng từng chữ —', 1)[1])
        self.assertEqual([page['ten'] for page in sent['trang']], ['Du lịch toàn cầu', 'Thế giới động vật', 'Mẹ Thiên Nhiên'])
        self.assertEqual(str(self.window.preview_window.text.cget('state')), 'disabled')
        self.assertEqual(str(self.window.preview_button.cget('state')), 'normal')
        self.sender.send_now.assert_not_called()

    def test_preview_of_a_damaged_list_is_a_message(self):
        (self.data/'page-publishing').mkdir(parents=True)
        (self.data/'page-publishing'/'accounts.json').write_text('{', encoding='utf-8')
        self.window.preview_button.invoke()
        deadline = time.monotonic()+5
        while not self.errors.called and time.monotonic() < deadline:
            self.window.poll()
            time.sleep(.02)
        self.assertIn('Chưa đọc được số liệu của máy này', self.errors.call_args.args[1])
        self.assertIsNone(self.window.preview_window)

    def test_one_window_per_teo(self):
        self.assertIs(stats_share_ui.open_window(self.root, self.studio), self.window)
        self.window.close()
        other = stats_share_ui.open_window(self.root, self.studio)
        self.addCleanup(other.close)
        self.assertIsNot(other, self.window)

    def test_without_a_running_sender_one_is_started(self):
        self.window.close()
        studio = SimpleNamespace(data_dir=self.data, stats_share=None)
        started = Mock()
        with patch('teodub.stats_share.start_in_background', return_value=started) as start:
            window = stats_share_ui.open_window(self.root, studio)
            self.addCleanup(window.close)
            window.code.set(code_for())
            window.save_button.invoke()
        start.assert_called_once_with(self.data)
        started.send_now.assert_called_once()
        self.assertIs(studio.stats_share, started)


class PageTabButtonTests(unittest.TestCase):
    def test_the_page_tab_button_opens_the_window(self):
        from teodub.facebook_ui import FacebookTab
        with tempfile.TemporaryDirectory() as data:
            root = tk.Tk()
            root.withdraw()
            try:
                studio = SimpleNamespace(data_dir=Path(data), closing=False, closed=False, login_pending=False, campaign_busy=True,
                                         process=object())
                with patch('teodub.facebook_ui.create_page_bridge', return_value=Mock(enabled=True)), \
                        patch('teodub.facebook_ui.threading.Thread', return_value=Mock()):
                    notebook = ttk.Notebook(root)
                    tab = FacebookTab(notebook, studio)
                    notebook.add(tab, text='Quản lý Page')
                    self.assertEqual(tab.stats_web_button.cget('text'), 'Web số liệu…')
                    self.assertEqual(tab.stats_web_button.winfo_manager(), 'pack')
                    with patch('teodub.stats_share_ui.open_window') as opened:
                        tab.stats_web_button.invoke()
                    opened.assert_called_once_with(tab, studio)
                    with patch('teodub.stats_share_ui.open_window', side_effect=RuntimeError('hỏng')), \
                            patch('teodub.facebook_ui.messagebox.showerror') as error:
                        tab.stats_web_button.invoke()
                    self.assertIn('Chưa mở được cửa sổ Web số liệu', error.call_args.args[1])
                    tab.set_advanced_visible(True)
                    self.assertEqual(tab.stats_web_button.winfo_manager(), 'pack')
                    self.assertEqual(tab.stats_web_button.master.pack_slaves()[-1], tab.stats_web_button)
            finally:
                root.destroy()


if __name__ == '__main__':
    unittest.main()
