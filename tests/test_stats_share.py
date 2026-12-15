"""Web số liệu (owner 14/12/2026): stats_share reads the Page table's numbers and sends them to the owner's web page.
Offline only: temp folders, local HTTP servers on 127.0.0.1, no Facebook, no Chrome."""
import ast
import base64
import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import json
import os
from pathlib import Path
import random
import ssl
import tempfile
import textwrap
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from teodub import stats_share
from teodub.facebook_accounts import FacebookAccounts
from teodub.page_insights import PageInsights, show_metric, span_of

KEY = base64.urlsafe_b64encode(bytes(range(32))).decode('ascii').rstrip('=')
MACHINE = '0123456789abcdef'
INSTALL = 'f'*32
A, B, P1, P2, P3 = 'a'*32, 'b'*32, 'c'*32, 'd'*32, 'e'*32
NOW = datetime.datetime(2026, 12, 14, 10, 30, 5)


def code_for(url='https://so-lieu.example.com', machine=MACHINE, key=KEY, name='Máy phòng 1'):
    """The code exactly as the web page writes it (machines.js connectionCode: JSON, UTF-8, base64url without padding)."""
    payload = json.dumps(dict(u=url, m=machine, k=key, n=name), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return 'TEO1.'+base64.urlsafe_b64encode(payload).decode('ascii').rstrip('=')


def metric(value, change=None):
    return dict(value=value, change=change)


def write_accounts(data):
    path = Path(data)/'page-publishing'/'accounts.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(version=1, selected_account_id=A,
        accounts=[dict(id=A, name='Tài khoản chính', created_at='2026-12-01T00:00:00'),
                  dict(id=B, name='Nick phụ', created_at='2026-12-01T00:00:00')],
        pages=[dict(id=P1, account_id=A, name='Du lịch toàn cầu', url='https://www.facebook.com/dulich', page_id='1000000001'),
               dict(id=P2, account_id=A, name='Thế giới động vật', url='https://www.facebook.com/dongvat', page_id='',
                    facebook_name='Động vật hoang dã'),
               dict(id=P3, account_id=B, name='Mẹ Thiên Nhiên', url='https://www.facebook.com/methiennhien', page_id='1000000003')]),
        ensure_ascii=False), encoding='utf-8')


class CodeTests(unittest.TestCase):
    def test_a_code_from_the_web_page_is_read_back(self):
        self.assertEqual(stats_share.parse_code(code_for()),
                         dict(url='https://so-lieu.example.com', machine=MACHINE, key=KEY, name='Máy phòng 1'))

    def test_spaces_and_line_breaks_of_a_paste_are_ignored(self):
        code = code_for()
        pasted = '  '+code[:20]+'\r\n'+code[20:50]+' \t'+code[50:]+'\n'
        self.assertEqual(stats_share.parse_code(pasted)['key'], KEY)

    def test_addresses_that_could_send_the_key_elsewhere_are_refused(self):
        for url in ('http://so-lieu.example.com', 'https://user@so-lieu.example.com', 'https://a:b@so-lieu.example.com',
                    'https://so-lieu.example.com/khac', 'https://so-lieu.example.com?x=1', 'https://so-lieu.example.com#x',
                    'ftp://so-lieu.example.com', 'javascript:alert(1)', 'https://so lieu.example.com', 'https://',
                    'https://so-lieu.example.com:99999', 'https://so-lieu.example.com:abc', '//so-lieu.example.com',
                    'https://so-lieu.example.com\\@evil.com', 'http://127.0.0.1.evil.com', 'https://xn--so-liu-đ.com', 1, None):
            with self.subTest(url=url), self.assertRaises(ValueError):
                stats_share.parse_code(code_for(url=url))

    def test_plain_http_only_for_this_pc_itself(self):
        for url in ('http://127.0.0.1:8787', 'http://localhost:8787', 'https://so-lieu.example.com:8443', 'https://SO-LIEU.example.com/'):
            with self.subTest(url=url):
                self.assertEqual(stats_share.parse_code(code_for(url=url))['url'], url.lower().rstrip('/'))

    def test_damaged_codes_are_refused_with_a_message(self):
        for code in ('', 'TEO2.'+code_for()[5:], 'TEO1.', 'TEO1.!!!!!!!!!!!!!!!!!!!!!!!!', 'TEO1.'+code_for()[5:-6],
                     'TEO1.'+base64.urlsafe_b64encode(b'[1, 2, 3, 4, 5, 6, 7, 8, 9]').decode(),
                     'TEO1.'+base64.urlsafe_b64encode(b'\xff\xfe'*20).decode(),
                     code_for(machine='0123'), code_for(machine='0123456789ABCDEF'), code_for(key=KEY[:-1]),
                     code_for(key=KEY[:-1]+'+'), code_for(key=None), 'TEO1.'+'A'*2000):
            with self.subTest(code=code[:40]), self.assertRaises(ValueError) as caught:
                stats_share.parse_code(code)
            self.assertTrue(str(caught.exception))

    def test_the_machine_name_is_plain_text(self):
        self.assertEqual(stats_share.parse_code(code_for(name='Máy‮ 1\n2'))['name'], 'Máy  1 2')
        self.assertEqual(stats_share.parse_code(code_for(name=7))['name'], '')


