"""09/12/2026 (owner, du lịch toàn cầu / tài khoản cá nhân): Facebook now opens a Page's "What's on your mind?" on its own page
/post/create. The old publisher stopped with "Facebook đã chuyển tab sang một trang không phải Page (/post/create)".

The fixture copies what was seen live on 09/12 (work/20261209-fb-new-composer/look*, look-dom): one "Create post" dialog; the
Page name in the preview sits under an inert layer until a video is chosen; choosing the video empties the file picker at once;
the text box becomes "Describe your reel...", "Uploaded media" holds one item with its length, "Loading..." and "Remove video";
for a moment two players show the file, then no player is left in the dialog; the preview heading names the Page; "Uploading N%",
"Checking for copyrighted content", then "You're good to go! No copyright issues were detected." (or "Your reel is safe to
publish!"); Save as draft / Schedule / Post on that one screen, Post enabled at once.
10/12/2026 (owner, F2 PC, Vietnamese Facebook, screenshots): the same page says "Đang kiểm tra nội dung có bản quyền", then
"Thước phim của bạn an toàn để đăng!"; before this, every post there waited 15 minutes and stopped.
21/12/2026 (owner, F17 Sinh Tồn Trên Đảo hoang on the F2 PC, screenshot): the footer can instead say "Bạn có thể bắt đầu rồi! Chúng tôi
không phát hiện vấn đề nào về bản quyền. Xem chi tiết" with Post enabled; 38 posts of that Page stopped after 15 minutes.
Real Playwright DOM in an isolated offline browser, never a user profile or Facebook."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from teodub.facebook_accounts import FacebookAccounts
from teodub.facebook_web_post import BrowserPagePublisher, COMPOSER_SCRIPT, _local_video, _page_composer

PROFILE = '''
    <button aria-label="Trang cá nhân của bạn" onclick="profile.hidden=!profile.hidden">Profile</button>
    <div id="profile" role="dialog" aria-label="Trang cá nhân của bạn" hidden>
      <h2>Chọn trang cá nhân</h2><button aria-label="Page Demo, đang chọn">Page Demo</button></div>'''
LOCAL = dict(duration=30.2, width=720, height=1280)  # The file as this PC reads it (`_local_video`, patched).
READY = {'good': '<span>You’re good to go! No copyright issues were detected.</span> <button>See details</button>',
         'reel': '<span>Your reel is safe to publish!</span>', None: '<span>Checking for copyrighted content</span>',
         'vi': '<span>Thước phim của bạn an toàn để đăng!</span>',
         'vi-start': '<span>Bạn có thể bắt đầu rồi! Chúng tôi không phát hiện vấn đề nào về bản quyền.</span> <a href="#">Xem chi tiết</a>',
         'vi-checking': '<span>Đang kiểm tra nội dung có bản quyền</span>'}
CHECKING = {'en': '<span>Checking for copyrighted content</span>', 'vi': '<span>Đang kiểm tra nội dung có bản quyền</span>'}
SAFE_VI = 'Thước phim của bạn an toàn để đăng!'
START_VI = 'Bạn có thể bắt đầu rồi! Chúng tôi không phát hiện vấn đề nào về bản quyền.'


def page_html(*, profile=True):
    """The Page: its name and the "What's on your mind?" button that goes to the full-page composer."""
    return f'''<!doctype html><meta charset="utf-8">{PROFILE if profile else ''}
    <main><button>Page Demo</button>
      <button onclick="location.href='https://www.facebook.com/post/create'">What's on your mind?</button>
      <section><h2>Page Demo</h2>old feed author</section></main>'''


SCRIPT = '''
  const player = (box) => { const v = document.createElement('video'); v.width = box; v.height = box;
    Object.defineProperties(v, {duration: {value: DURATION, configurable: true}, videoWidth: {value: WIDTH, configurable: true},
      videoHeight: {value: HEIGHT, configurable: true}});
    v.src = window.blob; return v; };
  document.querySelector('input[type=file]').addEventListener('change', e => {
    window.uploads = (window.uploads || 0) + 1;
    window.blob = URL.createObjectURL(e.target.files[0]);
    e.target.value = '';  // Facebook empties its picker at once.
    title.textContent = 'Create reel';
    box.innerHTML = '<div id="body" role="textbox" contenteditable="true" aria-label="Describe your reel..." style="white-space:pre-wrap"></div>';
    media.innerHTML = '<span>Uploaded media</span><ul><li><span>LENGTH</span><span role="status" aria-label="Loading..."></span>'
      + '<button aria-label="Edit video">Edit</button><button aria-label="Remove video"></button></li></ul>';
    media.querySelector('li').prepend(player(60));
    for (const b of [draft, schedule, post]) b.disabled = false;
    preview.removeAttribute('inert');
    preview.innerHTML = '<span hidden>AUTHOR</span><span>Uploading 5%</span>';
    preview.prepend(player(200));
    setTimeout(() => {
      media.querySelector('[role=status]').remove();
      for (const v of document.querySelectorAll('[role=dialog] video')) v.remove();
      document.body.append(player(200));  // The player leaves the dialog.
      preview.innerHTML = '<button aria-label="Pause"></button><h2><span>AUTHOR</span></h2>';
      notice.innerHTML = 'CHECKING';
      setTimeout(() => { notice.innerHTML = 'READY'; }, 300);
    }, 600);
  });'''


def composer_html(*, author='Page Demo', ready='good', checking='en', length='0:30', duration=30.2, width=720, height=1280):
    """The observed full-page composer, fully offline. `ready`: the line Facebook ends with (None / 'vi-checking': still
    checking); `checking`: the language of the line shown while it checks.
    `length`: the length Facebook prints on the chosen video; `duration`/`width`/`height`: what its players read."""
    script = (SCRIPT.replace('DURATION', str(duration)).replace('WIDTH', str(width)).replace('HEIGHT', str(height))
              .replace('LENGTH', length).replace('AUTHOR', author).replace('CHECKING', CHECKING[checking].replace("'", "\\'"))
              .replace('READY', READY[ready].replace("'", "\\'")))
    return f'''<!doctype html><meta charset="utf-8">
    <div role="banner"><button aria-label="Close" onclick="history.back()">X</button>{PROFILE}</div>
    <section role="dialog" aria-label="Create post"><div role="main">
      <span id="title">Create post</span>
      <form aria-label="Posts">
        <button>People</button>
        <div id="box"><div id="body" role="textbox" contenteditable="true" aria-label="What's on your mind?" style="white-space:pre-wrap"></div></div>
        <button id="add">Add photos or videos or drag and drop</button>
        <input type="file" accept="video/*,image/*" multiple>
        <div id="media"></div>
        <button aria-label="Get messages">Get messages</button>
        <button aria-label="Next"><img alt="Next" width="10" height="10"></button>
        <button aria-label="Post audience Public">Post audience<br>Public</button>
      </form>
      <div id="notice"></div>  <!-- Not "status": window.status is a string. -->
      <button id="draft" disabled>Save as draft</button><button id="schedule" disabled>Schedule</button>
      <button id="post" disabled onclick="window.posts=(window.posts||0)+1">Post</button>
    </div>
    <aside role="complementary" aria-label="Post Preview"><div id="preview" inert><h2><span>{author}</span></h2></div></aside>
    </section>
    <script>{script}</script>'''


class FullPageComposerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = sync_playwright().start()
        cls.browser = cls.runtime.chromium.launch(channel='chrome', headless=True)  # Ephemeral: no profile.

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.runtime.stop()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.registry = FacebookAccounts(self.temp.name)
        self.account = self.registry.add_account('Offline account')
        self.target = self.registry.save_page(self.account['id'], 'Page Demo', 'https://www.facebook.com/profile.php?id=123', '123')
        self.publisher = BrowserPagePublisher(self.temp.name)
        for patcher in (patch.object(BrowserPagePublisher, '_result_checks_enabled', return_value=False),  # As on the owner's PC.
                        patch('teodub.facebook_web_post._local_video', return_value=dict(LOCAL))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.context = self.browser.new_context()
        self.addCleanup(self.context.close)
        self.page = page_html()
        self.composer = composer_html()

        def route(request_route):
            path = urlsplit(request_route.request.url).path
            body = self.composer if path.rstrip('/') == '/post/create' else self.page
            request_route.fulfill(status=200, content_type='text/html', body=body)
        self.context.route('**/*', route)
        self.progress = []

    def draft(self, body='Cá ngừ vây xanh béo ngậy #SashimiNgon', *, video=True):
        paths = []
        if video:
            path = Path(self.temp.name)/'reel.mp4'
            path.write_bytes(b'Local fixture video only')
            paths.append(path)
        return self.publisher.store.save_draft(self.account['id'], self.target['id'], body, paths,
            delivery_mode='browser', browser_finish_mode='tool')

    def prepare(self, post, **kwargs):
        return self.publisher.prepare(self.context, self.account['id'], self.target['id'], post['id'],
                                      progress=self.progress.append, **kwargs)

    def publish(self, post):
        return self.publisher.publish(self.context, self.account['id'], self.target['id'], post['id'])

    def saved(self, post):
        return self.publisher.store.post(self.account['id'], self.target['id'], post['id'])

    def composer_tab(self):
        return next(tab for tab in reversed(self.context.pages) if not tab.is_closed() and _page_composer(tab.url))

    def test_a_video_is_posted_once_on_the_full_page_composer(self):
        post = self.draft()
        prepared = self.prepare(post)
        tab = self.composer_tab()
        review = prepared['browser_review']
        self.assertEqual(prepared['state'], 'review')
        self.assertEqual(review['composer']['layout'], 'page_composer')
        self.assertEqual(review['composer']['media_length'], '0:30')
        self.assertEqual(review['identity']['source'], 'page_composer_opened_from_verified_page')
        self.assertEqual(review['identity']['page_id'], '123')
        self.assertEqual(review['composer']['preview_count'], 1)
        frozen, = review['composer']['video_preview']
        self.assertEqual((frozen['duration'], frozen['width'], frozen['height'], frozen['source']), (30.2, 720, 1280, 'facebook_player'))
        self.assertEqual([x['name'] for x in review['observed_files']], ['reel.mp4'])
        self.assertEqual(tab.evaluate("document.querySelector('input[type=file]').files.length"), 0)
        self.assertEqual(tab.locator('[aria-label="Describe your reel..."]').inner_text(), post['body'])
        self.assertEqual(tab.evaluate('window.uploads'), 1)
        self.assertIsNone(tab.evaluate('window.posts'))
        self.assertTrue(any('bản quyền' in line for line in self.progress))
        done = self.publish(post)
        self.assertEqual(tab.evaluate('window.posts'), 1)
        self.assertTrue(done.get('verification_paused'))
        self.assertNotEqual(self.saved(post)['state'], 'published')  # A click is never a receipt.
        with self.assertRaises(ValueError):
            self.publish(post)
        self.assertEqual(tab.evaluate('window.posts'), 1)
        self.assertEqual(tab.evaluate('window.uploads'), 1)

    def test_the_older_safe_to_publish_line_also_counts(self):
        self.composer = composer_html(ready='reel')
        post = self.draft()
        self.assertEqual(self.prepare(post)['browser_review']['composer']['layout'], 'page_composer')
        self.publish(post)
        self.assertEqual(self.composer_tab().evaluate('window.posts'), 1)

    def test_a_vietnamese_facebook_posts_once_after_its_safe_line(self):
        self.composer = composer_html(ready='vi', checking='vi')
        post = self.draft()
        with patch('teodub.facebook_web_post.UPLOAD_WAIT_SECONDS', 20):  # The old reader waited here until it stopped.
            prepared = self.prepare(post)
        tab = self.composer_tab()
        self.assertEqual(prepared['state'], 'review')
        self.assertEqual(prepared['browser_review']['composer']['layout'], 'page_composer')
        self.assertEqual(tab.locator('[role=textbox]').inner_text(), post['body'])
        self.assertIsNone(tab.evaluate('window.posts'))
        self.publish(post)
        self.assertEqual(tab.evaluate('window.posts'), 1)
        with self.assertRaises(ValueError):
            self.publish(post)
        self.assertEqual((tab.evaluate('window.posts'), tab.evaluate('window.uploads')), (1, 1))

    def test_a_vietnamese_facebook_saying_you_can_start_posts_once(self):
        self.composer = composer_html(ready='vi-start', checking='vi')
        post = self.draft()
        with patch('teodub.facebook_web_post.UPLOAD_WAIT_SECONDS', 20):  # The old reader waited here until it stopped.
            prepared = self.prepare(post)
        tab = self.composer_tab()
        self.assertEqual(prepared['state'], 'review')
        self.assertEqual(tab.locator('[role=textbox]').inner_text(), post['body'])
        self.assertIsNone(tab.evaluate('window.posts'))
        self.publish(post)
        self.assertEqual((tab.evaluate('window.posts'), tab.evaluate('window.uploads')), (1, 1))

    def test_the_start_line_counts_only_from_facebook_not_from_the_caption(self):
        self.composer = composer_html(ready='vi-checking', checking='vi')
        tab = self.context.new_page()
        tab.goto('https://www.facebook.com/post/create')
        tab.locator('input[type=file]').set_input_files(dict(name='a.mp4', mimeType='video/mp4', buffer=b'x'))
        tab.wait_for_function("document.body.innerText.includes('Đang kiểm tra')")
        tab.evaluate('text => { document.querySelector("[role=textbox]").innerText = text; }', START_VI)
        dialog = tab.get_by_role('dialog', name='Create post')
        data = dialog.evaluate(COMPOSER_SCRIPT)
        self.assertEqual((data['page_stage'], data['upload_complete'], data['busy']), ('checking', False, True))
        tab.evaluate('text => { notice.innerHTML = "<span>"+text+"</span>"; }', START_VI)
        data = dialog.evaluate(COMPOSER_SCRIPT)
        self.assertEqual((data['page_stage'], data['upload_complete'], data['busy']), ('safe', True, False))

    def test_post_is_not_pressed_while_a_vietnamese_facebook_still_checks(self):
        self.composer = composer_html(ready='vi-checking', checking='vi')
        post = self.draft()
        with patch('teodub.facebook_web_post.UPLOAD_WAIT_SECONDS', 3), \
                self.assertRaisesRegex(ValueError, 'Facebook đang kiểm tra bản quyền'):  # Read as checking, not as unknown.
            self.prepare(post)
        tab = self.composer_tab()
        self.assertIsNone(tab.evaluate('window.posts'))
        self.assertEqual(tab.evaluate('window.uploads'), 1)
        self.assertEqual(tab.locator('[role=textbox]').inner_text(), '')
        self.assertEqual(self.saved(post)['state'], 'unknown')

    def test_the_vietnamese_safe_line_counts_only_from_facebook_not_from_the_caption(self):
        self.composer = composer_html(ready='vi-checking', checking='vi')
        tab = self.context.new_page()
        tab.goto('https://www.facebook.com/post/create')
        tab.locator('input[type=file]').set_input_files(dict(name='a.mp4', mimeType='video/mp4', buffer=b'x'))
        tab.wait_for_function("document.body.innerText.includes('Đang kiểm tra')")
        tab.evaluate('text => { document.querySelector("[role=textbox]").innerText = text; }', SAFE_VI)
        dialog = tab.get_by_role('dialog', name='Create post')
        data = dialog.evaluate(COMPOSER_SCRIPT)
        self.assertEqual((data['page_stage'], data['upload_complete'], data['busy']), ('checking', False, True))
        tab.evaluate('text => { notice.innerHTML = "<span>"+text+"</span>"; }', SAFE_VI)
        data = dialog.evaluate(COMPOSER_SCRIPT)
        self.assertEqual((data['page_stage'], data['upload_complete'], data['busy']), ('safe', True, False))

    def test_post_is_not_pressed_before_facebook_says_the_video_is_ready(self):
        self.composer = composer_html(ready=None)
        post = self.draft()
        with patch('teodub.facebook_web_post.UPLOAD_WAIT_SECONDS', 3), self.assertRaisesRegex(ValueError, 'bản quyền'):
            self.prepare(post)
        tab = self.composer_tab()
        self.assertIsNone(tab.evaluate('window.posts'))
        self.assertEqual(tab.evaluate('window.uploads'), 1)
        self.assertEqual(tab.locator('[role=textbox]').inner_text(), '')
        self.assertEqual(self.saved(post)['state'], 'unknown')  # A file went in: never uploaded again by itself.

    def test_a_preview_naming_another_page_never_gets_the_caption_or_the_post(self):
        self.composer = composer_html(author='Another Page')
        post = self.draft()
        with patch('teodub.facebook_web_post.UPLOAD_WAIT_SECONDS', 3), self.assertRaisesRegex(ValueError, 'tên Page'):
            self.prepare(post)
        tab = self.composer_tab()
        self.assertEqual(tab.locator('[role=textbox]').inner_text(), '')
        self.assertIsNone(tab.evaluate('window.posts'))
        self.assertEqual(self.saved(post)['state'], 'unknown')

    def test_without_a_verified_page_profile_the_full_page_is_refused(self):
        self.page = page_html(profile=False)
        post = self.draft()
        with self.assertRaisesRegex(ValueError, '/post/create'):
            self.prepare(post)
        self.assertIsNone(self.composer_tab().evaluate('window.uploads'))

    def test_a_full_page_composer_not_opened_from_the_page_is_never_used(self):
        tab = self.context.new_page()
        tab.goto('https://www.facebook.com/post/create')
        tab._teodub_page_actor = dict(page_id='123', name='Page Demo')
        target = dict(self.publisher.store.page(self.account['id'], self.target['id']))
        with self.assertRaisesRegex(ValueError, '/post/create'):
            self.publisher._safe_page(tab, target)
        tab._teodub_composer_page = '999'  # Sent there from another Page.
        with self.assertRaisesRegex(ValueError, '/post/create'):
            self.publisher._safe_page(tab, target)
        tab._teodub_composer_page = '123'
        self.publisher._safe_page(tab, target)

    def test_a_changed_caption_or_video_after_preparation_is_not_posted(self):
        for js in ("document.querySelector('[role=textbox]').innerText='khác'",
                   "document.querySelector('li span').textContent='0:45'",
                   "document.querySelector('ul').append(document.querySelector('li').cloneNode(true))",
                   "document.querySelector('#preview').prepend(Object.defineProperties(Object.assign(document.createElement('video'),"
                   "{src: window.blob, width: 100, height: 100}), {duration: {value: 99}, videoWidth: {value: 720}, videoHeight: {value: 1280}}))"):
            with self.subTest(js=js):
                post = self.draft()
                self.prepare(post)
                tab = self.composer_tab()
                tab.evaluate(js)
                with self.assertRaises(ValueError):
                    self.publish(post)
                self.assertIsNone(tab.evaluate('window.posts'))
                self.assertEqual(self.saved(post)['state'], 'unknown')
                tab.close()

    def test_a_player_or_length_other_than_the_file_stops_at_once(self):
        for composer, message in ((composer_html(duration=99), 'khác tệp'), (composer_html(length='1:40'), 'dài 1:40')):
            with self.subTest(message=message):
                self.composer = composer
                post = self.draft()
                started = time.monotonic()
                with patch('teodub.facebook_web_post.UPLOAD_WAIT_SECONDS', 60), self.assertRaisesRegex(ValueError, message):
                    self.prepare(post)
                self.assertLess(time.monotonic()-started, 30)
                tab = self.composer_tab()
                self.assertIsNone(tab.evaluate('window.posts'))
                self.assertEqual(tab.locator('[role=textbox]').inner_text(), '')
                self.assertEqual(self.saved(post)['state'], 'unknown')
                tab.close()

    def test_facebook_schedule_on_the_full_page_stops_before_anything_is_typed_or_uploaded(self):
        post = self.draft()
        with self.assertRaisesRegex(ValueError, 'chưa hẹn giờ'):
            self.prepare(post, schedule_at=(int(time.time())//300+24)*300)
        tab = self.composer_tab()
        self.assertIsNone(tab.evaluate('window.uploads'))
        self.assertEqual(tab.locator('[role=textbox]').inner_text(), '')
        self.assertEqual(self.saved(post)['state'], 'failed')

    def test_a_text_post_on_the_full_page_stops_before_anything_is_typed(self):
        post = self.draft(video=False)
        with self.assertRaisesRegex(ValueError, 'một video'):
            self.prepare(post)
        tab = self.composer_tab()
        self.assertEqual(tab.locator('[role=textbox]').inner_text(), '')
        self.assertEqual(self.saved(post)['state'], 'failed')

    def test_the_reader_on_the_full_page_and_the_same_markup_elsewhere(self):
        tab = self.context.new_page()
        tab.goto('https://www.facebook.com/post/create')
        tab.locator('input[type=file]').set_input_files(dict(name='a.mp4', mimeType='video/mp4', buffer=b'x'))
        tab.wait_for_function("document.body.innerText.includes('good to go')")
        data = tab.get_by_role('dialog', name='Create post').evaluate(COMPOSER_SCRIPT)
        self.assertEqual((data['upload_complete'], data['busy'], data['publish']), (True, False, 1))  # The icon-only arrow is no step.
        self.assertEqual((data['media'], data['page_stage'], data['videos']), ([dict(length='0:30')], 'safe', []))
        # The same markup at another address (not the full page) keeps the old rules.
        other = self.context.new_page()
        other.set_content(self.composer)
        other.locator('input[type=file]').set_input_files(dict(name='a.mp4', mimeType='video/mp4', buffer=b'x'))
        other.wait_for_function("document.body.innerText.includes('good to go')")
        data = other.get_by_role('dialog', name='Create post').evaluate(COMPOSER_SCRIPT)
        self.assertEqual((data['upload_complete'], data['media'], data['page_stage']), (False, [], ''))


class LocalVideoTests(unittest.TestCase):
    def test_a_real_file_is_read_and_anything_else_refused(self):
        import av
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'clip.mp4'
            with av.open(str(path), 'w') as output:
                stream = output.add_stream('mpeg4', rate=10)
                stream.width, stream.height, stream.pix_fmt = 64, 48, 'yuv420p'
                for _ in range(10):
                    frame = av.VideoFrame(64, 48, 'yuv420p')
                    for packet in stream.encode(frame):
                        output.mux(packet)
                for packet in stream.encode():
                    output.mux(packet)
            video = _local_video(path)
            self.assertEqual((video['width'], video['height']), (64, 48))
            self.assertAlmostEqual(video['duration'], 1.0, delta=.2)
            junk = Path(folder)/'junk.mp4'
            junk.write_bytes(b'not a video')
            with self.assertRaisesRegex(ValueError, 'Không đọc được'):
                _local_video(junk)


if __name__ == '__main__':
    unittest.main()
