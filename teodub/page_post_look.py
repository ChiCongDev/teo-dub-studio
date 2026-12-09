"""Owner 08/12/2026 ("tôi muốn sau mỗi lần đăng bài là nó kiểm tra 1 lần"): after every post Tèo looks on Facebook once.

What happens
------------
LOOK_SECONDS after a post went out, whoever put it out (Tèo, or Facebook from its own schedule), Tèo visits that Page in the account's
Chrome, together with the numbers read. It only reads:
1. Is the post on the Page (the Page's list of published posts)?
2. Does Facebook still have every post Tèo scheduled there for that Page?

page_schedule_facebook runs the visits and does part 2 (facebook_schedule_check reads the two lists). This module is part 1: which posts are
looked for, what came of it, and what the tables say about them.

What is kept
------------
page-publishing/post-checks.json, written atomically:
- rows: {schedule id: what came of its look}. Its `state` is one of:
  '' not told yet (the list could not be read); 'doubt' not there once, looked for again AGAIN_SECONDS later;
  'seen' it is there; 'absent' not there twice: the owner is told, and nothing is posted again; 'unread' could not be told TRIES times.
- lists: {page: ...}: part 2 could not be read there, and when it is tried again.

A post without a row has not been looked for. So a Tèo that was closed catches up by itself, and the first Tèo with this feature looks for
the posts of the last DAYS days.

'seen' is not a receipt: the schedule keeps its state, and nothing in the schedule database changes."""
from datetime import datetime
import json
from pathlib import Path
import threading

from teodub.common import atomic_json

FILE_NAME = 'post-checks.json'
DAYS = 7  # Posts older than this are no longer looked for.
LOOK_SECONDS = 180  # How long after a post went out: when the account's numbers are read too.
ALONE_SECONDS = 90  # … which takes the look along. This much later it goes by itself.
AGAIN_SECONDS = 900  # Not there: looked for once more.
RETRY_SECONDS = 300  # Could not be told: tried again …
TRIES = 3  # … this many times in all.
KNOWN_DAYS = 14  # The published list is recognized by posts this much older than the ones looked for, …
KNOWN_LISTED = 8  # … the last of them, …
KNOWN_MORE = 30  # … and by the newer ones.
SENT_STATES = frozenset({'submitted', 'published'})
CLICKED_EVENTS = frozenset({'submitting', 'processing', 'published'})  # From 'submitting' on, Publish was (or may have been) clicked.
OPEN_STATES = frozenset({'', 'doubt'})
SEEN_LABEL = 'Đã đăng — đã thấy trên Page'
ABSENT_LABEL = '⚠ Chưa thấy trên Page'
UNREAD_LABEL = 'Đã gửi — chưa kiểm tra được'
UNREAD_FACEBOOK_LABEL = 'Đã qua giờ hẹn Facebook — chưa kiểm tra được'
_LOCK = threading.RLock()
_CACHE = {}
_NOT_SENT = set()  # Schedules that stopped before any click: their events need not be read at every look.


def path(store):
    return Path(store.path).parent/FILE_NAME


def _clean(data):
    parts = {}
    for name in ('rows', 'lists'):
        part = data.get(name) if isinstance(data, dict) else None
        parts[name] = {k: v for k, v in part.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(part, dict) else {}
    return parts


def load(store):
    """dict(rows, lists), not to be changed (one copy is kept for as long as the file stays the same). A damaged file reads as empty."""
    file = path(store)
    try:
        stat = file.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        cached = _CACHE.get(str(file))
        if cached is None or cached[0] != stamp:
            cached = _CACHE[str(file)] = (stamp, _clean(json.loads(file.read_text(encoding='utf-8'))))
        return cached[1]
    except (OSError, ValueError):
        return dict(rows={}, lists={})


def _change(store, change):
    with _LOCK:
        data = json.loads(json.dumps(load(store)))
        result = change(data)
        atomic_json(path(store), dict(version=1, **data))
        _CACHE.pop(str(path(store)), None)
        return result


def entry(store, row):
    """What came of this schedule's look, or {} (not looked for yet)."""
    item = load(store)['rows'].get(row.get('id')) or {}
    return item if item.get('post_id') == row.get('post_id') else {}


def _iso():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _stamp(text, otherwise):
    try:
        return datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError):
        return float(otherwise)


