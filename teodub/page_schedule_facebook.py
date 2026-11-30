"""Owner request, 24–26/11/2026: "Hẹn giờ đăng trên Facebook" for one Page.

What the owner does
-------------------
The owner turns this on for a Page and gives a number of days (1 to MAX_DAYS, today included). Tèo then hands that Page's own Tèo
schedules for those days to Facebook's "Lên lịch đăng sau" (Schedule for later), each at its own time, one video after another. Facebook
then posts them itself, even while this PC is off.

How each video is sent
----------------------
Every video goes through the usual posting steps: page_schedule, then the Chrome worker, then facebook_web_post. There is one
difference: before the final button, Tèo opens "Lựa chọn lịch đăng", chooses that date and time, reads them back, and clicks "Lên lịch"
exactly once.

Blocks of days
--------------
- Days come in blocks of `days`, counted from the day the feature was turned on.
- About SEND_BEFORE_SECONDS before the first post of the next block, Tèo sends that block. If Tèo is not running then, it sends the
  block as soon as it runs again.
- Each block is laid out on the Page's CURRENT daily posting times, so changed times apply from the next block on. The videos keep their
  own order.
- A video that is not ready (its new voice is still being made) is not sent. The next ready video takes its time, and the unready video
  moves to the first time after the block.

When something goes wrong
-------------------------
- Not enough ready videos for every time of the block: nothing of the block is sent, and the owner is told at once. The schedules stay
  Tèo's own and are posted by Tèo as before. Tèo looks again every SHORT_RETRY_SECONDS.
- A video that ends any other way than "sent once" stops the block. The remaining videos stay Tèo's own schedules. Tèo never tries
  again by itself (only the owner's button starts again).

Turning it off, and same-minute posts
-------------------------------------
- Turned off: no new blocks are sent. What Facebook already has stays there and is still posted.
- Tèo never posts on the Page at the same minute (same date and time) as a post already scheduled on Facebook; see `clash`.

What is kept
------------
page-publishing/facebook-schedule.json, written atomically, holds:
- pages: one entry per Page (on/off, days, first day, status);
- rows: the schedules Facebook holds.

A row Facebook holds is a 'submitted' schedule (sent once), so every other part of Tèo already counts it as sent and never sends it
again. Its label says "Đã hẹn trên Facebook" until its time, then "Đã đăng (lịch Facebook)".
"""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import threading
import time

from teodub.common import atomic_json
from teodub.page_schedule import LOCAL_TIME, display_time

FILE_NAME = 'facebook-schedule.json'
MAX_DAYS = 7
LEAD_SECONDS = 45*60  # A time must be at least this far ahead when Tèo plans to send it.
FACEBOOK_LEAD_SECONDS = 36*60  # Facebook's own minimum, plus a margin. On 26/11, at 09:15 the earliest choice was 09:50.
SEND_BEFORE_SECONDS = 3600  # The next block is sent this long before its first post (owner 25/11/2026).
GAP_SECONDS = 60  # The pause between two videos, so Facebook does not see a burst.
CHECK_SECONDS = 60  # How often each Page that is turned on is looked at.
SHORT_RETRY_SECONDS = 300  # After "not enough videos", look again this much later.
NUMBERS_SECONDS = 180  # Read the account's numbers this long after a scheduled post's time (as after Tèo's own posts).
SAME_MINUTE = 60
# Rows at these times are already on Facebook or being sent. Facebook's own rows are added from the file.
TAKEN_STATES = frozenset({'preparing', 'submitting', 'verifying', 'submitted', 'published'})
WAITING_LABEL = 'Đã hẹn trên Facebook'
POSTED_LABEL = 'Đã đăng (lịch Facebook)'
_LOCK = threading.RLock()
_CACHE = {}


def path(store):
    return Path(store.path).parent/FILE_NAME


def key(account_id, page_key):
    return str(account_id)+'|'+str(page_key)