class NumberTests(unittest.TestCase):
    def test_counts_as_facebook_writes_them(self):
        cases = {'9': 9, '999': 999, '12,345': 12345, '1.234': 1234, '1,234,567': 1234567, '99.999': 99999, '0': 0,
                 '--': None, '—': None, '-': None, '': None, None: None, '1.5': None, '12,34': None, 'abc': None,
                 '1,2 N': 1200, '3.4K': 3400, '2 Tr': 2000000, '1,5 tr': 1500000, '7 N': 7000, '2M': 2000000, ' 42\xa0': 42}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(stats_share.parse_count(text), expected)

    def test_watch_time_in_seconds(self):
        cases = {'474d 14h': 474*86400+14*3600, '9m 59s': 599, '59s': 59, '9h 5m': 9*3600+300, '3d': 3*86400, '12h': 43200,
                 '9 giờ 9 phút': 9*3600+540, '59 giây': 59, '9 phút 59 giây': 599, '9 ngày 9 giờ': 9*86400+9*3600, '5 phút': 300,
                 '--': None, '': None, '5 xyz': None, '5': None, 'm 5': None, None: None, '1,5h': 5400}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(stats_share.parse_duration(text), expected)

    def test_every_number_shape_saved_on_this_pc_is_understood(self):
        # Shapes seen in page-insights.json on 14/12/2026 (digits -> 9), see work/20261212-page-stats-all-machines.
        for shape in ('9', '999', '99', '99,999', '9,999', '9.999', '99.999', '999,999', '9,999,999'):
            self.assertIsNotNone(stats_share.parse_count(shape), shape)
        for shape in ('9s', '99m 99s', '9m 99s', '9d 99h', '9h 99m', '9 giây', '99s', '9 phút 99 giây', '99 giờ 99 phút', '9d 9h',
                      '9 giờ 99 phút', '99 phút 99 giây', '99d 99h', '9 ngày 9 giờ', '99 giây', '99 ngày 99 giờ', '99h 99m',
                      '99d 9h', '9h 9m', '999d 99h', '9 giờ 9 phút', '9999d 99h', '999d 9h', '9d', '99m 9s', '9 phút', '9m 9s',
                      '99h 9m', '99h', '9 phút 9 giây', '99 ngày 9 giờ', '9 ngày 99 giờ'):
            self.assertIsNotNone(stats_share.parse_duration(shape), shape)

    def test_posts_today_counts_are_read_back(self):
        for text, counts in {'—': [0, 0, 0], '✔ 2': [2, 0, 0], '✔ 2 · ✘ 1 · ⏳ 13': [2, 1, 13], '✘ 4': [0, 4, 0], '': [0, 0, 0]}.items():
            self.assertEqual(stats_share.counts_of(text), counts)


def _body(function):
    node = ast.parse(textwrap.dedent(inspect.getsource(function))).body[0]
    statements = node.body[1:] if isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) else node.body
    return ast.dump(node.args), [ast.dump(statement) for statement in statements]