# ---- which posts ----

def _scheduled_for(store, row):
    """The time of Facebook's own schedule this attempt was prepared for, or None."""
    review = store.activity.post(row['account_id'], row['page_key'], row['post_id']).get('browser_review')
    at = review.get('scheduled_for') if isinstance(review, dict) else None
    return float(at) if type(at) in (int, float) else None


def _clicked(store, row):
    """When Publish was (or may have been) clicked for a schedule that ended unclear, or None when it was not."""
    mark = tuple(row[name] for name in ('id', 'post_id', 'state', 'phase', 'attempted_at', 'request_id'))
    if mark in _NOT_SENT:
        return None
    events = store.activity.events(row['account_id'], row['page_key'], row['post_id'])
    clicks = [event['at'] for event in events if event['state'] in CLICKED_EVENTS]
    if not clicks:
        _NOT_SENT.add(mark)
        return None
    return _stamp(clicks[-1], row['due_at'])


def describe(store, row, held):
    """What is known of a schedule that was, or may have been, sent; None for any other. `held`: its row of facebook-schedule.json, or None.

    since, until: Facebook put it out between these two moments. at: its time in Facebook's own schedule (None: Tèo posted it itself).
    proved: there is a receipt."""
    at = None
    if row['state'] == 'submitted' and held:
        at = until = float(held['at'])
        since = _stamp(held.get('sent_at'), until)
    elif row['state'] in SENT_STATES:
        until = _stamp(row['finished_at'], row['due_at'])
        since = _stamp(row['attempted_at'], until-600)
    elif row['state'] in {'needs_attention', 'paused'} and row['attempted_at'] and row['phase'] in {'publish', 'verify'}:
        try:
            until = _clicked(store, row)
            if until is None:
                return None
            since = _stamp(row['attempted_at'], until-600)
            at = _scheduled_for(store, row)
            until = until if at is None else at
        except (OSError, ValueError, KeyError):
            return None
    else:
        return None
    return dict(id=row['id'], account_id=row['account_id'], page_key=row['page_key'], post_id=row['post_id'], body=row['body'],
                label=str(row['source'].get('label', ''))[:200], since=min(since, until), until=until, at=at,
                proved=row['state'] == 'published')


def _out(store, now):
    """The posts that went out in the last DAYS days and are not told yet."""
    from teodub import page_schedule_facebook as fb
    rows = fb.load(store)['rows']
    posts, pages = [], {}
    for row in store.sent(now-(DAYS+1)*86400, now+60):
        held = rows.get(row['id'])
        if entry(store, row).get('state', '') not in OPEN_STATES or held and fb.check_of(held) in {'missing', 'posted', 'lost'}:
            continue
        post = describe(store, row, held)
        if post is None or not now-DAYS*86400 <= post['until'] <= now:
            continue
        pair = (post['account_id'], post['page_key'])
        if pair not in pages:
            pages[pair] = _saved(store, *pair)
        if pages[pair]:
            posts.append(post)
    return posts


def _saved(store, account_id, page_key):
    """The Page is still in Tèo's list (one the owner removed is not visited)."""
    try:
        return bool(store.activity.page(account_id, page_key))
    except (OSError, ValueError, KeyError):
        return False


def _look_at(store, post, alone):
    item = entry(store, post)
    return float(item.get('look_after') or 0) or post['until']+(0 if post['proved'] else LOOK_SECONDS)+(ALONE_SECONDS if alone else 0)


def due(store, now, *, alone=True):
    """{(account_id, page_key): [posts]}: the Pages to visit now, and the posts to look for there (none: only part 2 is to be read again).
    alone: not together with the numbers read, so a little later."""
    pages = {}
    for post in _out(store, now):
        if _look_at(store, post, alone) <= now:
            pages.setdefault((post['account_id'], post['page_key']), []).append(post)
    for item in load(store)['lists'].values():
        pair = (item.get('account_id'), item.get('page_key'))
        if pair not in pages and 0 < float(item.get('look_after') or 0) <= now and _saved(store, *pair):
            pages[pair] = []
    return pages


