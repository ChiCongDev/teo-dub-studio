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
again.

Looking again on Facebook (owner 08/12/2026)
--------------------------------------------
A composer that closed is not proof: on 08/12, 2 of 6 posts were not in Facebook's list. So once a block is sent, Tèo reads the Page's
own Scheduled list (facebook_schedule_check, read only). A row's `check` says what came of it:
- none or 'doubt': not looked at yet, or not seen the first time (looked at again RECHECK_SECONDS later);
- 'seen': Facebook has it. Only now the label says "Đã hẹn trên Facebook", and after its time "Đã đăng (lịch Facebook)";
- 'missing': not there twice. The owner is told at once, and Tèo schedules it again, once (below);
- 'posted': missing there because Facebook posted it at once. Nothing is sent again;
- 'unread': the list could not be read CHECK_TRIES times. The owner is told to look;
- 'lost': Facebook had it ('seen'), or it could not be told ('unread'), and later it is not there twice. The owner may have deleted it, so
  it is only reported, with a button "Hẹn lại" (then as for a missing one).

Scheduling a missing post again (owner 08/12/2026)
--------------------------------------------------
Tèo looks a third time right before (a row's `resend` is 'look'): still not in the Scheduled list, and not among the published posts either.
Then its row is replaced by a fresh one at the same time (page_schedule_new_attempt.resend, `resent_to`), which goes to Facebook like any
other, or is posted by Tèo itself when the time is too close for Facebook. Only once per video: if that one is missing too, or the third
look cannot tell ('no'), the owner is told how to post it by hand. The risk the owner accepted: a post that Facebook shows very late.

After every post (owner 08/12/2026)
-----------------------------------
A few minutes after every post of any Page, Tèo's or Facebook's, one visit looks for that post on the Page (page_post_look) and for the
posts Facebook still holds for it. One visit per Page covers whatever is to be looked for there.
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
# 08/12/2026: looking at Facebook's own Scheduled list.
CHECK_WAIT_SECONDS = 45  # A post just sent is looked for this much later.
CHECK_LOOK_SECONDS = 15  # How often Tèo sees whether something is to be looked for.
CHECK_START_SECONDS = 60  # … and not in the first minute after Tèo opened.
CHECK_LEAD_SECONDS = 600  # A post this close to its time may already be leaving the list: no longer looked for.
CHECK_EARLY_SECONDS = 1800  # While a block is still being sent, only a post this close to its time is looked for (between two videos).
RECHECK_SECONDS = 180  # Not seen the first time: looked for once more.
CHECK_RETRY_SECONDS = 300  # The list could not be read.
CHECK_TRIES = 3
CHECK_LIMIT_SECONDS = 600  # Chrome has not answered for this long: counts as not read.
RESEND_WAIT_SECONDS = 600  # Between "missing" and the third look, when the post's time leaves room: Facebook may only be slow.
RESEND_SPARE_SECONDS = 900  # That much is kept for sending it before Facebook's own limit.
PROOF_LISTED = 8  # How many older posts of the Page the third look may recognize the published list by.
# Rows at these times are already on Facebook or being sent. Facebook's own rows are added from the file.
TAKEN_STATES = frozenset({'preparing', 'submitting', 'verifying', 'submitted', 'published'})
WAITING_LABEL = 'Đã hẹn trên Facebook'
POSTED_LABEL = 'Đã đăng (lịch Facebook)'
CLICKED_LABEL = 'Đã bấm hẹn — chờ kiểm tra trên Facebook'
UNREAD_LABEL = 'Đã bấm hẹn — chưa kiểm tra được trên Facebook'
PASSED_LABEL = 'Đã qua giờ hẹn Facebook — chưa kiểm tra'
MISSING_LABEL = '⚠ Facebook CHƯA có bài này'
LOST_LABEL = '⚠ Facebook KHÔNG CÒN bài này'
SHOWN_POSTS = 15  # How many posts one message window lists: it must fit on the screen.
AGAIN_NOTE = 'Tèo đang tự hẹn lại'
SEND_AGAIN = ('chọn video → "Xóa video" → "Thêm bài đăng…" → chọn lại video đó → "Tạo lượt đăng mới…" → chọn giờ → bật lịch')
PENDING_CHECKS = frozenset({'', 'doubt'})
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
    _CACHE.pop(str(path(store)), None)  # 08/12/2026: two saves of one size in one clock tick looked like one; the second was not read.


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
    again = {item.get('resent_to') for item in load(store)['rows'].values()}  # A missing post's second send keeps its own time.
    candidates = sorted((row for row in rows if row['state'] == 'armed' and _untouched(row) and row['id'] not in again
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
    """One "Lên lịch" click and Facebook closed the composer. Whether Facebook really has it is looked up a little later."""
    def change(data):
        data['rows'][row['id']] = dict(account_id=row['account_id'], page_key=row['page_key'], at=float(at),
                                       label=str(row['source'].get('label', ''))[:200], sent_at=_iso(), numbers=False,
                                       check='', check_after=time.time()+CHECK_WAIT_SECONDS)
    _change(store, change)


def _moment(at):
    return datetime.fromtimestamp(float(at), LOCAL_TIME).strftime('%H:%M %d/%m')


def check_of(item):
    """'' (not looked at yet), 'doubt', 'seen', 'missing', 'posted', 'unread' or 'lost'."""
    value = item.get('check')
    return value if value in {'doubt', 'seen', 'missing', 'posted', 'unread', 'lost'} else ''


def clicked_message(at):
    return (f'Đã bấm Lên lịch trên Facebook — đăng lúc {display_time(at)} (UTC+7). Gửi xong đợt, Tèo vào Facebook kiểm tra lại '
            'xem bài có thật chưa.')


def missing_message(at, again=False):
    return (f'{MISSING_LABEL}: Tèo đã bấm Lên lịch (giờ {display_time(at)}, UTC+7) nhưng không thấy bài trong mục Nội dung đã lên lịch. '
            + (f'{AGAIN_NOTE}; đừng tự đăng lại kẻo trùng.' if again else f'Muốn đăng: {SEND_AGAIN}.'))


def lost_message(at):
    return (f'{LOST_LABEL} (giờ {display_time(at)}, UTC+7): không còn trong mục Nội dung đã lên lịch. '
            f'Nếu anh tự xóa hoặc sửa trên Facebook thì bỏ qua. Muốn đăng: {SEND_AGAIN}.')


def sent_message(at):
    return (f'{WAITING_LABEL} — đăng lúc {display_time(at)} (UTC+7). Facebook tự đăng kể cả khi máy tắt. '
            'Muốn đổi hoặc hủy: vào Facebook → Nội dung đã lên lịch (xóa trong Tèo không xóa trên Facebook).')


def held(store, row):
    """The Facebook time of this schedule, or None when it is not one Facebook holds (or it is known to be missing there)."""
    item = _sent(store, row)
    return None if item is None or check_of(item) in {'missing', 'posted', 'lost'} else float(item['at'])


def _sent(store, row):
    item = load(store)['rows'].get(row.get('id', ''))
    return item if item and row.get('state') == 'submitted' else None


def label(store, row, now=None):
    """The table's label of a schedule sent to Facebook's own schedule, or None."""
    item = _sent(store, row)
    if item is None:
        return None
    now = time.time() if now is None else now
    at, check = float(item['at']), check_of(item)
    if check == 'missing':
        return f'{MISSING_LABEL} (hẹn {_moment(at)})'+(f' — {AGAIN_NOTE}' if item.get('resend') == 'look' and now < at else '')
    if check == 'lost':
        return f'{LOST_LABEL} (hẹn {_moment(at)})'
    if check == 'posted':
        return POSTED_LABEL
    if check == 'seen':
        return f'{WAITING_LABEL} — đăng lúc {_moment(at)}' if now < at else POSTED_LABEL
    if now >= at:
        return PASSED_LABEL
    return f'{UNREAD_LABEL if check == "unread" else CLICKED_LABEL} (đăng lúc {_moment(at)})'


def count_as(text):
    """Which count of 'Đăng hôm nay' a label above belongs to: 0 = ✔, 1 = ✘, 2 = ⏳; None when it is not one of them."""
    text = text or ''
    if text.startswith((MISSING_LABEL, LOST_LABEL)):
        return 1
    if text.startswith((WAITING_LABEL, CLICKED_LABEL, UNREAD_LABEL)):
        return 2
    return 0 if text in (POSTED_LABEL, PASSED_LABEL) else None


def explain(store, row):
    """What the Page's schedule window says under a schedule sent to Facebook's own schedule; '' for any other."""
    item = _sent(store, row)
    if item is None:
        return ''
    check = check_of(item)
    if check == 'missing':
        if item.get('resend') == 'look':
            return '⚠ Facebook không có bài này. '+AGAIN_NOTE+' đúng giờ cũ; đừng tự đăng lại kẻo trùng.'
        return '⚠ Facebook không có bài này nên sẽ KHÔNG tự đăng. Muốn đăng: '+SEND_AGAIN+'.'
    if check == 'lost':
        return ('⚠ Facebook không còn bài này nên sẽ KHÔNG tự đăng. Nếu anh tự xóa hoặc sửa trên Facebook thì bỏ qua. '
                'Muốn đăng: '+SEND_AGAIN+'.')
    if check == 'posted':
        return 'Thấy bài này trong mục Đã đăng của Page (Facebook đăng luôn, không chờ tới giờ hẹn); Tèo không gửi lại.'
    change = 'Muốn đổi hoặc hủy, vào Facebook → Nội dung đã lên lịch; xóa trong Tèo không xóa trên Facebook.'
    if check == 'seen':
        return 'Đã hẹn trên Facebook: Facebook tự đăng đúng giờ, kể cả khi máy tắt. '+change
    if check == 'unread':
        return ('Tèo đã bấm Lên lịch nhưng chưa vào Facebook kiểm tra được; xem trong Facebook → Nội dung đã lên lịch có bài này chưa. '
                +change)
    return 'Tèo đã bấm Lên lịch và chưa kiểm tra lại trên Facebook. '+change


def clash(store, row):
    """The Facebook time (same Page, same minute) this schedule would post on top of, or None. Its own entry does not count."""
    for ident, item in load(store)['rows'].items():
        if check_of(item) in {'missing', 'posted', 'lost'}:  # 08/12/2026: Facebook does not hold it: that minute may be used.
            continue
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
    """One line for the owner: on/off, the block, the days left, what comes next, and whether Facebook has every post."""
    now = time.time() if now is None else now
    return _block_note(store, account_id, page_key, now)+_check_note(store, account_id, page_key, now)


def _check_note(store, account_id, page_key, now):
    """' · ✔ Facebook có đủ 6 bài', ' · ⚠ Facebook đang thiếu 2 bài' …, for the posts whose time has not come."""
    counts, again = {}, 0
    for ident, item in load(store)['rows'].items():
        if (item.get('account_id'), item.get('page_key')) != (account_id, page_key) or float(item['at']) <= now:
            continue
        try:
            if check_of(item) != 'seen' and store.get(ident)['state'] != 'submitted':
                continue  # Removed from Tèo since.
        except (OSError, ValueError, KeyError):
            continue
        counts[check_of(item)] = counts.get(check_of(item), 0)+1
        again += check_of(item) == 'missing' and item.get('resend') == 'look'
    short = counts.get('missing', 0)+counts.get('lost', 0)
    if short:
        return f' · ⚠ Facebook đang thiếu {short} bài'+(f' ({AGAIN_NOTE})' if again == short else '')
    if counts.get('unread'):
        return f' · ⚠ chưa kiểm tra được {counts["unread"]} bài trên Facebook'
    if counts.get('') or counts.get('doubt'):
        return f' · đang chờ kiểm tra {counts.get("", 0)+counts.get("doubt", 0)} bài trên Facebook'
    from teodub.page_post_look import list_given_up
    return (f' · ✔ Facebook có đủ {counts["seen"]} bài'+(' (lần xem gần nhất chưa đọc được)' if list_given_up(store, account_id, page_key) else '')
            if counts.get('seen') else '')


def _block_note(store, account_id, page_key, now):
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
        self.started = None  # The first tick.
        self.checks_looked = 0
        self.checking = {}  # {account: the look at Facebook's Scheduled list its Chrome is doing}
        self.reminded = False  # What the owner has not been told yet, from the Tèo before this one, was shown again.
        self.resends = []  # Missing posts whose fresh rows wait to be sent to Facebook. In memory: lost = Tèo posts them at their time.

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
        if self.started is None:
            self.started = clock
        if clock-self.started >= CHECK_START_SECONDS and clock-self.checks_looked >= CHECK_LOOK_SECONDS:
            self.checks_looked = clock
            self._checks(clock)
        if not self.batch and self.resends:
            item = self.resends.pop(0)
            self.batch = dict(item, current=None, done=[], skipped=[], next_at=0.0, total=len(item['queue']), resend=True)
        if not self.batch:
            self._look(clock)

    def _account_busy(self, account_id):
        controller = self.controller
        if account_id in self.checking:
            return True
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
                if not batch.get('resend'):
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
        if batch.get('resend'):  # 08/12/2026: the Page's own blocks go on as they were.
            if failed or done < batch['total']:
                self._tell('Hẹn giờ đăng trên Facebook — chưa hẹn lại được', f'{self._page_name(account_id, page_key)}: Tèo tự hẹn lại bài '
                           f'thiếu được {done}/{batch["total"]}. {problem or "Đã quá sát giờ để hẹn trên Facebook."} Bài chưa bấm Lên lịch thì '
                           'Tèo tự đăng đúng giờ, giữ Tèo mở; bài ghi "Cần kiểm tra" thì xem trên Facebook.')
        elif failed:
            left = batch['total']-done
            text = (f'{problem} Đã hẹn được {done}/{batch["total"]} video. {left} video còn lại vẫn để Tèo tự đăng như cũ; '
                    'Tèo không tự thử lại — xem lịch đó, rồi bấm lại "Hẹn giờ đăng trên Facebook…" khi muốn hẹn tiếp.')
            set_status(self.store, account_id, page_key, 'error', text, retry_at=time.time()+365*86400)
            self._tell('Hẹn giờ đăng trên Facebook — đã dừng', self._page_name(account_id, page_key)+': '+text)
        else:
            extra = f' ({len(batch["skipped"])} video để Tèo tự đăng vì đã quá sát giờ hoặc đã đổi)' if batch['skipped'] else ''
            set_status(self.store, account_id, page_key, 'ok', problem or f'Đã hẹn {done} video lên Facebook{extra}.')
        self._log(account_id, f'Hẹn giờ Facebook: xong, đã bấm hẹn {done}/{batch["total"]} video'+(' — '+problem if problem else '')+'.')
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

    # ---- is every post really on Facebook? (owner 08/12/2026) ----

    def _pending(self, now):
        """[(id, row of the file, schedule)] of the posts still to look for, nearest first."""
        found = []
        for ident, item in load(self.store)['rows'].items():
            if check_of(item) not in PENDING_CHECKS or float(item['at']) <= now:
                continue
            try:
                row = self.store.get(ident)
            except (OSError, ValueError, KeyError):
                continue
            if row['state'] == 'submitted':
                found.append((ident, item, row))
        return sorted(found, key=lambda part: float(part[1]['at']))

    def check_waiting(self, account_id):
        """A look is running, or comes in the next minutes: the Chrome Tèo opened stays open for it."""
        if account_id in self.checking or any(item['account_id'] == account_id for item in self.resends) or (
                self.batch and self.batch.get('resend') and self.batch['account_id'] == account_id):
            return True
        from teodub import page_post_look as looks
        now = time.time()
        soon = now+RECHECK_SECONDS+60
        return (any(item.get('account_id') == account_id and float(item['at']) > now+CHECK_LEAD_SECONDS
                    and float(item.get('check_after') or 0) <= soon for _, item, _ in self._pending(now))
                or any(item.get('account_id') == account_id and float(item.get('resend_after') or 0) <= soon
                       for _, item, _ in self._to_resend(now))
                or looks.soon(self.store, account_id, now, soon-now))

    def look_now(self, account_id):
        """The account's numbers are about to be read after a post: the look for that post goes first, in the same Chrome."""
        if not self._closing():
            self._checks(self.last or time.monotonic(), only=account_id)

    def _checks(self, clock, only=None):
        """Visit Facebook where something is to be looked for. only: just this account (its numbers are about to be read)."""
        from teodub import page_post_look as looks
        for account_id, job in list(self.checking.items()):
            if clock-job['since'] >= CHECK_LIMIT_SECONDS:
                self.checked(account_id, dict(ok=False, message='Chrome không trả lời'))
        if not self.reminded:
            self.reminded = True
            self._show_lost()
            self._show_absent()
        now = time.time()
        pages, late, again = {}, [], {}
        for part in self._to_resend(now):
            ident, item, _ = part
            if float(item.get('resend_after') or 0) <= now and not any(ident in job['again'] for job in self.checking.values()):
                pair = (item.get('account_id'), item.get('page_key'))
                pages.setdefault(pair, []).append(part)
                again.setdefault(pair, []).append(part)
        for part in self._pending(now):
            _, item, _ = part
            if any(part[0] in job['ids'] for job in self.checking.values()):
                continue
            if float(item['at']) <= now+CHECK_LEAD_SECONDS:
                late.append(part)
            elif float(item.get('check_after') or 0) <= now:
                pages.setdefault((item.get('account_id'), item.get('page_key')), []).append(part)
        if late:
            self._too_late(late)
        out = looks.due(self.store, now, alone=only is None)  # The posts that went out.
        for pair in out:
            pages.setdefault(pair, [])
        hook = getattr(self.owner, 'check_facebook_schedule', None)
        for (account_id, page_key), parts in pages.items():
            if hook is None or only not in (None, account_id) or self._account_busy(account_id):
                continue
            if not parts and only is None and self.checking:
                continue  # Looks after posts go one account after another (a week's posts at the first start: not every Chrome at once).
            if self.batch and self.batch['account_id'] == account_id and (
                    self.batch['current'] or not parts or min(float(item['at']) for _, item, _ in parts) > now+CHECK_EARLY_SECONDS):
                continue  # After the block; before that only a post whose time is near.
            posts = out.get((account_id, page_key), [])
            wanted, missing, kept = self._wanted(account_id, page_key, now)
            posted, known = looks.question(self.store, account_id, page_key, posts, now)
            if not wanted and not posted:  # Nothing to see there: a receipt says it, and Facebook holds no post of Tèo's.
                looks.record(self.store, posts, None, now)
                looks.list_read(self.store, account_id, page_key)
                continue
            asked = again.get((account_id, page_key), [])
            retry = [part[0] for part in asked]
            ids = [part[0] for part in parts if part[0] not in retry]
            extra = dict(again=retry, proof=self._proof(account_id, page_key, asked)) if retry else {}
            if posted:
                listed = {post['id'] for post in known}
                extra.update(posted=posted, proof=known+[post for post in extra.get('proof', []) if post['id'] not in listed])
            answer = hook(account_id, page_key, wanted, **extra)
            job = dict(page_key=page_key, ids=ids, missing=missing, kept=kept, again=retry, posts=posts, listed=bool(wanted), since=clock)
            if answer == 'queued':
                self.checking[account_id] = job
                page = self._page_name(account_id, page_key)
                if parts:
                    self._log(account_id, f'Hẹn giờ Facebook: vào Facebook kiểm tra {len(parts)} bài của {page}'
                              + (f' ({len(retry)} bài thiếu, xem lại lần cuối trước khi tự hẹn lại).' if retry else '.'))
                if posts or not parts:
                    self._log(account_id, f'Kiểm tra sau khi đăng: vào Facebook xem {page}: {len(posts)} bài vừa đăng, {len(kept)} bài đã hẹn.')
            elif answer == 'failed':
                self.checking[account_id] = job
                self.checked(account_id, dict(ok=False, message='chưa mở được Chrome của tài khoản'))

    def _to_resend(self, now):
        """[(id, row of the file, schedule)] of the missing posts Tèo may still schedule again, nearest first. A post whose time came too
        close for another look is given back to the owner here."""
        found, late = [], []
        for ident, item in load(self.store)['rows'].items():
            if check_of(item) != 'missing' or item.get('resend') in {'no', 'sent'} or float(item['at']) <= now:
                continue
            try:
                row = self.store.get(ident)
                if row['state'] != 'submitted':
                    continue  # The owner removed it.
                if item.get('resend') != 'look':  # Missing since before this version.
                    self._set(ident, resend=self._may_resend(ident, item, now))
                    if load(self.store)['rows'][ident]['resend'] != 'look':
                        continue
            except (OSError, ValueError, KeyError):
                continue
            (found if float(item['at']) > now+CHECK_LEAD_SECONDS else late).append((ident, item, row))
        pages = {}
        for ident, item, _ in late:
            if not any(ident in job['again'] for job in self.checking.values()):
                pages.setdefault((item.get('account_id'), item.get('page_key')), []).append(ident)
        for (account_id, page_key), ids in pages.items():
            self._give_up(account_id, page_key, ids, 'đã sát giờ đăng, không kịp tự hẹn lại')
        return sorted(found, key=lambda part: float(part[1]['at']))

    def _may_resend(self, ident, item, now):
        """'look' when Tèo may schedule this missing post again (once, with time left for the third look), else 'no'."""
        return 'look' if float(item['at']) > now+CHECK_LEAD_SECONDS and not self.store.resent(ident) else 'no'

    def _set(self, ident, **values):
        def change(data):
            if ident in data['rows']:
                data['rows'][ident].update(values)
        _change(self.store, change)

    def _proof(self, account_id, page_key, parts):
        """Posts of the Page that went out before `parts` were sent: when the published list shows them, it reaches far enough back."""
        from teodub.facebook_schedule_check import key_of
        try:
            sent = min(datetime.fromisoformat(item['sent_at']).timestamp() for _, item, _ in parts)
        except (KeyError, TypeError, ValueError):
            return []
        data = load(self.store)['rows']
        older = []
        for row in self.store.list(account_id, page_key):
            item = data.get(row['id'])
            when = float(item['at']) if item else float(row['due_at'])
            if (row['state'] in {'submitted', 'published'} and sent-14*86400 < when < sent-600 and key_of(row['body'])
                    and (item is None or check_of(item) not in {'missing', 'lost'})):
                older.append((when, dict(id=row['id'], body=row['body'], until=when)))
        return [post for _, post in sorted(older, key=lambda pair: -pair[0])[:PROOF_LISTED]]

    def _wanted(self, account_id, page_key, now):
        """What the list is searched for: every post of the Page still to come (two may share a caption). Then the ids of those known as
        missing, and of those that are not looked for themselves but should still be there."""
        wanted, missing, kept = [], [], []
        for ident, item in load(self.store)['rows'].items():
            if (item.get('account_id'), item.get('page_key')) != (account_id, page_key) or float(item['at']) <= now+CHECK_LEAD_SECONDS:
                continue
            try:
                row = self.store.get(ident)
            except (OSError, ValueError, KeyError):
                continue
            if row['state'] == 'submitted':
                try:
                    sent = datetime.fromisoformat(item['sent_at']).timestamp()
                except (KeyError, TypeError, ValueError):
                    sent = 0
                wanted.append(dict(id=ident, body=row['body'], at=float(item['at']), since=sent))
                if check_of(item) in {'missing', 'lost'}:
                    missing.append(ident)
                elif check_of(item) in {'seen', 'unread'}:
                    kept.append(ident)
        return wanted, missing, kept

    def _too_late(self, parts):
        """Their time is near: no look can tell any more. Not seen at the one look = missing (lost, when it was seen before); never looked
        at = not checked."""
        missing = {ident for ident, item, _ in parts if item.get('misses') and not item.get('was_seen')}
        lost = {ident for ident, item, _ in parts if item.get('misses') and item.get('was_seen')}

        def change(data):
            for ident, _, _ in parts:
                if ident in data['rows']:
                    data['rows'][ident].update(dict(check='missing') if ident in missing else dict(check='lost', resend='no', told=False)
                                               if ident in lost else dict(check='unread'))
        _change(self.store, change)
        pages = {}
        for ident, item, _ in parts:
            pages.setdefault((item.get('account_id'), item.get('page_key')), []).append(ident)
        for (account_id, page_key), ids in pages.items():
            gone, left = [ident for ident in ids if ident in missing], [ident for ident in ids if ident in lost]
            if gone:
                self._report_missing(account_id, page_key, gone)
            if left:
                self._report_lost(account_id, page_key, left)
            if len(gone)+len(left) < len(ids):
                self._log(account_id, f'Hẹn giờ Facebook: {len(ids)-len(gone)-len(left)} bài của {self._page_name(account_id, page_key)} '
                                      'đã sát giờ đăng, không kịp kiểm tra trên Facebook.')
            close = getattr(self.owner, 'close_if_idle', None)
            if close:
                try:
                    close(account_id)
                except Exception:
                    pass

    def checked(self, account_id, value):
        """The answer of the account's Chrome (facebook_schedule_check.check), or why there is none."""
        job = self.checking.pop(account_id, None)
        if job is None:
            return
        now, page_key = time.time(), job['page_key']
        value = value if isinstance(value, dict) else {}
        answered = value.get('ok') is True and value.get('page_key') == page_key
        ok = answered and not value.get('problem')  # The Scheduled list was read (the published one may be read without it).
        seen, other = set(value.get('seen') or ()), dict(value.get('other') or {})
        absent, unclear = set(value.get('missing') or ()), set(value.get('unclear') or ())
        found, again, gone, unread, lost, moved = [], [], [], [], [], []

        def change(data):
            for ident in job['kept']:  # 08/12/2026: the posts Facebook should still have.
                item = data['rows'].get(ident)
                if item is None or not ok or check_of(item) not in {'seen', 'unread'}:
                    continue
                if ident in seen or ident in other:
                    if check_of(item) == 'unread':
                        found.append(ident)
                    elif other.get(ident, '') not in ('', item.get('shown_at')):
                        moved.append(ident)
                    item.update(check='seen', checked_at=_iso(), shown_at=other.get(ident, ''), tries=0, misses=0)
                elif ident in absent:  # Also one that could not be told: the owner was asked to look, and may have changed it.
                    item.update(check='doubt', was_seen=True, misses=1, tries=0, check_after=now+RECHECK_SECONDS)
                    again.append(ident)
            for ident in job['ids']+job['missing']:
                item = data['rows'].get(ident)
                if item is None:
                    continue
                if ok and (ident in seen or ident in other):
                    item.update(check='seen', checked_at=_iso(), shown_at=other.get(ident, ''), tries=0, misses=0, resend='', was_seen=False)
                    found.append(ident)
                elif ident in job['missing']:
                    continue
                elif ok and ident in absent:
                    item.update(misses=int(item.get('misses') or 0)+1, tries=0, checked_at=_iso())
                    if item['misses'] >= 2 and item.get('was_seen'):  # Facebook had it: perhaps the owner deleted it.
                        item.update(check='lost', resend='no', told=False)
                        lost.append(ident)
                    elif item['misses'] >= 2:
                        item.update(check='missing', resend=self._may_resend(ident, item, now), resend_after=now+min(
                            RESEND_WAIT_SECONDS, max(0, float(item['at'])-now-FACEBOOK_LEAD_SECONDS-RESEND_SPARE_SECONDS)))
                        gone.append(ident)
                    else:
                        item.update(check='doubt', check_after=now+RECHECK_SECONDS)
                        again.append(ident)
                elif ok and ident in unclear:
                    item['check'] = 'unread'
                    unread.append(ident)
                else:
                    item['tries'] = int(item.get('tries') or 0)+1
                    if item['tries'] >= CHECK_TRIES:
                        item['check'] = 'unread'
                        unread.append(ident)
                    else:
                        item['check_after'] = now+CHECK_RETRY_SECONDS
        _change(self.store, change)
        page, rows = self._page_name(account_id, page_key), load(self.store)['rows']
        for ident in found:
            self._message(ident, sent_message(rows[ident]['at']))
        late = [ident for ident in found if ident in job['again']]
        if late:
            self._log(account_id, f'Hẹn giờ Facebook: {page} — {len(late)} bài thiếu nay đã có trên Facebook; không hẹn lại.')
        problem = str(value.get('message') or value.get('problem') or 'không rõ lý do')[:300]
        if not ok and job['listed']:
            self._log(account_id, f'Hẹn giờ Facebook: chưa kiểm tra được bài của {page}: '+problem)
        elif ok and job['listed'] and (job['ids'] or job['kept']):
            looked = job['ids']+job['kept']
            count = len([ident for ident in looked if ident in seen or ident in other])
            shot = str(value.get('picture') or '') if absent or other else ''
            self._log(account_id, f'Hẹn giờ Facebook: {page} — Facebook có {count}/{len(looked)} bài vừa kiểm tra'
                      + (f'; {len(again)} bài chưa thấy, {RECHECK_SECONDS//60} phút nữa xem lại' if again else '')
                      + (f'; {len(gone)} bài THIẾU' if gone else '')+(f'; {len(lost)} bài KHÔNG CÒN' if lost else '')
                      + (f'. Ảnh chụp: {shot}' if shot else '.'))
        if gone:
            self._report_missing(account_id, page_key, gone)
        if lost:
            self._report_lost(account_id, page_key, lost)
        back = [ident for ident in found if ident in {item.get('resent_to') for item in rows.values()}]
        if back:
            self._tell('Hẹn giờ đăng trên Facebook — đã hẹn lại', f'{page}: Tèo đã tự hẹn lại bài thiếu, Facebook đã có:\n'+self._listed(back))
        again = [ident for ident in job['again'] if ident not in found]
        if again:
            self._third_look(account_id, page_key, again, value if ok else None, '' if ok else problem)
        wrong = [ident for ident in found if ident in other]+moved
        if wrong:
            self._tell('Hẹn giờ đăng trên Facebook — giờ khác', f'{page}: Facebook đang ghi giờ khác với Tèo:\n'+'\n'.join(
                f'  • {rows[ident].get("label") or "Video"}: Tèo hẹn {_moment(rows[ident]["at"])}, Facebook ghi {other[ident]}'
                for ident in wrong)+'\n\nXem lại ở Facebook → Nội dung đã lên lịch.')
        if unread:
            reason = str(value.get('message') or value.get('problem') or 'caption quá ngắn để nhận ra bài')[:200]
            self._tell('Hẹn giờ đăng trên Facebook — chưa kiểm tra được', f'{page}: Tèo chưa xem được trên Facebook ({reason}). '
                       'Anh vào Facebook → Nội dung đã lên lịch xem có đủ các bài này không:\n'+self._listed(unread))
        self._posts_looked_for(account_id, page_key, job, value if answered else {}, ok, problem)

    # ---- after every post (owner 08/12/2026) ----

    def _posts_looked_for(self, account_id, page_key, job, value, listed, problem):
        """The visit's other half: are the posts that just went out on the Page? value: Chrome's answer, {} when there is none."""
        from teodub import page_post_look as looks
        now, page = time.time(), self._page_name(account_id, page_key)
        answer = value.get('posted') if isinstance(value.get('posted'), dict) else {}
        result = looks.record(self.store, job['posts'], answer, now)
        for ident in answer.get('shown') or ():  # Called missing or lost before its time, and Facebook posted it after all.
            if check_of(load(self.store)['rows'].get(ident) or {}) in {'missing', 'lost'}:
                self._set(ident, check='posted', resend='no')
        if job['posts']:
            shot = str(value.get('picture') or '') if len(result['seen']) < len(job['posts']) else ''
            untold = result['retry']+result['unread']
            self._log(account_id, f'Kiểm tra sau khi đăng: {page} — thấy {len(result["seen"])}/{len(job["posts"])} bài vừa đăng trên Page'
                      + (f'; {len(result["doubt"])} bài chưa thấy, {looks.AGAIN_SECONDS//60} phút nữa xem lại' if result['doubt'] else '')
                      + (f'; {len(result["absent"])} bài KHÔNG thấy sau 2 lần xem' if result['absent'] else '')
                      + (f'; {len(result["retry"])} bài chưa xem được, {looks.RETRY_SECONDS//60} phút nữa thử lại' if result['retry'] else '')
                      + (f'; {len(result["unread"])} bài chưa kiểm tra được' if result['unread'] else '')
                      + (f' ({str(answer.get("problem") or (problem if not value else "không nhận ra chắc chắn"))[:200]})' if untold else '')
                      + (f'. Ảnh chụp: {shot}' if shot else '.'))
        if result['back']:
            self._log(account_id, f'Kiểm tra sau khi đăng: {page} — {len(result["back"])} bài trước đây chưa thấy nay đã có trên Page.')
        if result['absent']:
            self._show_absent()
        if listed or not job['listed']:
            looks.list_read(self.store, account_id, page_key)
        elif job['kept'] and not job['ids'] and not job['again'] and (value or not job['posts']):  # The others bring Tèo back by themselves.
            if looks.list_unread(self.store, account_id, page_key, now):
                self._log(account_id, f'Kiểm tra sau khi đăng: {page} — chưa kiểm tra được {len(job["kept"])} bài đã hẹn ({looks.TRIES} lần).')

    def _by_page(self, items):
        """The lines of a message: 'Page' and its posts under it. items: [(row of a file, words after the time)]."""
        pages = {}
        for item, words in sorted(items, key=lambda pair: float(pair[0].get('at') or 0)):
            pages.setdefault(self._page_name(item.get('account_id'), item.get('page_key')), []).append(
                f'  • {item.get("label") or "Video"} — {_moment(item["at"])}{words}')
        return '\n'.join(page+':\n'+'\n'.join(lines) for page, lines in pages.items())

    def _show_absent(self):
        """The posts not seen on their Page, all in one window, until the owner presses "Đã hiểu"."""
        from teodub import page_post_look as looks
        items, hook = looks.untold(self.store), getattr(self.owner, 'post_look_notice', None)
        if not items or hook is None:
            return
        text = (f'Tèo xem 2 lần (cách nhau {looks.AGAIN_SECONDS//60} phút) vẫn chưa thấy {len(items)} bài này trên Page'
                + (f' (dưới đây là {SHOWN_POSTS} bài mới nhất)' if len(items) > SHOWN_POSTS else '')+':\n\n'
                + self._by_page([(item, ' (còn nằm trong mục Nội dung đã lên lịch, đừng đăng lại)' if item.get('waiting') else '')
                                 for _, item in items[-SHOWN_POSTS:]])
                + f'\n\nTèo KHÔNG tự đăng lại vì dễ trùng. Anh mở Page xem giúp; nếu chưa có và muốn đăng lại: {SEND_AGAIN}.')
        ids = [ident for ident, _ in items]
        try:
            hook('Kiểm tra sau khi đăng — chưa thấy bài trên Page', text, lambda: looks.told(self.store, ids))
        except Exception:
            pass  # A message must never get in the way of the schedules.

    def _report_lost(self, account_id, page_key, ids):
        rows = load(self.store)['rows']
        for ident in ids:
            self._message(ident, lost_message(rows[ident]['at']))
        self._log(account_id, f'Hẹn giờ Facebook: {self._page_name(account_id, page_key)} — Facebook không còn {len(ids)} bài đã hẹn: '
                  + self._names(ids)+'.')
        self._show_lost()

    def _show_lost(self):
        """The posts Facebook no longer has, all in one window with the button "Hẹn lại", until the owner answers it."""
        now, items = time.time(), []
        for ident, item in load(self.store)['rows'].items():
            try:
                if (check_of(item) == 'lost' and not item.get('told') and float(item['at']) > now
                        and self.store.get(ident)['state'] == 'submitted'):
                    items.append((ident, item))
            except (OSError, ValueError, KeyError):
                continue
        hook = getattr(self.owner, 'facebook_lost_notice', None)
        if not items or hook is None:
            return
        items.sort(key=lambda pair: float(pair[1]['at']))
        items, more = items[:SHOWN_POSTS], len(items)-SHOWN_POSTS

        def change(data):
            for ident, _ in items:
                if ident in data['rows']:
                    data['rows'][ident]['told'] = True

        def told():
            _change(self.store, change)
            if more > 0:
                self._show_lost()  # The next ones.
        try:
            hook('Hẹn giờ đăng trên Facebook — bài đã hẹn không còn',
                 'Các bài này Tèo đã hẹn trên Facebook, nay không còn trong mục Nội dung đã lên lịch nên sẽ KHÔNG tự đăng'
                 + (f' (còn {more} bài nữa ở cửa sổ sau)' if more > 0 else '')+':',
                 [(ident, f'{self._page_name(item.get("account_id"), item.get("page_key"))} — {item.get("label") or "Video"} — {_moment(item["at"])}')
                  for ident, item in items],
                 'Nếu anh đã tự xóa hoặc sửa bài trên Facebook thì bấm "Bỏ qua".\nMuốn Tèo hẹn lại đúng giờ cũ thì bấm "Hẹn lại".',
                 self.resend_lost, told)
        except Exception:
            pass

    def resend_lost(self, ids):
        """The owner pressed "Hẹn lại" for posts Facebook no longer has. From here they are missing ones: Tèo looks once more, then schedules
        each again at its own time, once."""
        now, refused = time.time(), []
        for ident in ids:
            item = load(self.store)['rows'].get(ident)
            try:
                if item is None or check_of(item) != 'lost' or self.store.get(ident)['state'] != 'submitted':
                    continue  # Seen again, or removed, meanwhile.
            except (OSError, ValueError, KeyError):
                continue
            if self._may_resend(ident, item, now) != 'look':
                refused.append(ident)
                continue
            self._set(ident, check='missing', resend='look', resend_after=0, resend_tries=0, was_seen=False)
            self._message(ident, missing_message(item['at'], again=True))
        if refused:
            self._tell('Hẹn giờ đăng trên Facebook — chưa hẹn lại được', 'Tèo không hẹn lại được các bài này (đã hẹn lại một lần rồi, hoặc đã sát '
                       'giờ đăng):\n'+self._listed(refused)+'\n\nMuốn đăng: '+SEND_AGAIN+'.')
        self.checks_looked = 0  # Looked at on the next tick.

    def _third_look(self, account_id, page_key, ids, value, problem):
        """Before a missing post is scheduled again. `value`: Chrome's answer, or None when the list could not be read."""
        if self._closing():
            return  # Looked at again when Tèo is back.
        published = (value or {}).get('published')
        published = published if isinstance(published, dict) else {}
        absent = set((value or {}).get('missing') or ())
        posted = [ident for ident in ids if ident in set(published.get('found') or ())]
        sure = [ident for ident in ids if ident not in posted and ident in absent and ident in set(published.get('absent') or ())]
        rows = load(self.store)['rows']
        for ident in posted:
            self._set(ident, check='posted', resend='no', checked_at=_iso())
            self._message(ident, 'Thấy bài này trong mục Đã đăng của Page; Tèo không gửi lại.')
        if posted:
            self._tell('Hẹn giờ đăng trên Facebook — bài đã đăng sớm', f'{self._page_name(account_id, page_key)}: Facebook đã đăng luôn, '
                       'không chờ tới giờ hẹn:\n'+self._listed(posted)+'\n\nTèo không gửi lại.')
            self._log(account_id, f'Hẹn giờ Facebook: {len(posted)} bài thiếu đã nằm trong mục Đã đăng; không hẹn lại.')
        if sure:
            self._send_again(account_id, page_key, sure)
        given_up = []
        for ident in ids:
            if ident in posted or ident in sure:
                continue
            tries = int(rows[ident].get('resend_tries') or 0)+1
            if tries >= CHECK_TRIES:
                given_up.append(ident)
            else:
                self._set(ident, resend_tries=tries, resend_after=time.time()+CHECK_RETRY_SECONDS)
        if value is not None and len(posted)+len(sure) < len(ids):
            self._log(account_id, 'Hẹn giờ Facebook: chưa chắc bài thiếu đã đăng hay chưa (không đọc đủ mục Đã đăng), chưa hẹn lại.')
        if given_up:
            self._give_up(account_id, page_key, given_up, 'không đọc đủ danh sách trên Facebook để chắc là không trùng'
                          + (f' ({problem[:150]})' if problem else ''))

    def _give_up(self, account_id, page_key, ids, why):
        """Tèo does not schedule these again: the owner is told how to."""
        for ident in ids:
            self._set(ident, resend='no')
        self._report_missing(account_id, page_key, ids, why)

    def _send_again(self, account_id, page_key, ids):
        """Three looks, not there: each gets its one fresh row, at the same time. Facebook takes it from here, or Tèo itself."""
        rows, now = load(self.store)['rows'], time.time()
        enabled = entry(self.store, account_id, page_key).get('enabled')
        queue, own, failed, reasons = [], [], [], []
        for ident in sorted(ids, key=lambda ident: rows[ident]['at']):
            at = float(rows[ident]['at'])
            try:
                fresh = self.controller.send_missing_again(ident, at, 'Facebook không có bài sau 3 lần xem')
            except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                failed.append(ident)
                reasons.append(str(exc))
                continue
            self._set(ident, resend='sent', resent_to=fresh)
            if enabled and at >= now+FACEBOOK_LEAD_SECONDS+GAP_SECONDS:
                queue.append((fresh, at))
                self._message_armed(fresh, f'Facebook thiếu bài này; Tèo sẽ hẹn lại lúc {display_time(at)} (UTC+7).')
            else:
                own.append(ident)
                self._message_armed(fresh, f'Facebook thiếu bài này và không hẹn được nữa; Tèo tự đăng lúc {display_time(at)} (UTC+7). Giữ Tèo mở.')
        page = self._page_name(account_id, page_key)
        if queue:
            self.resends.append(dict(account_id=account_id, page_key=page_key, queue=queue))
            self._log(account_id, f'Hẹn giờ Facebook: {page} — tự hẹn lại {len(queue)} bài thiếu.')
        if own:
            self._tell('Hẹn giờ đăng trên Facebook — Tèo tự đăng', f'{page}: Facebook thiếu các bài này và không hẹn lại được nữa, nên Tèo tự đăng '
                       'đúng giờ. Giữ Tèo mở:\n'+self._listed(own))
            self._log(account_id, f'Hẹn giờ Facebook: {page} — {len(own)} bài thiếu để Tèo tự đăng đúng giờ.')
        if failed:
            self._give_up(account_id, page_key, failed, reasons[0])

    def _message_armed(self, ident, text):
        try:
            self.store.update(ident, expected={'armed'}, message=text)
        except (OSError, ValueError):
            pass

    def _listed(self, ids):
        rows = load(self.store)['rows']
        return '\n'.join(f'  • {rows[ident].get("label") or "Video"} — {_moment(rows[ident]["at"])}'
                         for ident in sorted(ids, key=lambda ident: rows[ident]['at']))

    def _message(self, ident, text):
        try:
            self.store.update(ident, expected={'submitted'}, message=text)
        except (OSError, ValueError):
            pass  # Removed meanwhile.

    def _report_missing(self, account_id, page_key, ids, why=''):
        """Told to the owner: the ones Tèo schedules again (nothing to do), or how to post them by hand."""
        rows = load(self.store)['rows']
        auto = [ident for ident in ids if rows[ident].get('resend') == 'look']
        hand = [ident for ident in ids if ident not in auto]
        twice = [ident for ident in hand if ident in {item.get('resent_to') for item in rows.values()}]
        text = f'{self._page_name(account_id, page_key)}: Facebook đang THIẾU {len(ids)} bài (Tèo đã bấm hẹn nhưng Facebook không có):\n'
        text += self._listed(ids)
        for ident in ids:
            self._message(ident, missing_message(rows[ident]['at'], again=ident in auto))
        if auto:
            text += ('\n\n'+('' if not hand else self._names(auto)+': ')+'Tèo sẽ xem Facebook lần nữa rồi TỰ HẸN LẠI đúng giờ cũ. '
                     'Đừng tự đăng lại các bài này kẻo trùng.')
        if hand:
            text += ('\n\n'+('' if not auto else self._names(hand)+': ')+'Các bài này sẽ không tự đăng'
                     + (' (Tèo đã tự hẹn lại một lần mà vẫn thiếu)' if twice else f' ({why})' if why else '')+'.\nMuốn đăng: '+SEND_AGAIN+'.')
        self._tell('Hẹn giờ đăng trên Facebook — thiếu bài', text)
        self._log(account_id, 'Hẹn giờ Facebook: '+' '.join(text.split()))

    def _names(self, ids):
        rows = load(self.store)['rows']
        return ', '.join(str(rows[ident].get('label') or 'Video') for ident in ids)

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
