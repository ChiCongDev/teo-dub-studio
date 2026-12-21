"""Web số liệu (owner 12–14/12/2026): send this PC's "Quản lý Page" numbers to the owner's own web page, where the
numbers of every PC running Tèo are shown together (Cloudflare Worker + D1 on the free plan, web/ in the change folder).

Off until the owner turns it on in "Web số liệu…". Read only towards Tèo: it reads page-insights.json, accounts.json and
the schedule store with the same functions as the Page table, and writes only its own files in stats-share/ (settings,
the DPAPI-sealed key, status). It never opens Chrome or Facebook, never makes Tèo read numbers more often, and the web
page cannot send it anything but an answer. One daemon thread looks every minute; a send waits at most 15 seconds per
network step; redirects are refused (the key is never handed to another address); errors only change the status line.

Snapshot contract v1, rebuilt field by field by the Worker (web/src/snapshot.js):
  {v: 1, teo, may (Windows name), ngay, luc, trang: [{tk, ten, ten_fb?, pid, url, td?: {s, n, luc}, dh: {s, n: [✔, ✘, ⏳], ngay},
   k: {<range choice>: {key, luc, nhan, xem|x3|x60|tg: {s, n, d}}}}]}
"""
import base64
import binascii
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from teodub.common import atomic_json

FOLDER = 'stats-share'
CODE_PREFIX = 'TEO1.'
SEND_PATH = '/api/may-gui'
TICK_SECONDS = 60
FIRST_LOOK_SECONDS = 30  # Tèo opens first; the first look waits this long (or until "Gửi thử ngay").
TIMEOUT_SECONDS = 15
MAX_BODY = 900_000  # The web page takes at most 1 MB; about 350 Pages with every range read.
DEFAULT_INTERVALS = {'doi_it_nhat': 900, 'nhip': 3600}  # Changed numbers: at most every 15 min; unchanged: once an hour.
FLOORS = {'doi_it_nhat': 300, 'nhip': 1800}  # The web page may slow machines down, never make them send faster than this.
BACKOFF_SECONDS = (60, 120, 300, 600, 1800)
REFUSED_SECONDS = {400: 3600, 401: 6*3600, 403: 6*3600, 404: 3600, 409: 1800, 413: 3600, 415: 3600}
MAX_WAIT_SECONDS = 24*3600
CLOCK_SLACK = 300  # A saved time further ahead than this means the PC's clock went back: the timers start again.
MACHINE_ID = re.compile(r'[0-9a-f]{16}')
KEY = re.compile(r'[A-Za-z0-9_-]{43}')
INSTALL = re.compile(r'[0-9a-f]{32}')
LOOPBACK = {'127.0.0.1', 'localhost', '::1'}
METRICS = (('xem', 'views'), ('x3', 'v3'), ('x60', 'v60'), ('tg', 'watch'))
# The same counting as the Page table's "Đăng hôm nay" column (facebook_ui.POSTED_STATES …, owner 21–23/11/2026).
POSTED_STATES = {'submitted', 'published', 'verifying'}
FAILED_STATES = {'needs_attention'}
WAITING_STATES = {'armed', 'preparing', 'submitting'}
MARKS = ('✔', '✘', '⏳')
_SENDERS = {}
_SENDERS_LOCK = threading.Lock()


# ---------- Connection code and settings ----------

def parse_code(text):
    """'TEO1.<base64url JSON {u, m, k, n}>' from the web page's "Thêm máy" -> dict(url, machine, key, name).
    ValueError (owner-facing) otherwise."""
    text = ''.join(str(text or '').split())
    if not text.startswith(CODE_PREFIX):
        raise ValueError('Mã kết nối phải bắt đầu bằng "TEO1." (sao chép nguyên mã ở trang web, mục Máy).')
    payload = text[len(CODE_PREFIX):]
    if not re.fullmatch(r'[A-Za-z0-9_-]{20,1000}', payload):
        raise ValueError('Mã kết nối bị thiếu hoặc sai một phần. Sao chép lại nguyên mã.')
    try:
        data = json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload) % 4)).decode('utf-8'))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise ValueError('Mã kết nối bị thiếu hoặc sai một phần. Sao chép lại nguyên mã.') from None
    if not isinstance(data, dict):
        raise ValueError('Mã kết nối không đúng mẫu.')
    url = check_url(data.get('u'))
    machine, key, name = data.get('m'), data.get('k'), data.get('n', '')
    if not isinstance(machine, str) or not MACHINE_ID.fullmatch(machine) or not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError('Mã kết nối không đúng mẫu (thiếu mã máy hoặc khóa).')
    name = _clean_message(name)[:60] if isinstance(name, str) else ''
    return dict(url=url, machine=machine, key=key, name=name)