class SameAsPageTableTests(unittest.TestCase):
    """The web page must show what the Page table shows: the counting is the table's own, word for word."""

    def test_posts_today_counting_is_the_page_tables_word_for_word(self):
        from teodub import facebook_ui
        self.assertEqual(_body(stats_share.posts_today_text), _body(facebook_ui.posts_today_text))
        self.assertEqual((stats_share.POSTED_STATES, stats_share.FAILED_STATES, stats_share.WAITING_STATES),
                         (facebook_ui.POSTED_STATES, facebook_ui.FAILED_STATES, facebook_ui.WAITING_STATES))

    def test_posts_today_text_gives_the_same_answer_for_any_rows(self):
        from teodub import facebook_ui, page_post_look, page_schedule_facebook, page_schedule_recovery
        labels = [None, page_schedule_recovery.STOPPED_BEFORE_PUBLISH, page_schedule_recovery.UNVERIFIED, page_post_look.SEEN_LABEL,
                  page_post_look.ABSENT_LABEL, page_post_look.UNREAD_LABEL, page_schedule_facebook.POSTED_LABEL,
                  page_schedule_facebook.PASSED_LABEL, page_schedule_facebook.MISSING_LABEL+' (hẹn 10:00 14/12)',
                  page_schedule_facebook.WAITING_LABEL+' — đăng lúc 10:00 14/12', 'khác']
        states = ['armed', 'preparing', 'submitting', 'submitted', 'published', 'verifying', 'needs_attention', 'paused', 'removed', 'saved']
        start = datetime.datetime(2026, 12, 14).timestamp()
        generator = random.Random(1412)
        for _ in range(300):
            rows = [dict(id=str(n), state=generator.choice(states), due_at=start+generator.uniform(-20000, 110000))
                    for n in range(generator.randint(0, 12))]
            chosen = {row['id']: generator.choice(labels) for row in rows}
            label_of = (lambda row: chosen[row['id']]) if generator.random() < .8 else None
            self.assertEqual(stats_share.posts_today_text(rows, start, start+86400, label_of),
                             facebook_ui.posts_today_text(rows, start, start+86400, label_of))

    def test_posts_today_groups_and_labels_like_the_page_table(self):
        from teodub.facebook_ui import FacebookTab
        from teodub.page_schedule_facebook import POSTED_LABEL
        from teodub.page_schedule_recovery import STOPPED_BEFORE_PUBLISH
        today = datetime.date.today()
        midnight = datetime.datetime.combine(today, datetime.time.min).timestamp()
        rows = [dict(id='1', account_id=A, page_key=P1, state='submitted', due_at=midnight+3600),
                dict(id='2', account_id=A, page_key=P1, state='paused', due_at=midnight+7200),
                dict(id='3', account_id=A, page_key=P1, state='armed', due_at=midnight+80000),
                dict(id='4', account_id=A, page_key=P2, state='needs_attention', due_at=midnight+100),
                dict(id='5', account_id=A, page_key=P2, state='armed', due_at=midnight+90000),
                dict(id='6', account_id=B, page_key=P3, state='published', due_at=midnight-10)]
        look = {'1': None}
        facebook = {'1': POSTED_LABEL}
        attempt = {'2': STOPPED_BEFORE_PUBLISH}
        with tempfile.TemporaryDirectory() as data, \
                patch('teodub.page_schedule.PageScheduleStore.list', return_value=rows), \
                patch('teodub.page_post_look.label', side_effect=lambda store, row: look.get(row['id'])), \
                patch('teodub.page_schedule_facebook.label', side_effect=lambda store, row: facebook.get(row['id'])), \
                patch('teodub.page_schedule_recovery.attempt_label', side_effect=lambda store, row: attempt.get(row['id'])):
            ours = stats_share.posts_today(data)
            table = FacebookTab.posts_today(SimpleNamespace(studio=SimpleNamespace(data_dir=Path(data))))
        self.assertEqual(ours, table)
        self.assertEqual(ours, {(A, P1): '✔ 1 · ✘ 1 · ⏳ 1', (A, P2): '✘ 1', (B, P3): '—'})

    def test_a_broken_schedule_store_gives_dashes_like_the_page_table(self):
        with tempfile.TemporaryDirectory() as data, patch('teodub.page_schedule.PageScheduleStore.list', side_effect=ValueError('khóa')):
            self.assertEqual(stats_share.posts_today(data), {})


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        write_accounts(self.data)
        insights = PageInsights(self.data)
        insights.save_followers(A, P1, '3,545', at='2026-12-14T09:00:00')
        insights.save(A, P1, 'custom:2026-12-14:2026-12-14', 'Custom: Dec 14 - Dec 14',
                      dict(views=metric('1,234', 12.5), v3=metric('987', -3), v60=metric('12', 0), watch=metric('9m 59s')),
                      at='2026-12-14T09:00:00')
        insights.save(A, P1, 'custom:2026-12-13:2026-12-13', 'Custom: Dec 13 - Dec 13',
                      dict(views=metric('5'), v3=metric('4'), v60=metric('1'), watch=metric('9s')), at='2026-12-13T22:00:00')
        insights.save(A, P1, '28d', '28 ngày qua: 16 Tháng 11 - 13 Tháng 12',
                      dict(views=metric('1.234.567', 4), v3=metric('99.999', None), v60=metric('--'), watch=metric('474d 14h', -1.5)),
                      at='2026-12-14T09:01:00')
        insights.save(A, P1, 'this_month', 'Tùy chỉnh: 1 Tháng 12 – 13 Tháng 12',
                      dict(views=metric('77'), v3=metric('7'), v60=metric('0'), watch=metric('5 phút')), at='2026-12-14T09:02:00')
        insights.save(A, P2, 'custom:2026-12-13:2026-12-13', 'Tùy chỉnh: 13 Tháng 12 – 13 Tháng 12',
                      dict(views=metric('2'), v3=metric('1'), v60=metric('0'), watch=metric('--')), at='2026-12-14T08:00:00')

    def snapshot(self, now=NOW):
        return stats_share.build_snapshot(self.data, now=now, version='1.0.22', computer='MAY-PHONG-1')

    def test_every_saved_page_with_what_the_page_table_shows(self):
        snapshot = self.snapshot()
        self.assertEqual({key: snapshot[key] for key in ('v', 'teo', 'may', 'ngay', 'luc')},
                         dict(v=1, teo='1.0.22', may='MAY-PHONG-1', ngay='2026-12-14', luc='2026-12-14T10:30:05'))
        first, second, third = snapshot['trang']
        none = dict(s='—', n=[0, 0, 0], ngay='2026-12-14')
        self.assertEqual({key: first[key] for key in ('tk', 'ten', 'pid', 'url', 'td', 'dh')},
                         dict(tk='Tài khoản chính', ten='Du lịch toàn cầu', pid='1000000001', url='https://www.facebook.com/dulich',
                              td=dict(s='3,545', n=3545, luc='2026-12-14T09:00:00'), dh=none))
        self.assertNotIn('ten_fb', first)
        self.assertEqual(sorted(first['k']), ['28d', 'this_month', 'today'])  # Yesterday read before it ended: left out.
        self.assertEqual(first['k']['today'], dict(key='custom:2026-12-14:2026-12-14', luc='2026-12-14T09:00:00', nhan='Dec 14 - Dec 14',
            xem=dict(s='1,234 ▲12.5%', n=1234, d=12.5), x3=dict(s='987 ▼3%', n=987, d=-3), x60=dict(s='12 ▬0%', n=12, d=0),
            tg=dict(s='9m 59s', n=599, d=None)))
        self.assertEqual(first['k']['28d']['xem'], dict(s='1.234.567 ▲4%', n=1234567, d=4))
        self.assertEqual(first['k']['28d']['x60'], dict(s='—', n=None, d=None))
        self.assertEqual(first['k']['28d']['tg'], dict(s='474d 14h ▼1.5%', n=474*86400+14*3600, d=-1.5))
        self.assertEqual(first['k']['28d']['nhan'], '16 Tháng 11 - 13 Tháng 12')
        self.assertEqual((second['ten'], second['ten_fb'], second['pid'], sorted(second['k'])),
                         ('Thế giới động vật', 'Động vật hoang dã', '', ['yesterday']))
        self.assertEqual(second['k']['yesterday']['tg'], dict(s='—', n=None, d=None))
        self.assertNotIn('td', second)
        self.assertEqual((third['tk'], third['ten'], third['k'], third['dh']), ('Nick phụ', 'Mẹ Thiên Nhiên', {}, none))

    def test_shown_texts_are_the_page_tables_own(self):
        items = PageInsights(self.data).load()
        for page in self.snapshot()['trang']:
            row = next(item for item in FacebookAccounts(self.data).load()['pages'] if item['name'] == page['ten'])
            for choice, entry in page['k'].items():
                saved = PageInsights(self.data).get(row['account_id'], row['id'], entry['key'], items)
                self.assertEqual([entry[ours]['s'] for ours, _ in stats_share.METRICS],
                                 [show_metric(saved['metrics'].get(theirs)) for _, theirs in stats_share.METRICS])
                self.assertEqual(entry['nhan'], span_of(saved['label']))

    def test_reading_changes_nothing_in_teos_data(self):
        def files():
            return {str(path.relative_to(self.data)): (path.stat().st_size, path.stat().st_mtime_ns, path.read_bytes())
                    for path in self.data.rglob('*') if path.is_file()}
        before = files()
        for _ in range(3):
            self.snapshot()
        self.assertEqual(files(), before)
        self.assertFalse((self.data/'page-publishing'/'schedules.sqlite3').exists())
        self.assertFalse((self.data/stats_share.FOLDER).exists())

    def test_first_day_of_the_month_has_no_this_month(self):
        snapshot = self.snapshot(datetime.datetime(2026, 12, 1, 8, 0))
        self.assertFalse(any('this_month' in page['k'] for page in snapshot['trang']))
        self.assertEqual(snapshot['ngay'], '2026-12-01')

    def test_tomorrow_today_becomes_yesterday_with_the_same_rule(self):
        snapshot = self.snapshot(datetime.datetime(2026, 12, 15, 7, 0))
        first = snapshot['trang'][0]
        self.assertNotIn('today', first['k'])
        self.assertNotIn('yesterday', first['k'])  # The 14/12 numbers were read on 14/12: not the whole day.

    def test_a_damaged_account_list_is_an_error_not_an_empty_send(self):
        (self.data/'page-publishing'/'accounts.json').write_text('{"version": 1, "accounts": [', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.snapshot()

    def test_no_account_list_yet_sends_no_pages(self):
        (self.data/'page-publishing'/'accounts.json').unlink()
        self.assertEqual(self.snapshot()['trang'], [])

    def test_the_build_time_does_not_count_as_a_change(self):
        first = self.snapshot()
        second = self.snapshot(NOW+datetime.timedelta(seconds=50))
        self.assertNotEqual(first['luc'], second['luc'])
        self.assertEqual(stats_share.digest_of(first), stats_share.digest_of(second))
        PageInsights(self.data).save_followers(A, P1, '3,546', at='2026-12-14T10:31:00')
        self.assertNotEqual(stats_share.digest_of(first), stats_share.digest_of(self.snapshot()))

    def test_version_and_computer_name_default_to_this_pc(self):
        from teodub.version import current
        snapshot = stats_share.build_snapshot(self.data, now=NOW)
        self.assertEqual(snapshot['teo'], current()['version'])
        self.assertTrue(snapshot['may'])


class _Recorder(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        self.server.seen.append(dict(method=self.command, path=self.path, headers={k.lower(): v for k, v in self.headers.items()}, body=body))
        status, headers, payload, delay = self.server.reply(self)
        if delay:
            time.sleep(delay)
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else b''
        try:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass

    do_GET = do_POST

    def log_message(self, *_):
        pass


def serve(test, reply):
    server = ThreadingHTTPServer(('127.0.0.1', 0), _Recorder)
    server.seen, server.reply = [], reply
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return server, f'http://127.0.0.1:{server.server_address[1]}'


def settings_for(url):
    return dict(url=url, machine=MACHINE, install=INSTALL, enabled=True, name='')


SNAPSHOT = dict(v=1, teo='1.0.22', may='MAY', ngay='2026-12-14', luc='2026-12-14T10:30:05',
                trang=[dict(tk='Tài khoản', ten='Trang “thử”', pid='1', url='https://www.facebook.com/x', dh=dict(s='—', n=[0, 0, 0], ngay='2026-12-14'), k={})])


class SendTests(unittest.TestCase):
    def test_the_snapshot_goes_as_json_with_the_machine_headers(self):
        server, url = serve(self, lambda _: (200, {}, dict(ok=True, ten='Máy 1', doi_it_nhat=900, nhip=3600), 0))
        answer = stats_share.send(settings_for(url), KEY, SNAPSHOT)
        self.assertEqual((answer['status'], answer['data']['ten'], answer['retry_after']), (200, 'Máy 1', None))
        [seen] = server.seen
        self.assertEqual((seen['method'], seen['path']), ('POST', '/api/may-gui'))
        self.assertEqual(seen['headers']['authorization'], 'Bearer '+KEY)
        self.assertEqual((seen['headers']['x-teo-may'], seen['headers']['x-teo-cai-dat']), (MACHINE, INSTALL))
        self.assertEqual(seen['headers']['content-type'], 'application/json')
        self.assertEqual(json.loads(seen['body'].decode('utf-8')), SNAPSHOT)
        self.assertNotIn('cookie', seen['headers'])

    def test_a_redirect_is_never_followed_so_the_key_goes_nowhere_else(self):
        other, elsewhere = serve(self, lambda _: (200, {}, dict(ok=True), 0))
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                server, url = serve(self, lambda _, code=code: (code, {'Location': elsewhere+'/api/may-gui'}, None, 0))
                answer = stats_share.send(settings_for(url), KEY, SNAPSHOT)
                self.assertEqual(answer['status'], code)
                self.assertIn('chuyển hướng', answer['message'])
                self.assertEqual(len(server.seen), 1)
        self.assertEqual(other.seen, [])

    def test_the_pages_refusal_and_wait_are_read(self):
        replies = iter([(429, {'Retry-After': '42'}, dict(loi='Máy vừa gửi xong; đợi một phút rồi gửi lại.'), 0),
                        (503, {'Retry-After': '999999'}, dict(loi='Kho số liệu miễn phí đã dùng hết lượt hôm nay.'), 0),
                        (401, {}, dict(loi='Mã kết nối không đúng.\nDòng 2'), 0), (500, {'Retry-After': 'soon'}, 'không phải object', 0),
                        (409, {}, None, 0)])
        server, url = serve(self, lambda _: next(replies))
        answers = [stats_share.send(settings_for(url), KEY, SNAPSHOT) for _ in range(5)]
        self.assertEqual([(a['status'], a['retry_after']) for a in answers], [(429, 42), (503, 86400), (401, None), (500, None), (409, None)])
        self.assertEqual(answers[0]['message'], 'Máy vừa gửi xong; đợi một phút rồi gửi lại.')
        self.assertEqual(answers[2]['message'], 'Mã kết nối không đúng. Dòng 2')
        self.assertEqual((answers[3]['message'], answers[4]['message']), ('Trang trả lỗi 500.', 'Trang trả lỗi 409.'))

    def test_a_slow_page_is_given_up_after_the_timeout(self):
        server, url = serve(self, lambda _: (200, {}, dict(ok=True), 3))
        started = time.monotonic()
        answer = stats_share.send(settings_for(url), KEY, SNAPSHOT, timeout=.5)
        self.assertLess(time.monotonic()-started, 2.5)
        self.assertEqual(answer['status'], 0)
        self.assertIn('Chưa kết nối được', answer['message'])

    def test_no_page_at_the_address_is_a_message_not_an_error(self):
        server, url = serve(self, lambda _: (200, {}, None, 0))
        server.shutdown()
        server.server_close()
        answer = stats_share.send(settings_for(url), KEY, SNAPSHOT, timeout=2)
        self.assertEqual(answer['status'], 0)
        self.assertTrue(answer['message'].startswith('Chưa kết nối được tới trang'))

    def test_too_much_is_not_sent_at_all(self):
        server, url = serve(self, lambda _: (200, {}, dict(ok=True), 0))
        with patch.object(stats_share, 'MAX_BODY', 100):
            answer = stats_share.send(settings_for(url), KEY, SNAPSHOT)
        self.assertEqual(answer['status'], 413)
        self.assertEqual(server.seen, [])

    def test_a_proxy_set_in_windows_settings_is_not_used(self):
        server, url = serve(self, lambda _: (200, {}, dict(ok=True), 0))
        with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:9', 'HTTPS_PROXY': 'http://127.0.0.1:9', 'NO_PROXY': ''}):
            answer = stats_share.send(settings_for(url), KEY, SNAPSHOT, timeout=3)
        self.assertEqual(answer['status'], 200)
        self.assertEqual(len(server.seen), 1)

    def test_https_checks_the_certificate_and_the_name(self):
        opener = stats_share.make_opener()
        handler = next(h for h in opener.handlers if isinstance(h, stats_share.urllib.request.HTTPSHandler))
        context = handler._context
        self.assertEqual((context.verify_mode, context.check_hostname), (ssl.CERT_REQUIRED, True))
        self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertTrue(any(isinstance(h, stats_share._NoRedirect) for h in opener.handlers))


class FakeClock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class SenderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.clock = FakeClock()
        self.numbers = dict(SNAPSHOT)
        self.build = Mock(side_effect=lambda _: dict(self.numbers))
        self.answers = []
        self.send = self.enterContext(patch('teodub.stats_share.send', side_effect=lambda *a, **k: self.answers.pop(0)))
        self.sender = stats_share.StatsShare(self.data, clock=self.clock, unseal=lambda data, machine: KEY, build=self.build)

    def connect(self, enabled=True):
        stats_share.save_settings(self.data, dict(enabled=enabled, url='https://so-lieu.example.com', machine=MACHINE, install=INSTALL))

    def ok(self, **more):
        self.answers.append(dict(status=200, data=dict(ok=True, ten='Máy 1', **more), message='', retry_after=None))

    def fail(self, status=0, retry_after=None, message=''):
        self.answers.append(dict(status=status, data={}, message=message, retry_after=retry_after))

    def status(self):
        return stats_share.load_status(self.data)

    def test_without_a_code_nothing_is_read_or_sent(self):
        self.assertEqual(self.sender.tick(), 'no-code')
        self.build.assert_not_called()
        self.send.assert_not_called()
        self.assertFalse((self.data/stats_share.FOLDER).exists())

    def test_turned_off_nothing_is_read_or_sent(self):
        self.connect(enabled=False)
        self.assertEqual(self.sender.tick(), 'off')
        self.build.assert_not_called()
        self.send.assert_not_called()

    def test_changed_numbers_at_most_every_15_minutes_and_a_beat_every_hour(self):
        self.connect()
        self.ok()
        self.assertEqual(self.sender.tick(), 'sent')
        start = self.clock.now
        self.assertEqual((self.status()['result'], self.status()['last_ok'], self.status()['pages']), ('ok', start, 1))
        self.clock.now = start+60
        self.assertEqual(self.sender.tick(), 'not-due')  # Nothing changed.
        self.numbers['ngay'] = '2026-12-15'
        self.clock.now = start+899
        self.assertEqual(self.sender.tick(), 'not-due')  # Changed, but only 15 minutes later.
        self.ok()
        self.clock.now = start+900
        self.assertEqual(self.sender.tick(), 'sent')
        self.clock.now = start+900+3599
        self.assertEqual(self.sender.tick(), 'not-due')
        self.ok()
        self.clock.now = start+900+3600
        self.assertEqual(self.sender.tick(), 'sent')  # Unchanged: still once an hour, so the page knows the PC is on.
        self.assertEqual(self.send.call_count, 3)
        settings, key, snapshot = self.send.call_args.args
        self.assertEqual((settings['machine'], settings['install'], key), (MACHINE, INSTALL, KEY))

    def test_the_page_may_slow_machines_down_but_never_speed_them_up(self):
        self.connect()
        self.ok(doi_it_nhat=2700, nhip=7200)
        self.sender.tick()
        self.assertEqual(self.status()['intervals'], dict(doi_it_nhat=2700, nhip=7200))
        start = self.clock.now
        self.numbers['ngay'] = 'khác'
        self.clock.now = start+2699
        self.assertEqual(self.sender.tick(), 'not-due')
        self.ok(doi_it_nhat=10, nhip=True)
        self.clock.now = start+2700
        self.assertEqual(self.sender.tick(), 'sent')
        self.assertEqual(self.status()['intervals'], dict(doi_it_nhat=2700, nhip=7200))
        self.ok(doi_it_nhat=999999, nhip=1800)
        self.clock.now = start+2700+7200
        self.sender.tick()
        self.assertEqual(self.status()['intervals'], dict(doi_it_nhat=2700, nhip=1800))

    def test_failures_wait_longer_and_longer_without_knocking(self):
        self.connect()
        waits = []
        for _ in range(6):
            self.fail()
            self.assertEqual(self.sender.tick(), 'failed')
            status = self.status()
            waits.append(status['wait_until']-self.clock.now)
            self.clock.now += 30
            self.assertEqual(self.sender.tick(), 'waiting')
            self.clock.now = status['wait_until']
        self.assertEqual(waits, [60, 120, 300, 600, 1800, 1800])
        self.assertEqual(self.send.call_count, 6)
        self.assertEqual(self.status()['failures'], 6)
        self.ok()
        self.assertEqual(self.sender.tick(), 'sent')
        self.assertEqual((self.status()['failures'], self.status()['wait_until'], self.status()['message']), (0, 0, ''))

    def test_refusals_wait_as_the_page_says_or_long(self):
        self.connect()
        for answer, wait in (((401, None), 6*3600), ((409, None), 1800), ((429, 42), 42), ((503, 7200), 7200), ((400, None), 3600),
                             ((413, None), 3600), ((500, 300), 300)):
            with self.subTest(answer=answer):
                self.fail(*answer, message='Lý do')
                self.sender.send_now()
                self.assertEqual(self.sender.tick(), 'failed')
                status = self.status()
                self.assertEqual((status['code'], status['wait_until']-self.clock.now, status['message']), (answer[0], wait, 'Lý do'))

    def test_send_now_skips_the_off_switch_and_the_waits(self):
        self.connect(enabled=False)
        self.ok()
        self.sender.send_now()
        self.assertEqual(self.sender.tick(), 'sent')
        self.assertEqual(self.sender.tick(), 'off')  # Only once.
        self.connect()
        self.fail(401)
        self.sender.send_now()
        self.sender.tick()
        self.assertEqual(self.sender.tick(), 'waiting')
        self.ok()
        self.sender.send_now()
        self.assertEqual(self.sender.tick(), 'sent')

    def test_a_damaged_status_file_does_not_stop_sending(self):
        self.connect()
        folder = self.data/stats_share.FOLDER
        for damaged in ('{', '[1, 2]', json.dumps(dict(wait_until='abc', last_ok='x', failures='y', intervals=[1], digest=5)),
                        json.dumps(dict(wait_until=float('inf'), last_ok=None, intervals=dict(doi_it_nhat='900')))):
            with self.subTest(damaged=damaged[:30]):
                (folder/'status.json').write_text(damaged.replace('Infinity', '1e999'), encoding='utf-8')
                self.ok()
                self.assertEqual(self.sender.tick(), 'sent')

    def test_a_clock_put_back_does_not_freeze_sending(self):
        self.connect()
        stats_share.write_status(self.data, dict(last_ok=self.clock.now+10*86400, wait_until=self.clock.now+10*86400, digest='x'))
        self.ok()
        self.assertEqual(self.sender.tick(), 'sent')

    def test_an_unreadable_key_waits_and_says_why(self):
        self.connect()
        self.sender.unseal = Mock(side_effect=ValueError('Không mở được mã đã lưu trên máy/tài khoản Windows này.'))
        self.assertEqual(self.sender.tick(), 'failed')
        status = self.status()
        self.assertEqual((status['message'], status['wait_until']-self.clock.now), ('Không mở được mã đã lưu trên máy/tài khoản Windows này.', 6*3600))
        self.send.assert_not_called()

    def test_the_thread_survives_errors_says_so_once_and_stops(self):
        self.connect()
        writes = []
        real = stats_share.write_status
        sender = stats_share.StatsShare(self.data, clock=self.clock, unseal=lambda data, machine: KEY,
                                        build=Mock(side_effect=ValueError('Chưa đọc được danh sách Facebook')), first_delay=0)
        with patch.object(stats_share, 'TICK_SECONDS', .02), \
                patch('teodub.stats_share.write_status', side_effect=lambda *a: (writes.append(a), real(*a))):
            sender.start()
            deadline = time.monotonic()+5
            while len(sender.build.call_args_list) < 5 and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(sender.thread.is_alive())
            sender.stop()
            sender.thread.join(2)
        self.assertFalse(sender.thread.is_alive())
        self.assertGreaterEqual(sender.build.call_count, 5)
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.status()['message'], 'Chưa đọc được số liệu để gửi: Chưa đọc được danh sách Facebook')

    def test_the_first_look_waits_for_teo_to_open_unless_asked(self):
        sender = stats_share.StatsShare(self.data, clock=self.clock, build=self.build, first_delay=30)
        looked = threading.Event()
        sender.tick = Mock(side_effect=lambda: looked.set())
        sender.start()
        self.addCleanup(sender.stop)
        self.assertFalse(looked.wait(.3))
        sender.send_now()
        self.assertTrue(looked.wait(2))

    def test_one_sender_per_data_folder_and_never_an_error(self):
        with patch.object(stats_share.StatsShare, 'start', lambda self: self):
            first = stats_share.start_in_background(self.data)
            self.addCleanup(stats_share._SENDERS.pop, str(self.data.resolve()), None)
            self.assertIs(stats_share.start_in_background(self.data), first)
        with patch.object(stats_share, 'StatsShare', side_effect=RuntimeError('x')):
            self.assertIsNone(stats_share.start_in_background(self.data/'khác'))


@unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
class KeyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)

    def all_text(self):
        return b''.join(path.read_bytes() for path in (self.data/stats_share.FOLDER).rglob('*') if path.is_file())

    def test_the_key_is_sealed_for_this_windows_user_and_never_written_as_text(self):
        stats_share.seal_key(self.data, MACHINE, KEY)
        self.assertNotIn(KEY.encode('ascii'), self.all_text())
        self.assertEqual(stats_share.unseal_key(self.data, MACHINE), KEY)
        with self.assertRaises(ValueError):
            stats_share.unseal_key(self.data, 'fedcba9876543210')  # Another machine's entropy.

    def test_a_missing_or_damaged_key_is_a_message(self):
        with self.assertRaises(ValueError):
            stats_share.unseal_key(self.data, MACHINE)
        (self.data/stats_share.FOLDER).mkdir()
        (self.data/stats_share.FOLDER/'key.bin').write_bytes(b'not sealed')
        with self.assertRaises(ValueError):
            stats_share.unseal_key(self.data, MACHINE)

    def test_save_turn_off_forget_and_save_again_keeps_one_install(self):
        settings = stats_share.save_code(self.data, code_for(), enabled=True)
        self.assertEqual({k: settings[k] for k in ('enabled', 'url', 'machine', 'name')},
                         dict(enabled=True, url='https://so-lieu.example.com', machine=MACHINE, name='Máy phòng 1'))
        install = settings['install']
        self.assertRegex(install, r'^[0-9a-f]{32}$')
        self.assertNotIn(KEY.encode('ascii'), self.all_text())
        self.assertEqual(stats_share.unseal_key(self.data, MACHINE), KEY)
        self.assertFalse(stats_share.set_enabled(self.data, False)['enabled'])
        self.assertTrue(stats_share.set_enabled(self.data, True)['enabled'])
        stats_share.forget_code(self.data)
        self.assertFalse((self.data/stats_share.FOLDER/'key.bin').exists())
        self.assertEqual(stats_share.load_settings(self.data), dict(enabled=False, url='', machine='', name='', install=install))
        with self.assertRaises(ValueError):
            stats_share.set_enabled(self.data, True)
        self.assertEqual(stats_share.save_code(self.data, code_for(), enabled=False)['install'], install)

    def test_a_new_code_clears_the_old_refusal(self):
        stats_share.write_status(self.data, dict(result='error', code=401, wait_until=time.time()+6*3600, failures=3))
        stats_share.save_code(self.data, code_for(), enabled=True)
        self.assertEqual(stats_share.load_status(self.data), dict(version=1))

    def test_a_bad_code_changes_nothing(self):
        with self.assertRaises(ValueError):
            stats_share.save_code(self.data, 'TEO1.sai', enabled=True)
        self.assertFalse((self.data/stats_share.FOLDER).exists())

    def test_damaged_settings_read_as_off(self):
        (self.data/stats_share.FOLDER).mkdir()
        for text in ('{', '[]', json.dumps(dict(enabled=True, url='http://evil.example', machine=MACHINE)),
                     json.dumps(dict(enabled='yes', url='https://so-lieu.example.com', machine='x'))):
            (self.data/stats_share.FOLDER/'settings.json').write_text(text, encoding='utf-8')
            self.assertEqual(stats_share.load_settings(self.data)['enabled'], False)
            self.assertEqual(stats_share.load_settings(self.data)['machine'], '')