def _clean(data):
    pages = data.get('pages') if isinstance(data, dict) else None
    rows = data.get('rows') if isinstance(data, dict) else None
    pages = {k: v for k, v in (pages or {}).items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(pages, dict) else {}
    rows = {k: v for k, v in (rows or {}).items() if isinstance(k, str) and isinstance(v, dict)
            and type(v.get('at')) in (int, float)} if isinstance(rows, dict) else {}
    return dict(pages=pages, rows=rows)


def load(store):
    """dict(pages, rows). A missing or damaged file reads as empty. A small cache keyed by the file's size and time."""
    file = path(store)
    try:
        stat = file.stat()
    except OSError:
        return dict(pages={}, rows={})
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _CACHE.get(str(file))
    if cached and cached[0] == stamp:
        return json.loads(cached[1])
    try:
        data = _clean(json.loads(file.read_text(encoding='utf-8')))
    except (OSError, ValueError):
        return dict(pages={}, rows={})
    _CACHE[str(file)] = (stamp, json.dumps(data, ensure_ascii=False))
    return data


def save(store, data):
    atomic_json(path(store), dict(version=1, **_clean(data)))


def _change(store, change):
    with _LOCK:
        data = load(store)
        result = change(data)
        save(store, data)
        return result


def entry(store, account_id, page_key):
    """The Page's settings: enabled, days, anchor (first day, YYYY-MM-DD), status, note …; {} when it was never turned on."""
    return dict(load(store)['pages'].get(key(account_id, page_key)) or {})


def _iso():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _day(stamp):
    return datetime.fromtimestamp(float(stamp), LOCAL_TIME).date()


def _at(day, text):
    hour, minute = map(int, text.split(':'))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TIME).timestamp()


def _end(day):
    """The first second after `day` (local time)."""
    return datetime(day.year, day.month, day.day, tzinfo=LOCAL_TIME).timestamp()+86400


def _short_day(day):
    return day.strftime('%d/%m')


def _days(value):
    if type(value) is not int or not 1 <= value <= MAX_DAYS:
        raise ValueError(f'Gõ số ngày từ 1 đến {MAX_DAYS} (tính cả hôm nay).')
    return value