def soon(store, account_id, now, seconds):
    """A look of the account comes in the next `seconds`: the Chrome Tèo opened stays open for it."""
    return any(post['account_id'] == account_id and _look_at(store, post, True) <= now+seconds for post in _out(store, now))


def question(store, account_id, page_key, posts, now):
    """What Chrome is given to look for `posts`: (posted, proof) of facebook_schedule_check.check. Nothing for a post with a receipt."""
    from teodub import page_schedule_facebook as fb
    asked = [post for post in posts if not post['proved']]
    if not asked:
        return [], []
    rows, since, ids = fb.load(store)['rows'], min(post['since'] for post in asked), {post['id'] for post in asked}
    older, newer = [], []
    for row in store.sent(since-KNOWN_DAYS*86400, now+60):
        if (row['account_id'], row['page_key']) != (account_id, page_key) or row['id'] in ids:
            continue
        held = rows.get(row['id'])
        post = describe(store, row, held)
        if post is None or post['until'] > now:
            continue
        state = entry(store, row).get('state', '')
        sure = state == 'seen' or (row['state'] in SENT_STATES and state not in {'doubt', 'absent'}
                                   and not (held and fb.check_of(held) in {'missing', 'lost'}))
        (older if sure and post['until'] < since else newer).append(dict(id=post['id'], body=post['body'], until=post['until'], proof=sure))
    latest = lambda item: -item['until']
    return ([{name: post[name] for name in ('id', 'body', 'since', 'until', 'at')} for post in asked],
            sorted(newer, key=latest)[:KNOWN_MORE]+sorted(older, key=latest)[:KNOWN_LISTED])


# ---- what came of it ----

def record(store, posts, value, now):
    """Write down what Chrome saw of `posts`. value: the dict of facebook_schedule_check.check's `posted`, or None when nothing was read.

    Returns lists of schedule ids: seen; doubt (not there: looked for again); absent (not there twice); retry (could not be told: tried
    again); unread (could not be told TRIES times); back (said to be absent or untold before, and there after all)."""
    value = value if isinstance(value, dict) and not value.get('problem') else {}
    found, gone, waiting, unclear, shown = (set(value.get(name) or ()) for name in ('found', 'absent', 'waiting', 'unclear', 'shown'))
    result = {name: [] for name in ('seen', 'doubt', 'absent', 'retry', 'unread', 'back')}

    def change(data):
        rows = data['rows']
        for post in posts:
            ident, item = post['id'], rows.get(post['id'])
            if item is None or item.get('post_id') != post['post_id']:
                item = rows[ident] = dict(account_id=post['account_id'], page_key=post['page_key'], post_id=post['post_id'],
                                          label=post['label'], state='', tries=0)
            item.update(at=post['until'], look_after=0)
            if post['proved'] or ident in found:
                kind = 'seen'
                item.update(state='seen', tries=0, checked_at=_iso())
            elif ident in gone:
                kind = 'absent' if item['state'] == 'doubt' else 'doubt'
                item.update(state=kind, tries=0, checked_at=_iso(), waiting=ident in waiting, told=False)
                if kind == 'doubt':
                    item['look_after'] = now+AGAIN_SECONDS
            else:
                item['tries'] = int(item.get('tries') or 0)+1
                kind = 'unread' if ident in unclear or item['tries'] >= TRIES else 'retry'
                if kind == 'unread':
                    item.update(state='unread', checked_at=_iso())
                else:
                    item['look_after'] = now+RETRY_SECONDS
            result[kind].append(ident)
        for ident in shown:
            item = rows.get(ident)
            if item is not None and item.get('state') != 'seen':
                item.update(state='seen', look_after=0, tries=0, checked_at=_iso())
                result['back'].append(ident)
    if posts or shown & set(load(store)['rows']):
        _change(store, change)
    return result


