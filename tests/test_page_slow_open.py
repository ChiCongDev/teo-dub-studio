"""25/11/2026 19:00 (third PC, F12, Love Sashimi, Video 3): Tèo opened the Page in the post's own new tab and Facebook did not
finish loading it in 45 s ("Page.goto: Timeout 45000ms exceeded … waiting until "domcontentloaded""). The post stopped at once,
before any Page was chosen or anything typed, and the screen read "Chrome chờ 45 giây mà nút/ô trên Facebook chưa sẵn sàng".
Now a Page that loads too slowly is opened once more; only a second slow load stops the post, with a message that says so.
Real Chromium over fixture pages (no Facebook, no user profile)."""
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from tests.test_page_browser_dom import fixture
from teodub import facebook_web_post as web_post
from teodub.chrome_errors import brief
from teodub.facebook_accounts import FacebookAccounts
from teodub.facebook_web_post import BrowserPagePublisher

GOTO_TIMEOUT = ('Page.goto: Timeout 45000ms exceeded.\nCall log:\n'
                '  - navigating to "https://www.facebook.com/profile.php?id=61596728156368", waiting until "domcontentloaded"\n')


class SlowPageOpenTests(unittest.TestCase):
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
        self.account = registry.add_account('Offline account')
        self.target = registry.save_page(self.account['id'], 'Page Demo', 'https://www.facebook.com/profile.php?id=123', '123')
        self.publisher = BrowserPagePublisher(self.temp.name)
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.opens = 0
        self.slow = 0  # How many openings of the Page never answer.
        self.refuse = False
        self.held = []
        def route(request_route):
            request = request_route.request
            if request.is_navigation_request() and urlsplit(request.url).path == '/profile.php':
                self.opens += 1
                if self.refuse:
                    request_route.abort('namenotresolved')
                    return
                if self.opens <= self.slow:
                    self.held.append(request_route)  # Never answered: Facebook still loading.
                    return
            request_route.fulfill(status=200, content_type='text/html', body=fixture())
        self.context.route('**/*', route)
        patcher = patch.object(web_post, 'PAGE_OPEN_SECONDS', 1)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.progress = []

    def prepare(self):
        post = self.publisher.store.save_draft(self.account['id'], self.target['id'], 'Hello world', (),
                                               delivery_mode='browser', browser_finish_mode='tool')
        self.post_id = post['id']
        return self.publisher.prepare(self.context, self.account['id'], self.target['id'], post['id'],
                                      progress=self.progress.append)

    def saved(self):
        return self.publisher.store.post(self.account['id'], self.target['id'], self.post_id)

    def test_a_page_slow_once_is_opened_again_and_the_post_is_prepared(self):
        self.slow = 1
        result = self.prepare()
        self.assertEqual(result['state'], 'review')
        self.assertEqual(self.opens, 2)  # The slow opening and exactly one more.
        self.assertTrue(any('tải chậm' in line for line in self.progress))

    def test_a_page_that_stays_slow_stops_before_anything_is_typed(self):
        self.slow = 99
        with self.assertRaisesRegex(ValueError, 'chưa tải xong.*chưa nhập hoặc đăng bài'):
            self.prepare()
        self.assertEqual(self.opens, 2)  # Opened twice, never a third time.
        saved = self.saved()
        self.assertEqual(saved['state'], 'failed')  # Failed before the composer: a new attempt is safe.
        self.assertIn('chưa tải xong', saved['message'])

    def test_a_page_that_answers_at_once_is_opened_once(self):
        self.assertEqual(self.prepare()['state'], 'review')
        self.assertEqual(self.opens, 1)

    def test_other_opening_errors_are_not_repeated(self):
        self.refuse = True
        with self.assertRaisesRegex(PlaywrightError, 'ERR_NAME_NOT_RESOLVED'):
            self.prepare()
        self.assertEqual(self.opens, 1)
        self.assertEqual(self.saved()['state'], 'failed')


class SlowPageWordsTests(unittest.TestCase):
    def test_a_page_that_did_not_load_reads_as_such(self):
        self.assertEqual(brief(GOTO_TIMEOUT), 'Trang Facebook chưa tải xong sau 45 giây.')

    def test_a_button_timeout_still_reads_as_before(self):
        text = brief('Locator.click: Timeout 5000ms exceeded.\nCall log:\n  - waiting for x\n')
        self.assertEqual(text, 'Chrome chờ 5 giây mà nút/ô trên Facebook chưa sẵn sàng.')

    def test_the_owner_times(self):
        self.assertEqual(web_post.PAGE_OPEN_SECONDS, 45)  # As before 26/11, for each opening.
        self.assertEqual(web_post.PAGE_OPEN_TRIES, 2)


if __name__ == '__main__':
    unittest.main()
