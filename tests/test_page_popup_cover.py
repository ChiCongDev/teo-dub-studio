"""25/11/2026 11:00: du lịch toàn cầu's post stopped at "See all profiles": a Facebook popup layer lay over the account menu
(Playwright: '<div tabindex="-1"> from <div class="__fb-light-mode …"> subtree intercepts pointer events'), and the numbers read
at 11:03 stopped the same way. Playwright never delivers a click another element would receive, so nothing was chosen.
Now the first covered click saves a picture, then Escape / reopen / one reload, as for a stuck menu; only then the post stops.
Real Chromium over fixture pages (no Facebook, no user profile); it never clicks Publish."""
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from tests.test_facebook_page_identity import fixture_24_10
from teodub import facebook_page_identity as identity
from teodub.facebook_accounts import FacebookAccounts
from teodub.facebook_page_identity import ensure_page_actor


def covered_fixture(mode):
    """fixture_24_10 (the English layout) with a full-window Facebook-style layer over it.
    'escape': the layer opens with the account menu and Escape closes only the layer (the menu stays open).
    'reload': the layer opens with the menu until the page is reloaded; Escape closes the menu underneath, not the layer.
    'always': the layer is there from the start and never goes away.
    'start-escape' / 'start-reload': the layer is there from the start, over the account button itself (third PC, MukBang tàu
    điện, 25/11 20:40 and 26/11 05:45); Escape closes it, or only a reload does."""
    layer = ('<div class="__fb-light-mode"><div id="cover" tabindex="-1" hidden '
             'style="position:fixed;inset:0;z-index:9;background:rgba(0,0,0,.2)">Popup</div></div>')
    script = f'''<script>
    const mode='{mode}';
    let coverOn=true;
    if(mode==='reload'||mode==='start-reload'){{coverOn=!localStorage.reloaded;localStorage.reloaded='1';}}
    const cover=document.getElementById('cover');
    if(mode==='always'||mode==='start-escape'||(mode==='start-reload'&&coverOn))cover.hidden=false;
    let escaped=false;
    const opened=toggle;
    toggle=function(){{opened();
      if(!document.getElementById('profile').hidden&&coverOn&&!escaped&&!mode.startsWith('start'))cover.hidden=false;}};
    document.addEventListener('keydown',e=>{{if(e.key!=='Escape')return;
      if((mode==='escape'||mode==='start-escape')&&!cover.hidden){{cover.hidden=true;escaped=true;return;}}
      document.getElementById('profile').hidden=true;}});
    </script>'''
    return fixture_24_10()+layer+script


class PopupCoverTests(unittest.TestCase):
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
        for patcher in (patch.object(identity, 'MENU_CLICK_MS', 1000), patch.object(identity, '_save_picture')):
            setattr(self, 'p_'+patcher.attribute, patcher.start())
            self.addCleanup(patcher.stop)
        self.tab = self.context.new_page()

    def open(self, mode):
        self.html = covered_fixture(mode)
        self.loads.clear()
        self.tab.goto(self.target['url'])

    def actor(self):
        return ensure_page_actor(self.context, self.tab, self.target)

    def pictures(self):
        return [call.args[1:] or (call.kwargs.get('name'),) for call in self.p__save_picture.call_args_list]

    def test_a_popup_that_escape_closes_is_closed_and_the_page_is_chosen(self):
        self.open('escape')
        result = self.actor()
        self.assertTrue(result['switched'])
        self.assertEqual(self.tab.evaluate('localStorage.actor'), 'Page Demo')
        self.assertEqual(self.tab.evaluate('localStorage.switches'), '1')  # Chosen exactly once.
        self.assertEqual(len(self.loads), 1)  # No reload needed.
        self.assertEqual(self.pictures(), [('bi-che',)])  # One picture of what covered the menu.

    def test_a_popup_that_stays_until_reload_is_fixed_by_one_reload(self):
        self.open('reload')
        result = self.actor()
        self.assertTrue(result['switched'])
        self.assertEqual(self.tab.evaluate('localStorage.switches'), '1')
        self.assertEqual(len(self.loads), 2)  # The first load and exactly one reload.

    def test_a_popup_over_the_account_button_that_escape_closes(self):
        self.open('start-escape')
        result = self.actor()
        self.assertTrue(result['switched'])
        self.assertEqual(self.tab.evaluate('localStorage.switches'), '1')
        self.assertEqual(len(self.loads), 1)
        self.assertEqual(self.pictures(), [('bi-che',)])

    def test_a_popup_over_the_account_button_until_reload(self):
        self.open('start-reload')
        result = self.actor()
        self.assertTrue(result['switched'])
        self.assertEqual(self.tab.evaluate('localStorage.switches'), '1')
        self.assertEqual(len(self.loads), 2)

    def test_a_popup_that_never_goes_stops_the_post_with_a_clear_reason(self):
        self.open('always')
        with self.assertRaisesRegex(ValueError, 'che menu tài khoản.*chưa nhập hoặc đăng bài'):
            self.actor()
        self.assertEqual(len(self.loads), 2)
        self.assertEqual(self.pictures(), [('bi-che',), ('bi-che',)])  # When first seen, and after the reload.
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

    def test_without_recovery_the_covered_click_fails_as_before(self):
        self.open('always')
        with self.assertRaisesRegex(PlaywrightError, 'intercepts pointer events'):
            identity._selector(self.tab, timeout=3)
        self.assertEqual(len(self.loads), 1)
        self.p__save_picture.assert_not_called()


if __name__ == '__main__':
    unittest.main()