def check_url(value):
    """https://host[:port] only (http only for this PC itself, for testing). No path, user or query: the key goes nowhere else."""
    if not isinstance(value, str) or len(value) > 200:
        raise ValueError('Địa chỉ trang trong mã kết nối không hợp lệ.')
    parts = urllib.parse.urlsplit(value.strip())
    try:
        parts.port
    except ValueError:
        raise ValueError('Địa chỉ trang trong mã kết nối không hợp lệ.') from None
    host = (parts.hostname or '').lower()
    if (not host or parts.username is not None or parts.password is not None or parts.query or parts.fragment
            or parts.path not in ('', '/') or parts.scheme not in ('https', 'http') or (parts.scheme == 'http' and host not in LOOPBACK)
            or not re.fullmatch(r'[a-z0-9.:\[\]-]+', parts.netloc.lower())):
        raise ValueError('Địa chỉ trang trong mã kết nối phải là https://… (không đường dẫn phụ).')
    return f'{parts.scheme}://{parts.netloc.lower()}'


def folder_of(data_dir):
    return Path(data_dir).resolve()/FOLDER


def _read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _number(value):
    """A saved time or count as a float; anything else (a damaged file) as 0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def load_settings(data_dir):
    """dict(enabled, url, machine, name, install); a damaged or missing file reads as 'off, no code'."""
    data = _read_json(folder_of(data_dir)/'settings.json')
    settings = dict(enabled=data.get('enabled') is True, url='', machine='', name='', install='')
    try:
        settings['url'] = check_url(data.get('url')) if data.get('url') else ''
    except ValueError:
        settings['url'] = ''
    if isinstance(data.get('machine'), str) and MACHINE_ID.fullmatch(data['machine']):
        settings['machine'] = data['machine']
    if isinstance(data.get('name'), str):
        settings['name'] = _clean_message(data['name'])[:60]
    if isinstance(data.get('install'), str) and INSTALL.fullmatch(data['install']):
        settings['install'] = data['install']
    if not settings['url'] or not settings['machine']:
        settings.update(url='', machine='', name='', enabled=False)
    return settings


def save_settings(data_dir, settings):
    value = dict(version=1, enabled=bool(settings.get('enabled')), url=settings.get('url', ''), machine=settings.get('machine', ''),
                 name=settings.get('name', ''), install=settings.get('install') or uuid.uuid4().hex,
                 saved_at=datetime.datetime.now().astimezone().isoformat(timespec='seconds'))
    atomic_json(folder_of(data_dir)/'settings.json', value)
    return load_settings(data_dir)


def set_enabled(data_dir, enabled):
    """The "Bật gửi số liệu lên web" box. Turning on needs a saved code."""
    settings = load_settings(data_dir)
    if enabled and not settings['machine']:
        raise ValueError('Chưa có mã kết nối. Dán mã từ trang web rồi bấm Lưu mã.')
    settings['enabled'] = bool(enabled)
    return save_settings(data_dir, settings)


def _entropy(machine):
    return ('TeoDubStudio.StatsShare.'+machine).encode('ascii')


def _replace_bytes(path, data):
    """Write a small file whole or not at all (as common.atomic_json, for bytes)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('xb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(7):
            try:
                os.replace(temporary, path)
                break
            except OSError as exc:
                if os.name != 'nt' or getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 6:
                    raise
                time.sleep(.01*2**attempt)
    finally:
        temporary.unlink(missing_ok=True)


def seal_key(data_dir, machine, key):
    """The machine key, sealed with Windows DPAPI for this Windows user (meta_page_api pattern). Never written as text."""
    if os.name != 'nt':
        raise ValueError('Lưu mã cần mã hóa của Windows; không lưu mã dạng chữ.')
    import pywintypes
    import win32crypt
    try:
        sealed = win32crypt.CryptProtectData(key.encode('ascii'), 'Teo Web so lieu', _entropy(machine), None, None, 0x01)
    except pywintypes.error:
        raise ValueError('Windows chưa mã hóa được mã. Mã chưa được lưu; không lưu mã dạng chữ.') from None
    _replace_bytes(folder_of(data_dir)/'key.bin', sealed)


def unseal_key(data_dir, machine):
    message = 'Không mở được mã đã lưu trên máy/tài khoản Windows này. Dán lại mã kết nối.'
    try:
        import pywintypes
        import win32crypt
    except ImportError:
        raise ValueError(message) from None
    try:
        blob = (folder_of(data_dir)/'key.bin').read_bytes()
        _, plain = win32crypt.CryptUnprotectData(blob, _entropy(machine), None, None, 0x01)
        key = plain.decode('ascii')
    except (OSError, ValueError, pywintypes.error):
        raise ValueError(message) from None
    if not KEY.fullmatch(key):
        raise ValueError('Mã đã lưu bị hỏng. Dán lại mã kết nối.')
    return key


def save_code(data_dir, code, *, enabled):
    """A pasted connection code: key sealed first, then the settings (a half-saved code never looks usable). The status
    starts again, so a new code is tried at once even after the old one was refused."""
    parsed = parse_code(code)
    current = load_settings(data_dir)
    seal_key(data_dir, parsed['machine'], parsed['key'])
    write_status(data_dir, {})
    return save_settings(data_dir, dict(enabled=enabled, url=parsed['url'], machine=parsed['machine'], name=parsed['name'],
                                        install=current['install']))


def forget_code(data_dir):
    """"Xóa mã khỏi máy này": the key and the address go; the install id stays (the web page still knows this PC by it)."""
    current = load_settings(data_dir)
    (folder_of(data_dir)/'key.bin').unlink(missing_ok=True)
    save_settings(data_dir, dict(enabled=False, install=current['install']))
    write_status(data_dir, {})


def load_status(data_dir):
    return _read_json(folder_of(data_dir)/'status.json')


def write_status(data_dir, status):
    atomic_json(folder_of(data_dir)/'status.json', dict(status, version=1))


# ---------- Numbers, exactly as the Page table shows them ----------

def parse_count(text):
    """'9,999' / '9.999' / '12' -> int; '1,2 N', '3.4K', '2 Tr' -> int; '--' or anything unknown -> None (shown, not summed)."""
    from teodub.page_insights import NO_VALUE
    text = str(text if text is not None else '').replace('\xa0', ' ').strip()
    if not text or text in NO_VALUE:
        return None
    if re.fullmatch(r'[0-9]+|[0-9]{1,3}(?:[.,][0-9]{3})+', text):
        return int(re.sub(r'[.,]', '', text))
    match = re.fullmatch(r'([0-9]+(?:[.,][0-9]+)?)\s*(k|n|m|tr|b|t)\.?', text, re.IGNORECASE)
    if match:
        scale = {'k': 1e3, 'n': 1e3, 'm': 1e6, 'tr': 1e6, 'b': 1e9, 't': 1e9}[match.group(2).lower()]
        return int(round(float(match.group(1).replace(',', '.'))*scale))
    return None


_UNITS = {}
for _seconds, _names in ((86400, ('d', 'day', 'days', 'ngày')), (3600, ('h', 'hr', 'hrs', 'hour', 'hours', 'giờ')),
                         (60, ('m', 'min', 'mins', 'minute', 'minutes', 'phút')), (1, ('s', 'sec', 'secs', 'second', 'seconds', 'giây'))):
    for _name in _names:
        _UNITS[_name] = _seconds


def parse_duration(text):
    """'474d 14h', '9m 59s', '9 giờ 9 phút', '59 giây' -> seconds; '--' or anything unknown -> None."""
    from teodub.page_insights import NO_VALUE
    text = str(text if text is not None else '').replace('\xa0', ' ').strip().lower()
    if not text or text in NO_VALUE or not re.fullmatch(r'(?:\s*[0-9]+(?:[.,][0-9]+)?\s*[^\W\d_]+)+\s*', text):
        return None
    total = 0.0
    for number, unit in re.findall(r'([0-9]+(?:[.,][0-9]+)?)\s*([^\W\d_]+)', text):
        if unit not in _UNITS:
            return None
        total += float(number.replace(',', '.'))*_UNITS[unit]
    return int(round(total))


def counts_of(text):
    """'✔ 2 · ✘ 1 · ⏳ 1' -> [2, 1, 1]; '—' -> [0, 0, 0]."""
    counts = [0, 0, 0]
    for mark, number in re.findall(r'([✔✘⏳]) ([0-9]+)', str(text or '')):
        counts[MARKS.index(mark)] = int(number)
    return counts


def posts_today_text(rows, start, end, label_of=None):
    """Same as facebook_ui.posts_today_text (a Tk module, so it is not imported here): test_stats_share fails when the two
    bodies differ, so a change to the Page table's counting must be made here too."""
    from teodub.page_post_look import count_as as look_count
    from teodub.page_schedule_recovery import STOPPED_BEFORE_PUBLISH, UNVERIFIED
    from teodub.page_schedule_facebook import count_as
    counts = [0, 0, 0]
    for row in rows:
        if not start <= float(row['due_at']) < end:
            continue
        special = label_of(row) if label_of else None
        facebook = look_count(special)
        if facebook is None:
            facebook = count_as(special)
        if facebook is not None:
            slot = facebook
        elif special == STOPPED_BEFORE_PUBLISH:
            slot = 1
        elif special == UNVERIFIED:
            slot = 0
        elif row['state'] in FAILED_STATES:
            slot = 1
        elif row['state'] in POSTED_STATES:
            slot = 0
        elif row['state'] in WAITING_STATES:
            slot = 2
        else:
            continue
        counts[slot] += 1
    parts = [mark+' '+str(number) for mark, number in zip(('✔', '✘', '⏳'), counts) if number]
    return ' · '.join(parts) if parts else '—'


def posts_today(data_dir, today=None):
    """{(account, page): '✔ 2 · ✘ 1 · ⏳ 1'} as facebook_ui.FacebookPanel.posts_today builds it (Tèo's own schedule, read only:
    PageScheduleStore.list() opens nothing when there is no schedule file). Never raises."""
    try:
        from teodub.page_post_look import label as look_label
        from teodub.page_schedule import PageScheduleStore
        from teodub.page_schedule_facebook import label as facebook_label
        from teodub.page_schedule_recovery import attempt_label
        start = datetime.datetime.combine(today or datetime.date.today(), datetime.time.min).timestamp()
        store = PageScheduleStore(data_dir)
        grouped = {}
        for row in store.list():
            grouped.setdefault((row['account_id'], row['page_key']), []).append(row)
        return {key: posts_today_text(rows, start, start+86400, lambda row: look_label(store, row) or facebook_label(store, row)
                                      or attempt_label(store, row))
                for key, rows in grouped.items()}
    except Exception:
        return {}


def _local_time(value):
    """Tèo's saved times ('2026-12-14T06:07:00') as local wall-clock text without zone, or ''."""
    try:
        moment = datetime.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return ''
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment.replace(microsecond=0).isoformat(timespec='seconds')


def _change(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and abs(value) <= 1e9 else None


def _range_entry(key, entry):
    from teodub.page_insights import show_metric, span_of
    metrics = entry['metrics']
    out = dict(key=key, luc=_local_time(entry.get('at')), nhan=span_of(str(entry.get('label', ''))))
    for ours, theirs in METRICS:
        metric = metrics.get(theirs)
        try:
            shown = show_metric(metric)
        except (KeyError, TypeError, AttributeError):
            shown = '—'
        value = metric.get('value') if isinstance(metric, dict) else None
        number = parse_duration(value) if ours == 'tg' else parse_count(value)
        out[ours] = dict(s=shown, n=number, d=_change(metric.get('change')) if isinstance(metric, dict) else None)
    return out


def build_snapshot(data_dir, *, now=None, version=None, computer=None):
    """The v1 snapshot of every saved Page of every account on this PC, with the same values the Page table shows.
    Reads only. Raises ValueError when accounts.json cannot be read (the Page table cannot either)."""
    from teodub.facebook_accounts import FacebookAccounts
    from teodub.page_insights import CHOICES, PageInsights, is_complete, parse_range
    now = (now or datetime.datetime.now()).replace(microsecond=0)
    today = now.date()
    accounts = FacebookAccounts(data_dir).load()
    names = {row['id']: row['name'] for row in accounts['accounts']}
    store = PageInsights(data_dir)
    items = store.load()
    posts = posts_today(data_dir, today)
    keys = []
    for choice, _ in CHOICES:
        try:
            keys.append((choice, parse_range(choice, today)['key']))
        except ValueError:
            continue  # 'Tháng này' on the 1st: Tèo shows nothing either.
    page_keys = []
    pages = []
    for row in accounts['pages']:
        try:
            entry = dict(tk=str(names.get(row['account_id'], '')), ten=str(row['name']), pid=str(row.get('page_id') or ''), url=str(row['url']))
            if row.get('facebook_name'):
                entry['ten_fb'] = str(row['facebook_name'])
            followers = store.followers(row['account_id'], row['id'], items)
            if followers:
                entry['td'] = dict(s=followers['value'], n=parse_count(followers['value']), luc=_local_time(followers.get('at')))
            text = posts.get((row['account_id'], row['id']), '—')
            entry['dh'] = dict(s=text, n=counts_of(text), ngay=today.isoformat())
            ranges = {}
            for choice, key in keys:
                saved = store.get(row['account_id'], row['id'], key, items)
                if saved and choice == 'yesterday' and not is_complete(key, saved):
                    continue  # Same rule as the Page table (insight_entry).
                if saved:
                    ranges[choice] = _range_entry(key, saved)
            entry['k'] = ranges
            page_keys.append((row['account_id'],row['id']))
            pages.append(entry)
        except (KeyError, TypeError, AttributeError, ValueError):
            continue  # One odd row never stops the others.
    if version is None:
        from teodub.version import current
        version = current()['version']
    snapshot = dict(v=1, teo=str(version), may=(computer if computer is not None else platform.node())[:64], ngay=today.isoformat(),
                luc=now.isoformat(timespec='seconds'), trang=pages)
    try:
        from teodub.stats_operations import enrich
        enrich(snapshot,page_keys,data_dir,today,MAX_BODY)
    except Exception:
        pass  # A reporting error must not interrupt the existing sender.
    return snapshot


def digest_of(snapshot):
    """What makes two snapshots "the same" (the build time is left out)."""
    stable = {key: value for key, value in snapshot.items() if key != 'luc'}
    return hashlib.sha256(json.dumps(stable, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


# ---------- Sending ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # urllib then raises HTTPError(3xx): the key is never sent to another address.


def make_opener(context=None):
    """No proxy from the environment either: the key goes straight to the address in the code."""
    if context is None:
        context = ssl.create_default_context()
        try:
            import certifi
            context.load_verify_locations(certifi.where())  # Windows' store plus certifi: a PC missing a root still works.
        except Exception:
            pass
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(), urllib.request.HTTPSHandler(context=context))


def _clean_message(text):
    return re.sub(r'[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]', ' ', str(text or ''))[:300].strip()


def send(settings, key, snapshot, *, opener=None, timeout=TIMEOUT_SECONDS):
    """POST the snapshot. -> dict(status=HTTP code or 0, data=dict, message, retry_after=seconds or None). Never raises."""
    body = json.dumps(snapshot, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if len(body) > MAX_BODY:
        return dict(status=413, data={}, message='Dữ liệu quá lớn để gửi (quá nhiều Page trên máy này).', retry_after=None)
    request = urllib.request.Request(settings['url']+SEND_PATH, data=body, method='POST', headers={
        'Content-Type': 'application/json', 'Accept': 'application/json', 'Authorization': 'Bearer '+key,
        'X-Teo-May': settings['machine'], 'X-Teo-Cai-Dat': settings['install'], 'User-Agent': 'TeoDubStudio-StatsShare/1'})
    try:
        with (opener or make_opener()).open(request, timeout=timeout) as response:
            code = response.status
            raw = response.read(65536)
        try:
            data = json.loads(raw.decode('utf-8'))
        except ValueError:
            data = {}
        return dict(status=code, data=data if isinstance(data, dict) else {}, message='', retry_after=None)
    except urllib.error.HTTPError as error:
        try:
            data = json.loads(error.read(65536).decode('utf-8'))
        except Exception:
            data = {}
        finally:
            error.close()
        data = data if isinstance(data, dict) else {}
        retry = error.headers.get('Retry-After') if error.headers else None
        try:
            retry = max(1, min(int(retry), MAX_WAIT_SECONDS)) if retry is not None else None
        except ValueError:
            retry = None
        if 300 <= error.code < 400:
            message = f'Trang trả về chuyển hướng ({error.code}); Tèo không gửi theo. Kiểm tra lại địa chỉ trong mã.'
        else:
            message = _clean_message(data.get('loi'))[:200] or f'Trang trả lỗi {error.code}.'
        return dict(status=error.code, data=data, message=message, retry_after=retry)
    except (urllib.error.URLError, OSError, ValueError) as error:
        reason = getattr(error, 'reason', error)
        return dict(status=0, data={}, message='Chưa kết nối được tới trang ('+_clean_message(reason)[:120]+').', retry_after=None)


def _intervals(*sources):
    """The send intervals: the defaults, then what the web page said (each source a dict; damaged values are skipped)."""
    value = dict(DEFAULT_INTERVALS)
    for source in sources:
        if not isinstance(source, dict):
            continue
        for name, floor in FLOORS.items():
            number = source.get(name)
            if isinstance(number, int) and not isinstance(number, bool) and floor <= number <= MAX_WAIT_SECONDS:
                value[name] = number
    return value


class StatsShare:
    """The background sender of one data folder. tick() decides and sends; run() calls it every minute until stop()."""

    def __init__(self, data_dir, *, clock=time.time, opener=None, unseal=unseal_key, build=build_snapshot, first_delay=FIRST_LOOK_SECONDS):
        self.data_dir = Path(data_dir)
        self.clock = clock
        self.opener = opener
        self.unseal = unseal
        self.build = build
        self.first_delay = first_delay
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.forced = threading.Event()
        self.busy = threading.Lock()
        self.thread = None

    def start(self):
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self.run, name='teo-stats-share', daemon=True)
            self.thread.start()
        return self

    def stop(self):
        self.stopping.set()
        self.wake.set()

    def send_now(self):
        """'Gửi thử ngay' / just turned on: send at the next moment, whatever the timers say."""
        self.forced.set()
        self.wake.set()

    def run(self):
        self.wake.wait(self.first_delay)
        self.wake.clear()
        while not self.stopping.is_set():
            try:
                self.tick()
            except Exception as exc:  # Never let the thread die; say what happened (once, not every minute).
                try:
                    message = 'Chưa đọc được số liệu để gửi: '+_clean_message(exc)[:200]
                    status = load_status(self.data_dir)
                    if status.get('message') != message or status.get('result') != 'error':
                        status.update(result='error', code=0, message=message, last_try=self.clock())
                        write_status(self.data_dir, status)
                except Exception:
                    pass
            self.wake.wait(TICK_SECONDS)
            self.wake.clear()

    def tick(self):
        """One look. -> what happened: 'off', 'no-code', 'waiting', 'not-due', 'sent', 'failed'."""
        with self.busy:
            forced = self.forced.is_set()
            self.forced.clear()
            settings = load_settings(self.data_dir)
            if not settings['machine']:
                return 'no-code'
            if not settings['enabled'] and not forced:
                return 'off'
            status = load_status(self.data_dir)
            now = self.clock()
            wait_until = _number(status.get('wait_until'))
            if wait_until > now+MAX_WAIT_SECONDS+CLOCK_SLACK:
                wait_until = 0  # The clock went back a lot: do not wait for a time that will not come.
            if not forced and now < wait_until:
                return 'waiting'
            snapshot = self.build(self.data_dir)
            digest = digest_of(snapshot)
            intervals = _intervals(status.get('intervals'))
            last_ok = _number(status.get('last_ok'))
            if last_ok > now+CLOCK_SLACK:
                last_ok = 0
            changed = digest != status.get('digest')
            if not (forced or (changed and now-last_ok >= intervals['doi_it_nhat']) or now-last_ok >= intervals['nhip']):
                return 'not-due'
            status['last_try'] = now
            try:
                key = self.unseal(self.data_dir, settings['machine'])
            except ValueError as exc:
                status.update(result='error', code=0, message=str(exc), wait_until=now+REFUSED_SECONDS[401])
                write_status(self.data_dir, status)
                return 'failed'
            answer = send(settings, key, snapshot, opener=self.opener)
            if answer['status'] == 200 and answer['data'].get('ok') is True:
                status.update(result='ok', code=200, message='', last_ok=now, digest=digest, failures=0, wait_until=0,
                              pages=len(snapshot['trang']), server_name=_clean_message(answer['data'].get('ten'))[:60],
                              intervals=_intervals(status.get('intervals'), answer['data']))
                write_status(self.data_dir, status)
                return 'sent'
            failures = int(_number(status.get('failures')))+1
            code = answer['status']
            if answer['retry_after']:
                wait = answer['retry_after']
            elif code in REFUSED_SECONDS:
                wait = REFUSED_SECONDS[code]
            else:
                wait = BACKOFF_SECONDS[min(failures, len(BACKOFF_SECONDS))-1]
            status.update(result='error', code=code, message=answer['message'] or 'Gửi chưa được.', failures=failures,
                          wait_until=now+min(wait, MAX_WAIT_SECONDS))
            write_status(self.data_dir, status)
            return 'failed'


def start_in_background(data_dir):
    """Called once by app.main. Returns the sender (its thread idles while the feature is off), or None. Never raises."""
    try:
        key = str(Path(data_dir).resolve())
        with _SENDERS_LOCK:
            sender = _SENDERS.get(key)
            if sender is None:
                sender = _SENDERS[key] = StatsShare(data_dir)
        return sender.start()
    except Exception:
        return None


def describe(settings, status, now=None):
    """The status line of the "Web số liệu…" window."""
    now = time.time() if now is None else now

    def moment(value):
        try:
            return datetime.datetime.fromtimestamp(float(value)).strftime('%H:%M %d/%m')
        except (TypeError, ValueError, OverflowError, OSError):
            return '?'

    if not settings['machine']:
        return 'Chưa có mã kết nối. Lấy mã ở trang web (mục Máy → Thêm máy) rồi dán vào ô dưới.'
    parts = [f'Máy “{settings["name"] or settings["machine"]}” → {settings["url"]}. '
             +('Đang bật gửi.' if settings['enabled'] else 'Chưa bật gửi (chỉ gửi khi bấm Gửi thử ngay).')]
    if status.get('last_ok'):
        parts.append(f'Gửi được lần cuối lúc {moment(status["last_ok"])} ({int(_number(status.get("pages")))} Page).')
    if status.get('result') == 'error':
        line = f'Lần thử lúc {moment(status.get("last_try"))} chưa được: {_clean_message(status.get("message"))}'
        if _number(status.get('wait_until')) > now:
            line += f' Tự thử lại lúc {moment(status["wait_until"])}.'
        parts.append(line)
    elif not status.get('last_ok'):
        parts.append('Chưa gửi lần nào.')
    return ' '.join(parts)