class DescribeTests(unittest.TestCase):
    def test_the_status_line_says_what_happened(self):
        empty = dict(enabled=False, url='', machine='', name='', install='')
        self.assertIn('Chưa có mã kết nối', stats_share.describe(empty, {}))
        settings = dict(enabled=True, url='https://so-lieu.example.com', machine=MACHINE, name='Máy 1', install=INSTALL)
        self.assertEqual(stats_share.describe(settings, {}), 'Máy “Máy 1” → https://so-lieu.example.com. Đang bật gửi. Chưa gửi lần nào.')
        at = datetime.datetime(2026, 12, 14, 9, 5).timestamp()
        line = stats_share.describe(settings, dict(result='ok', last_ok=at, pages=12), now=at+60)
        self.assertIn('Gửi được lần cuối lúc 09:05 14/12 (12 Page).', line)
        line = stats_share.describe(dict(settings, enabled=False), dict(result='error', last_ok=at, pages=12, last_try=at+600,
                                    message='Trang trả lỗi 500.', wait_until=at+900), now=at+700)
        self.assertIn('Chưa bật gửi', line)
        self.assertIn('Lần thử lúc 09:15 14/12 chưa được: Trang trả lỗi 500. Tự thử lại lúc 09:20 14/12.', line)


class AppHookTests(unittest.TestCase):
    """app.main starts the sender once; Tèo opens even when it cannot."""

    def run_main(self, start):
        import tkinter as tk
        from tkinter import ttk
        from teodub import app
        seen = {}
        with tempfile.TemporaryDirectory() as data_dir:
            root = tk.Tk()
            root.withdraw()
            try:
                def inspect():
                    notebook = next(widget for widget in root.winfo_children() if isinstance(widget, ttk.Notebook))
                    facebook = root.nametowidget(notebook.tabs()[3])
                    seen['stats_share'] = facebook.studio.stats_share
                    seen['button'] = facebook.stats_web_button.cget('text')
                with patch('teodub.app.tk.Tk', return_value=root), patch.object(root, 'mainloop', side_effect=inspect), \
                        patch('teodub.stats_share.start_in_background', start), \
                        patch('teodub.campaign_batch_controller.subprocess.Popen') as worker, \
                        patch('teodub.channel_discovery.scan_channel'), patch('teodub.facebook_browser.open_facebook_browser'):
                    self.assertEqual(app.main(['--data-dir', data_dir, '--web-data-dir', str(Path(data_dir)/'web')]), 0)
                    worker.assert_not_called()
                seen['data_dir'] = data_dir
            finally:
                for widget in root.winfo_children():
                    if isinstance(widget, ttk.Notebook):
                        for tab in widget.tabs():
                            frame = root.nametowidget(tab)
                            if hasattr(frame, 'scan_cancel'):
                                frame.after_cancel(frame.timer)
                                if frame.auto_timer is not None:
                                    frame.after_cancel(frame.auto_timer)
                            elif hasattr(frame, 'batch_controller'):
                                root.after_cancel(frame.studio.timer)
                root.destroy()
        return seen

    def test_main_starts_the_sender_for_teos_data_folder(self):
        sender = object()
        start = Mock(return_value=sender)
        seen = self.run_main(start)
        start.assert_called_once()
        self.assertEqual(Path(start.call_args.args[0]).resolve(), Path(seen['data_dir']).resolve())
        self.assertIs(seen['stats_share'], sender)
        self.assertEqual(seen['button'], 'Web số liệu…')

    def test_teo_still_opens_when_the_sender_cannot_start(self):
        seen = self.run_main(Mock(side_effect=RuntimeError('hỏng')))
        self.assertIsNone(seen['stats_share'])


if __name__ == '__main__':
    unittest.main()
