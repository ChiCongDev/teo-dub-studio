"""25/11/2026 19:00 (other PC, F2, Sài Thật Nói Thật, Video 794): Chrome had just been opened, Tèo clicked the account button and
then waited 30 s for a menu that never showed ("Chưa đọc được danh tính đang chọn…"); it never clicked again. 3 minutes later the
same switch worked. Seen 5 times on the two PCs. A click Facebook drops while the page is still starting is now clicked again, then
the page is reloaded once, and only then the post stops, with a picture. Real Chromium over fixture pages; it never clicks Publish."""
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from tests.test_facebook_page_identity import fixture_24_10
from teodub import facebook_page_identity as identity
from teodub.facebook_accounts import FacebookAccounts
from teodub.facebook_page_identity import ensure_page_actor


def dropped_fixture(mode, delay_ms=0):
    """fixture_24_10 whose account button drops clicks. 'first': only the first click is dropped. 'reload': every click until
    the page is reloaded. 'always': every click. 'slow': the menu opens `delay_ms` after the click (nothing dropped).
    'unmarked': the menu works but "Select profile" marks no profile as selected."""
    drop = {'first': 'clicks===1', 'reload': 'broken', 'always': 'true', 'slow': 'false', 'unmarked': 'false'}[mode]
    script = f'''<script>
    let clicks=0;const broken=!localStorage.reloaded;localStorage.reloaded='1';
    const opened=toggle;
    toggle=function(){{clicks++;window.clicks=clicks;if({drop})return;
      if('{mode}'==='slow')setTimeout(opened,{delay_ms});else opened();}};
    if('{mode}'==='unmarked'){{const shown=showProfiles;showProfiles=function(){{shown();
      document.getElementById('current').setAttribute('aria-label','Phú thọ');
      document.getElementById('page-choice').setAttribute('aria-label','Page Demo, 3 notifications');}};}}
    document.addEventListener('keydown',e=>{{if(e.key==='Escape')document.getElementById('profile').hidden=true;}});
    </script>'''
    return fixture_24_10()+script


class MenuMissingTests(unittest.TestCase):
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
        account = registry.add_account('Test account')
        self.target = registry.save_page(account['id'], 'Page Demo', 'facebook.com/profile.php?id=123', '123')
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.loads = []
        self.html = ''
        def serve(route):
            self.loads.append(route.request.url)
            route.fulfill(body=self.html, content_type='text/html')
        self.context.route('https://www.facebook.com/**', serve)
        for patcher in (patch.object(identity, 'STUCK_MENU_SECONDS', 1), patch.object(identity, '_save_picture')):
            setattr(self, 'p_'+patcher.attribute, patcher.start())
            self.addCleanup(patcher.stop)
        self.tab = self.context.new_page()

    def open(self, mode, delay_ms=0):
        self.html = dropped_fixture(mode, delay_ms)
        self.loads.clear()
        self.tab.goto(self.target['url'])

    def actor(self):
        return ensure_page_actor(self.context, self.tab, self.target)

    def pictures(self):
        return [call.args[1] if len(call.args) > 1 else call.kwargs.get('name', 'menu-ket')
                for call in self.p__save_picture.call_args_list]

    def test_a_dropped_click_is_clicked_again_and_the_page_is_chosen(self):
        self.open('first')
        result = self.actor()
        self.assertTrue(result['switched'])
        self.assertEqual(self.tab.evaluate('localStorage.actor'), 'Page Demo')
        self.assertEqual(self.tab.evaluate('localStorage.switches'), '1')  # Chosen exactly once.
        self.assertEqual(len(self.loads), 1)  # No reload needed.
        self.assertEqual(self.pictures(), [])

    def test_clicks_dropped_until_reload_are_fixed_by_one_reload(self):
        self.open('reload')
        result = self.actor()
        self.assertTrue(result['switched'])
        self.assertEqual(self.tab.evaluate('localStorage.switches'), '1')
        self.assertEqual(len(self.loads), 2)  # The first load and exactly one reload.

    def test_a_menu_that_never_opens_stops_the_post_with_a_picture(self):
        self.open('always')
        with self.assertRaisesRegex(ValueError, 'không mở ra.*chưa nhập hoặc đăng bài'):
            self.actor()
        self.assertEqual(len(self.loads), 2)
        self.assertEqual(self.pictures(), ['menu-khong-mo'])
        self.assertIsNone(self.tab.evaluate('localStorage.switches'))  # No Page chosen.
        self.assertIsNone(self.tab.evaluate('localStorage.posts'))  # Nothing published.
        self.assertTrue(self.tab.evaluate("document.getElementById('composer').hidden"))

    def test_a_tab_that_holds_a_composer_is_never_reloaded(self):
        self.open('always')
        self.tab.evaluate("document.getElementById('composer').hidden=false")
        with self.assertRaisesRegex(ValueError, 'hộp soạn bài'):
            self.actor()
        self.assertEqual(len(self.loads), 1)
        self.assertFalse(self.tab.evaluate("document.getElementById('composer').hidden"))

    def test_a_slow_menu_that_opens_in_time_is_clicked_once(self):
        self.open('slow', delay_ms=600)
        result = self.actor()
        self.assertTrue(result['switched'])
        self.assertEqual(len(self.loads), 1)
        self.assertEqual(self.tab.evaluate('localStorage.switches'), '1')

    def test_a_list_without_a_selected_profile_leaves_a_picture(self):
        self.open('unmarked')
        with self.assertRaisesRegex(ValueError, 'Chưa đọc được danh tính'):
            identity._selector(self.tab, recover=True, timeout=3)
        self.assertEqual(self.pictures(), ['chua-doc-duoc'])
        self.assertIsNone(self.tab.evaluate('localStorage.switches'))

    def test_the_menu_wait_comes_before_the_overall_limit(self):
        # Owner 26/11: wait 60 s, longer than the 30 s limit; the click must still be repeated, not the post stopped.
        self.open('first')
        with patch.object(identity, 'STUCK_MENU_SECONDS', 2):
            dialog, rows, active = identity._selector(self.tab, recover=True, timeout=1)
        self.assertEqual(self.tab.evaluate('window.clicks'), 2)
        self.assertEqual(active['name'], 'Phú thọ')

    def test_without_recovery_nothing_changes(self):
        self.open('always')
        with self.assertRaisesRegex(ValueError, 'Chưa đọc được danh tính'):
            identity._selector(self.tab, timeout=2)
        self.assertEqual(len(self.loads), 1)
        self.assertEqual(self.tab.evaluate('window.clicks'), 1)  # Clicked once, as before.
        self.assertEqual(self.pictures(), [])


class OwnerTimesTests(unittest.TestCase):
    def test_the_owner_chose_60_seconds_for_both_menu_faults(self):
        self.assertEqual(identity.STUCK_MENU_SECONDS, 60)
        self.assertEqual(identity.SELECTOR_SECONDS, 30)  # 02/11: the plain wait stays 30 s.
        self.assertEqual(identity.STUCK_REOPENS, 2)


if __name__ == '__main__':
    unittest.main()