def block_of(settings, today):
    """(first day, last day) of the block that holds `today`. Blocks of `days` days start on the anchor day."""
    anchor = date.fromisoformat(settings['anchor'])
    days = settings['days']
    index = max(0, (today-anchor).days//days)
    start = anchor+timedelta(days=index*days)
    return start, start+timedelta(days=days-1)


def page_times(store, account_id, page_key):
    from teodub.page_schedule_replan import page_times as saved
    return saved(store.data_dir, account_id, page_key)


def window(settings, times, now):
    """What may be sent now. Returns a dict with these keys:
    - begin: now + LEAD_SECONDS.
    - end: the end of this block, or the end of the next block once its send time has come. It equals `begin` (nothing to send)
      while this block's own send time has not come yet.
    - block, next_block: (first day, last day) of each.
    - send_at: this block's send time. It is None for the first block, which goes at once because the owner just turned it on.
    - send_next_at: SEND_BEFORE_SECONDS before the first post of the next block.
    Owner 25/11/2026: a block goes about an hour before its first post, so posting times changed until then still count."""
    today = _day(now)
    first, last = block_of(settings, today)
    next_first = last+timedelta(days=1)
    next_last = next_first+timedelta(days=settings['days']-1)
    send_at = None if first <= date.fromisoformat(settings['anchor']) else _at(first, times[0])-SEND_BEFORE_SECONDS
    send_next_at = _at(next_first, times[0])-SEND_BEFORE_SECONDS
    begin = now+LEAD_SECONDS
    if send_at is not None and now < send_at:
        end = begin
    else:
        end = _end(next_last if now >= send_next_at else last)
    return dict(begin=begin, end=end, block=(first, last), next_block=(next_first, next_last), send_at=send_at,
                send_next_at=send_next_at)


def _untouched(row):
    return not any(row.get(field) for field in ('attempted_at', 'request_id', 'phase', 'finished_at'))


def _ready(row, manifests):
    from teodub.page_schedule_voice import blocked_reason
    return not blocked_reason(row, manifests) and Path(str(row['source'].get('path') or '')).is_file()


def plan(store, account_id, page_key, settings, now=None, *, running=()):
    """What sending this Page's block would do now. Pure reading: nothing is changed.

    Returns a dict with these keys:
    - slots: the free posting times of the window;
    - batch: [(schedule id, time, label)] for the videos to send, in order;
    - assignments: {id: new due_at} for every schedule whose time moves;
    - expected: {id: its current due_at};
    - need, have, short: how many times there are, how many videos are ready, and how many are missing;
    - block, next_block, send_next_at, odd_times;
    - error: '' or why nothing can be planned."""
    now = time.time() if now is None else float(now)
    times = page_times(store, account_id, page_key)
    result = dict(slots=[], batch=[], assignments={}, expected={}, messages={}, need=0, have=0, short=0, error='',
                  block=None, next_block=None, send_at=None, send_next_at=None, odd_times=[])
    if not times:
        result['error'] = ('Page chưa có giờ đăng mỗi ngày. Đặt giờ đăng ở cửa sổ quản lý Page (AI → giờ đăng) rồi bật lại hẹn giờ.')
        return result
    span = window(settings, times, now)
    begin, end = span['begin'], span['end']
    result.update(block=span['block'], next_block=span['next_block'], send_at=span['send_at'], send_next_at=span['send_next_at'],
                  odd_times=[text for text in times if int(text.split(':')[1]) % 5])
    rows = store.list(account_id, page_key)
    by_id = {row['id']: row for row in rows}
    held = [entry['at'] for ident, entry in load(store)['rows'].items()
            if (entry.get('account_id'), entry.get('page_key')) == (account_id, page_key)]
    taken = [row['due_at'] for row in rows if row['state'] in TAKEN_STATES
             or (row['state'] == 'needs_attention' and row['attempted_at'])
             or (row['state'] == 'armed' and row['source'].get('kind') == 'text')]+held  # A text post Tèo posts keeps its minute.
    slots = []
    day = _day(now)
    while _end(day) <= end+1:
        for text in times:
            stamp = _at(day, text)
            if (begin <= stamp < end and not int(text.split(':')[1]) % 5
                    and all(abs(stamp-other) >= SAME_MINUTE for other in taken+slots)):
                slots.append(stamp)
        day += timedelta(days=1)
    candidates = sorted((row for row in rows if row['state'] == 'armed' and _untouched(row)
                         and row['source'].get('kind') != 'text' and row['source'].get('campaign')
                         and row['due_at'] >= begin and row['id'] not in running),
                        key=lambda row: (row['due_at'], row['created_at'], row['id']))
    manifests = {}
    ready = [row for row in candidates if _ready(row, manifests)]
    result.update(slots=slots, need=len(slots), have=len(ready), short=max(0, len(slots)-len(ready)))
    if not slots or result['short']:
        return result
    chosen = ready[:len(slots)]
    chosen_ids = {row['id'] for row in chosen}
    assignments = {row['id']: stamp for row, stamp in zip(chosen, slots)}
    rest = [row for row in candidates if row['id'] not in chosen_ids]
    beyond = sorted(row['due_at'] for row in candidates if row['due_at'] >= end)
    for row, stamp in zip(rest, beyond):
        assignments[row['id']] = stamp
    extra = rest[len(beyond):]
    if extra:
        from teodub.page_schedule_replan import free_slots
        moving = {row['id'] for row in extra}
        fixed = [dict(row, due_at=assignments.get(row['id'], row['due_at'])) for row in rows if row['id'] not in moving]
        start = max([end]+list(assignments.values()))+SAME_MINUTE
        for row, stamp in zip(extra, free_slots(times, len(extra), fixed, now, start)):
            assignments[row['id']] = stamp
    result['batch'] = [(row['id'], stamp, row['source'].get('label', '')) for row, stamp in zip(chosen, slots)]
    result['assignments'] = {ident: stamp for ident, stamp in assignments.items() if stamp != by_id[ident]['due_at']}
    result['expected'] = {ident: by_id[ident]['due_at'] for ident in result['assignments']}
    for ident, stamp in result['assignments'].items():
        result['messages'][ident] = (
            f'Sẽ hẹn lên Facebook lúc {display_time(stamp)} (UTC+7); chờ lượt gửi.' if ident in chosen_ids else
            f'Dời sang {display_time(stamp)} (UTC+7) khi xếp đợt hẹn giờ Facebook (video chưa sẵn sàng hoặc theo giờ đăng mới).')
    return result


def preview(store, account_id, page_key, days, now=None, *, running=()):
    """The plan the owner would start by turning it on now with `days`."""
    now = time.time() if now is None else float(now)
    settings = dict(enabled=True, days=_days(days), anchor=_day(now).isoformat())
    return plan(store, account_id, page_key, settings, now, running=running)


def enable(store, account_id, page_key, days, now=None):
    """Turn it on (or change the number of days): blocks start again today."""
    now = time.time() if now is None else float(now)
    days = _days(days)

    def change(data):
        item = data['pages'].setdefault(key(account_id, page_key), {})
        item.update(account_id=account_id, page_key=page_key, enabled=True, days=days, anchor=_day(now).isoformat(),
                    status='', note='', notified='', retry_at=0, updated_at=_iso())
        return dict(item)
    return _change(store, change)


def disable(store, account_id, page_key):
    def change(data):
        item = data['pages'].setdefault(key(account_id, page_key), dict(account_id=account_id, page_key=page_key))
        item.update(enabled=False, status='', note='Đã tắt. Bài đã hẹn trên Facebook vẫn được đăng; các lịch khác Tèo tự đăng như cũ.',
                    updated_at=_iso())
        return dict(item)
    return _change(store, change)


def set_status(store, account_id, page_key, status, note, **extra):
    def change(data):
        item = data['pages'].get(key(account_id, page_key))
        if item is None:
            return None
        item.update(status=status, note=str(note)[:600], updated_at=_iso(), **extra)
        return dict(item)
    return _change(store, change)


def record_sent(store, row, at):
    """A video was scheduled on Facebook (one "Lên lịch" click and Facebook closed the composer)."""
    def change(data):
        data['rows'][row['id']] = dict(account_id=row['account_id'], page_key=row['page_key'], at=float(at),
                                       label=str(row['source'].get('label', ''))[:200], sent_at=_iso(), numbers=False)
    _change(store, change)


def sent_message(at):
    return (f'{WAITING_LABEL} — đăng lúc {display_time(at)} (UTC+7). Facebook tự đăng kể cả khi máy tắt. '
            'Muốn đổi hoặc hủy: vào Facebook → Nội dung đã lên lịch (xóa trong Tèo không xóa trên Facebook).')


def held(store, row):
    """The Facebook time of this schedule, or None when it is not one Facebook holds."""
    item = load(store)['rows'].get(row.get('id', ''))
    if not item or row.get('state') != 'submitted':
        return None
    return float(item['at'])


def label(store, row, now=None):
    """The table's label of a schedule Facebook holds, or None."""
    at = held(store, row)
    if at is None:
        return None
    now = time.time() if now is None else now
    if now < at:
        return f'{WAITING_LABEL} — đăng lúc {datetime.fromtimestamp(at, LOCAL_TIME).strftime("%H:%M %d/%m")}'
    return POSTED_LABEL


def clash(store, row):
    """The Facebook time (same Page, same minute) this schedule would post on top of, or None. Its own entry does not count."""
    for ident, item in load(store)['rows'].items():
        if (ident != row['id'] and (item.get('account_id'), item.get('page_key')) == (row['account_id'], row['page_key'])
                and abs(float(item['at'])-float(row['due_at'])) < SAME_MINUTE):
            return float(item['at'])
    return None


def refuse_minute(store, account_id, page_key, due_at, ident=''):
    """Store guard: a new or changed Tèo time on a minute Facebook already holds for this Page is refused."""
    at = clash(store, dict(id=ident, account_id=account_id, page_key=page_key, due_at=float(due_at)))
    if at is not None:
        raise ValueError(f'Giờ {display_time(due_at)} trùng với bài đã hẹn trên Facebook lúc {display_time(at)} (UTC+7) của Page này. '
                         'Chọn giờ khác để không đăng trùng giờ.')


def note(store, account_id, page_key, now=None):
    """One line for the owner: on/off, the block, the days left and what comes next."""
    now = time.time() if now is None else now
    item = entry(store, account_id, page_key)
    if not item.get('enabled'):
        return item.get('note') or 'Đang tắt.'
    try:
        times = page_times(store, account_id, page_key)
        if not times:
            return '⚠ Page chưa có giờ đăng mỗi ngày; chưa hẹn được.'
        span = window(item, times, now)
    except (OSError, ValueError, KeyError, TypeError):
        return 'Đang bật.'
    (first, last), (next_first, next_last), send_next_at = span['block'], span['next_block'], span['send_next_at']
    left = (last-_day(now)).days+1
    text = f'Đang bật {item["days"]} ngày · đợt {_short_day(first)} → {_short_day(last)} · còn {left} ngày'
    if span['send_at'] is not None and now < span['send_at']:
        return text+f' · đợt này gửi lên Facebook khoảng {datetime.fromtimestamp(span["send_at"], LOCAL_TIME).strftime("%H:%M %d/%m")}'
    status = item.get('status')
    if status in {'short', 'error', 'waiting'} and item.get('note'):
        return text+' · ⚠ '+item['note']
    if status == 'sending':
        return text+' · '+(item.get('note') or 'Đang hẹn lên Facebook…')
    if now >= send_next_at:
        return text+f' · đợt sau {_short_day(next_first)} → {_short_day(next_last)} đã đến lượt gửi'
    return text+(f' · đợt sau {_short_day(next_first)} → {_short_day(next_last)} gửi khoảng '
                 f'{datetime.fromtimestamp(send_next_at, LOCAL_TIME).strftime("%H:%M %d/%m")}')


class FacebookScheduler:
    """Run by PageScheduleController.tick (Tk thread). At most one block is being sent at a time."""

    def __init__(self, controller):
        self.controller = controller
        self.batch = None
        self.looked = {}
        self.numbers_looked = 0
        self.last = 0

    @property
    def store(self):
        return self.controller.store

    @property
    def owner(self):
        return self.controller.owner

    def _tell(self, title, text):
        hook = getattr(self.owner, 'facebook_schedule_notice', None)
        if hook:
            try:
                hook(title, text)
            except Exception:
                pass  # A message must never get in the way of the schedules.

    def _log(self, account_id, text):
        log = getattr(self.owner, 'chrome_log', None)
        if log:
            log(account_id, text)

    def wake(self):
        """Look at every Page on the next tick (the owner just turned one on)."""
        self.looked.clear()
        self.last = 0

    def _closing(self):
        studio = getattr(self.owner, 'studio', None)
        return self.controller.closed or any(getattr(studio, flag, False) is True
                                             for flag in ('closing', 'closed', 'restart_draining'))

    def tick(self, clock):
        if clock-self.last < 2 or self._closing():
            return
        self.last = clock
        if self.batch:
            self._step(clock)
        if clock-self.numbers_looked >= 60:
            self.numbers_looked = clock
            self._numbers()
        if not self.batch:
            self._look(clock)

    def _account_busy(self, account_id):
        controller = self.controller
        for ident in list(controller.guards):
            try:
                row = self.store.get(ident)
            except ValueError:
                continue
            if row['account_id'] == account_id and row['state'] in {'preparing', 'submitting', 'verifying'}:
                return True
        session = getattr(self.owner, 'sessions', {}).get(account_id)
        return bool(session and (getattr(session, 'loading_pages', False) or any(
            item.get('state') in {'queued', 'running'} for item in getattr(session, 'post_actions', {}).values())))

    def _look(self, clock):
        now = time.time()
        for item in sorted(load(self.store)['pages'].values(), key=lambda x: (x.get('account_id', ''), x.get('page_key', ''))):
            if not item.get('enabled'):
                continue
            account_id, page_key = item.get('account_id'), item.get('page_key')
            page = key(account_id, page_key)
            if clock-self.looked.get(page, -1e9) < CHECK_SECONDS or now < float(item.get('retry_at') or 0):
                continue
            self.looked[page] = clock
            try:
                if self._account_busy(account_id):
                    continue  # Looked at again in a minute.
                from teodub.page_schedule_shopee import outside_chrome
                if outside_chrome(self.owner, account_id):
                    set_status(self.store, account_id, page_key, 'waiting',
                               'Chờ Chrome Shopee của tài khoản đóng rồi mới gửi lên Facebook.')
                    continue
                result = plan(self.store, account_id, page_key, item, now, running=set(self.controller.fb_runs))
                if result['error']:
                    set_status(self.store, account_id, page_key, 'error', result['error'])
                    continue
                if not result['slots']:
                    if item.get('status') != 'ok':
                        set_status(self.store, account_id, page_key, 'ok', '')
                    continue
                if result['short']:
                    first, last = result['block'] if result['slots'][-1] < _end(result['block'][1]) else (
                        result['block'][0], result['next_block'][1])
                    text = (f'Chưa hẹn được {_short_day(first)} → {_short_day(last)}: thiếu {result["short"]} video '
                            f'(cần {result["need"]}, có {result["have"]}). Các lịch này vẫn để Tèo tự đăng như bình thường; '
                            'đủ video là Tèo tự hẹn.')
                    mark = f'{first}|{last}'  # Told once per block.
                    set_status(self.store, account_id, page_key, 'short', text, notified=mark, retry_at=now+SHORT_RETRY_SECONDS)
                    if item.get('notified') != mark:
                        self._tell('Hẹn giờ đăng trên Facebook — thiếu video', self._page_name(account_id, page_key)+': '+text)
                        self._log(account_id, 'Hẹn giờ Facebook: '+text)
                    continue
                self._start(item, result)
                return
            except (OSError, ValueError, KeyError, TypeError) as exc:
                set_status(self.store, account_id, page_key, 'error', 'Chưa xếp được đợt hẹn giờ: '+str(exc))

    def _page_name(self, account_id, page_key):
        try:
            return self.store.activity.page(account_id, page_key)['name']
        except (OSError, ValueError, KeyError):
            return 'Page'

    def _start(self, item, result):
        account_id, page_key = item['account_id'], item['page_key']
        if result['assignments']:
            self.store.retime(account_id, page_key, result['assignments'], result['expected'], result['messages'])
        for ident, stamp, _ in result['batch']:
            if ident not in result['assignments']:
                try:
                    self.store.update(ident, expected={'armed'},
                                      message=f'Sẽ hẹn lên Facebook lúc {display_time(stamp)} (UTC+7); chờ lượt gửi.')
                except ValueError:
                    pass
        self.batch = dict(account_id=account_id, page_key=page_key, queue=[(ident, at) for ident, at, _ in result['batch']],
                          current=None, done=[], skipped=[], next_at=0.0, total=len(result['batch']))
        set_status(self.store, account_id, page_key, 'sending', f'Đang hẹn {len(result["batch"])} video lên Facebook…', notified='')
        self._log(account_id, f'Hẹn giờ Facebook: bắt đầu gửi {len(result["batch"])} video của {self._page_name(account_id, page_key)}.')

    def _step(self, clock):
        batch = self.batch
        controller = self.controller
        if batch['current']:
            ident = batch['current']
            try:
                row = self.store.get(ident)
            except ValueError:
                row = None
            if row and row['state'] == 'submitted' and ident not in controller.fb_runs:
                batch['done'].append(ident)
                batch['current'] = None
                batch['next_at'] = clock+GAP_SECONDS
                set_status(self.store, batch['account_id'], batch['page_key'], 'sending',
                           f'Đã hẹn {len(batch["done"])}/{batch["total"]} video lên Facebook…')
            elif row and ident in controller.fb_runs and row['state'] in {'armed', 'preparing', 'submitting', 'verifying'}:
                return
            else:
                controller.fb_runs.pop(ident, None)
                label = row['source'].get('label', '') if row else ident
                reason = ' '.join(str(row['message'] if row else 'Lịch không còn.').split())[:300]
                self._finish(f'Dừng ở {label}: {reason}', failed=True)
            return
        item = entry(self.store, batch['account_id'], batch['page_key'])
        if not item.get('enabled'):
            self._finish('Đã tắt hẹn giờ giữa chừng; các lịch chưa hẹn Tèo tự đăng như cũ.', failed=False)
            return
        if clock < batch['next_at'] or self._account_busy(batch['account_id']):
            return
        while batch['queue']:
            ident, at = batch['queue'].pop(0)
            try:
                row = self.store.get(ident)
            except ValueError:
                batch['skipped'].append(ident)
                continue
            if (row['state'] != 'armed' or not _untouched(row) or row['due_at'] != at or ident not in controller.guards
                    or at < time.time()+FACEBOOK_LEAD_SECONDS):
                batch['skipped'].append(ident)
                continue
            controller.fb_runs[ident] = at
            self.store.update(ident, expected={'armed'},
                              message=f'Đang hẹn lên Facebook lúc {display_time(at)} (UTC+7); chưa bấm Lên lịch.')
            batch['current'] = ident
            controller.last_tick = 0
            return
        self._finish('', failed=False)

    def _finish(self, problem, *, failed):
        batch, self.batch = self.batch, None
        account_id, page_key = batch['account_id'], batch['page_key']
        done = len(batch['done'])
        if failed:
            left = batch['total']-done
            text = (f'{problem} Đã hẹn được {done}/{batch["total"]} video. {left} video còn lại vẫn để Tèo tự đăng như cũ; '
                    'Tèo không tự thử lại — xem lịch đó, rồi bấm lại "Hẹn giờ đăng trên Facebook…" khi muốn hẹn tiếp.')
            set_status(self.store, account_id, page_key, 'error', text, retry_at=time.time()+365*86400)
            self._tell('Hẹn giờ đăng trên Facebook — đã dừng', self._page_name(account_id, page_key)+': '+text)
        else:
            extra = f' ({len(batch["skipped"])} video để Tèo tự đăng vì đã quá sát giờ hoặc đã đổi)' if batch['skipped'] else ''
            set_status(self.store, account_id, page_key, 'ok', problem or f'Đã hẹn {done} video lên Facebook{extra}.')
        self._log(account_id, f'Hẹn giờ Facebook: xong, đã hẹn {done}/{batch["total"]} video'+(' — '+problem if problem else '')+'.')
        close = getattr(self.owner, 'close_if_idle', None)
        if close:
            try:
                close(account_id)
            except Exception:
                pass

    def stop_page(self, account_id, page_key):
        """The owner turned it off: the video being sent finishes; nothing after it is sent."""
        if self.batch and (self.batch['account_id'], self.batch['page_key']) == (account_id, page_key):
            self.batch['queue'] = []

    def _numbers(self):
        """NUMBERS_SECONDS after a scheduled post's time, read the account's numbers (as after Tèo's own posts)."""
        now = time.time()
        due = [(ident, item) for ident, item in load(self.store)['rows'].items()
               if not item.get('numbers') and float(item['at'])+NUMBERS_SECONDS <= now]
        if not due:
            return

        def change(data):
            for ident, _ in due:
                if ident in data['rows']:
                    data['rows'][ident]['numbers'] = True
        _change(self.store, change)
        hook = getattr(self.owner, 'numbers_after_post', None)
        seen = set()
        for _, item in sorted(due, key=lambda pair: pair[1]['at']):
            pair = (item.get('account_id'), item.get('page_key'))
            if hook and pair not in seen and float(item['at']) > now-2*86400:
                seen.add(pair)
                try:
                    hook(pair[0], pair[1], 'đã tới giờ đăng theo lịch Facebook', 0)
                except Exception:
                    pass