def list_read(store, account_id, page_key):
    """Part 2 was read (or there is nothing to read): no further try."""
    page = account_id+'|'+page_key
    if page in load(store)['lists']:
        _change(store, lambda data: data['lists'].pop(page, None))


def list_unread(store, account_id, page_key, now):
    """Part 2 could not be read: tried again RETRY_SECONDS later, TRIES times in all. Returns True when it is given up now."""
    def change(data):
        item = data['lists'].setdefault(account_id+'|'+page_key, {})
        tries = 1 if item.get('given_up') else int(item.get('tries') or 0)+1
        item.update(account_id=account_id, page_key=page_key, tries=tries, at=_iso(), given_up=tries >= TRIES,
                    look_after=0 if tries >= TRIES else now+RETRY_SECONDS)
        return item['given_up']
    return _change(store, change)


def list_given_up(store, account_id, page_key):
    return bool((load(store)['lists'].get(account_id+'|'+page_key) or {}).get('given_up'))


def untold(store):
    """[(schedule id, row of the file)] of the absent posts the owner has not been told (has not pressed "Đã hiểu"), oldest first. A post
    removed from Tèo's list is no longer one."""
    found = []
    for ident, item in load(store)['rows'].items():
        if item.get('state') != 'absent' or item.get('told'):
            continue
        try:
            row = store.get(ident)
        except (OSError, ValueError, KeyError):
            continue
        if row['state'] != 'removed' and row['post_id'] == item.get('post_id'):
            found.append((ident, item))
    return sorted(found, key=lambda pair: float(pair[1].get('at') or 0))


def told(store, idents):
    def change(data):
        for ident in idents:
            if ident in data['rows']:
                data['rows'][ident]['told'] = True
    _change(store, change)


# ---- what the tables say ----

def label(store, row):
    """The table's label of a post Tèo looked for on its Page; None for any other (it keeps its usual label)."""
    if row['state'] not in {'submitted', 'needs_attention', 'paused'}:
        return None  # A receipt says more; a removed one is out of the list.
    state = entry(store, row).get('state')
    if state == 'unread':
        from teodub.page_schedule_facebook import load as held
        return UNREAD_FACEBOOK_LABEL if row['id'] in held(store)['rows'] else UNREAD_LABEL
    return {'seen': SEEN_LABEL, 'absent': ABSENT_LABEL}.get(state)


def count_as(text):
    """Which count of 'Đăng hôm nay' a label above belongs to: 0 = ✔, 1 = ✘; None when it is not one of them."""
    return 1 if text == ABSENT_LABEL else 0 if text in (SEEN_LABEL, UNREAD_LABEL, UNREAD_FACEBOOK_LABEL) else None


def message(store, row):
    """What the table's last column says in place of the schedule's own message; None for a post not looked for."""
    if label(store, row) is None:
        return None
    item = entry(store, row)
    try:
        when = datetime.fromisoformat(item['checked_at']).strftime('%H:%M %d/%m')
    except (KeyError, TypeError, ValueError):
        when = 'vừa rồi'
    if item['state'] == 'seen':
        return f'Tèo đã thấy bài này trên Page (xem lúc {when}).'
    if item['state'] == 'unread':
        return f'Tèo đã gửi bài nhưng chưa xem được trên Page (lần cuối {when}); lần đăng sau của Page này Tèo xem lại.'
    if item.get('waiting'):
        return (f'Tèo xem 2 lần chưa thấy bài trên Page (lần cuối {when}); Facebook vẫn để bài trong mục Nội dung đã lên lịch. '
                'Đừng đăng lại kẻo trùng; vào Facebook xem bài đó.')
    from teodub.page_schedule_facebook import SEND_AGAIN
    return (f'Tèo xem 2 lần không thấy bài trên Page (lần cuối {when}); Tèo không tự đăng lại vì dễ trùng. '
            f'Xem Page trước; nếu chưa có và muốn đăng lại: {SEND_AGAIN}.')
