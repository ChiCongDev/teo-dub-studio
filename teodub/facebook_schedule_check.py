"""Owner 08/12/2026: is a post Tèo scheduled on Facebook really in Facebook's own Scheduled list, and is a post that went out really on
its Page (the same library's published posts)?

Why: on 07/12 Tèo clicked "Lên lịch" for 8 videos of one Page and the composer closed each time, but on 08/12 Facebook listed 4 of the
6 still to come. A composer that closed is not proof, so Tèo now reads the list.

Facebook's page (owner's screenshot, 08/12): Professional Dashboard → Content → Content Library → Scheduled. Each post is its caption on one
line and "Scheduled • Thursday at 5:20 PM" under it. The page names no Page, so the Chrome identity is checked before it is opened, and
once more when something is missing.

Read only: nothing is clicked or typed on that page (it is scrolled). Posts are recognized by the first letters of their caption, because the
list drops line breaks and may draw emoji as pictures."""
from collections import Counter
from datetime import datetime
import math
from pathlib import Path
import re
import time
import unicodedata

from teodub.common import Cancelled, check_cancel

LIST_URL = 'https://www.facebook.com/professional_dashboard/content/content_library/?filter=SCHEDULED'
# The same library's published posts (never seen by code before 08/12/2026, so read_published proves itself what it reads).
PUBLISHED_URLS = ('https://www.facebook.com/professional_dashboard/content/content_library/?filter=PUBLISHED',
                  'https://www.facebook.com/professional_dashboard/content/content_library/')
PROOF_POSTS = 2  # How many older posts of Tèo's must show before an absent one counts as "not posted".
OLDER_SECONDS = 600  # Older: out at least this long before the post looked for can have been.
WAIT_SECONDS = 45  # How long posts that do not show are waited (and scrolled) for.
MORE_SECONDS = 2  # … and this much longer for each published post looked for after the first (a week's posts at the first look).
SWEEP_SECONDS = 20  # Before one is called missing, the list is gone through once more from its top.
KEY_LETTERS = 40  # A post is recognized by this many letters and digits of its caption …
MIN_LETTERS = 12  # … and a caption with fewer than this cannot be told from another one.
SCREENSHOTS_KEPT = 20
STATUS_LINE = re.compile(r'^(?:scheduled|đã lên lịch|đã hẹn giờ|lên lịch)\b', re.I)
KEYCAP = re.compile('[0-9#*]\ufe0f?\u20e3')  # 1️⃣ is an emoji, not a digit of the caption.
SCROLL_SCRIPT = r"""() => {
  window.scrollTo(0, document.body.scrollHeight);
  for (const e of document.querySelectorAll('div'))
    if (e.scrollHeight > e.clientHeight + 200 && /auto|scroll/.test(getComputedStyle(e).overflowY)) e.scrollTop = e.scrollHeight;
}"""
SWEEP_SCRIPT = r"""step => {
  let more = false;
  for (const e of [document.scrollingElement, ...document.querySelectorAll('div')]) {
    if (!e || e !== document.scrollingElement
        && !(e.scrollHeight > e.clientHeight + 200 && /auto|scroll/.test(getComputedStyle(e).overflowY))) continue;
    e.scrollTop = step * e.clientHeight * 0.7;
    more = more || e.scrollTop + e.clientHeight < e.scrollHeight - 5;
  }
  return more;
}"""


def letters(text):
    """Only the letters and digits, so line breaks, emoji, '#' and punctuation do not matter."""
    return ''.join(c for c in KEYCAP.sub('', unicodedata.normalize('NFC', str(text or ''))).casefold() if c.isalnum())


def key_of(body):
    """What a post is recognized by in the list; '' when its caption is too short to tell."""
    key = letters(body)[:KEY_LETTERS]
    return key if len(key) >= MIN_LETTERS else ''


def _clocks_after(text, key, body):
    """For each place `key` stands in the list's text: the clock time shown under it, or None when none could be read."""
    from teodub.facebook_web_post import _shown_clock
    folded, places = [], []  # letters() may make several of one character: the place of each is kept.
    for i, c in enumerate(text):
        for part in letters(c):
            folded.append(part)
            places.append(i)
    flat, whole, found, start = ''.join(folded), letters(body), [], 0
    while True:
        at = flat.find(key, start)
        if at < 0:
            return found
        start = at+len(key)
        clock = None
        for line in text[places[start-1]+1:].split('\n')[:8]:
            seen = _shown_clock(line)
            if seen and letters(line) not in whole:  # A time written in the caption itself is not Facebook's time.
                clock = seen
                break
        found.append(clock)


def find(text, wanted):
    """`wanted`: [{id, body, at}]. Returns {id: ''} for a post in the list at its time (or whose time could not be read) and
    {id: 'HH:MM'} for one the list shows at another time. A post that is not there is left out."""
    text = KEYCAP.sub('', unicodedata.normalize('NFC', str(text or '')))
    groups = {}
    for item in wanted:
        key = key_of(item['body'])
        if key:
            groups.setdefault(key, []).append(item)
    result = {}
    for key, items in groups.items():
        clocks = _clocks_after(text, key, items[0]['body'])
        rest = []
        for item in items:
            when = datetime.fromtimestamp(float(item['at']))
            if (when.hour, when.minute) in clocks:
                clocks.remove((when.hour, when.minute))
                result[item['id']] = ''
            else:
                rest.append(item)
        for item, clock in zip(rest, clocks):
            result[item['id']] = '' if clock is None else '%02d:%02d' % clock
    return result


def list_shown(text):
    """True once Facebook drew a post of the Scheduled list ("Scheduled • Thursday at 5:20 PM"). The tabs and headings alone do not
    count: they are there before the posts, and a list that never loaded must not read as "every post is missing"."""
    lines = (' '.join(line.split()) for line in str(text or '').splitlines())
    return any(STATUS_LINE.match(line) and any(c.isdigit() for c in line) for line in lines)


def _stop(cancel, finished):
    check_cancel(cancel)
    if finished is not None and finished.is_set():
        raise Cancelled('Đã dừng kiểm tra lịch trên Facebook để đóng trình duyệt.')


def _sweep(tab, look, *, cancel=None, finished=None):
    """Go through the list once more from its top, a screen at a time: a list that draws only the rows on screen shows each of them now.
    look(): reads the page; True when everything was found."""
    from teodub.facebook_web_post import _navigation_interrupted
    deadline, step = time.monotonic()+SWEEP_SECONDS, 0
    while 'professional_dashboard' in tab.url:
        _stop(cancel, finished)
        try:
            more = tab.evaluate(SWEEP_SCRIPT, step)
            tab.wait_for_timeout(700)
            if look() or not more:
                return
        except Exception as exc:
            if not _navigation_interrupted(exc):
                raise
        if time.monotonic() >= deadline:
            return
        step += 1


def read_list(tab, wanted, *, cancel=None, finished=None):
    """Open the Scheduled list in `tab`. Returns dict(seen=[id], other={id: 'HH:MM'}, missing=[id], unclear=[id]).

    Raises ValueError when the list could not be read (it showed no post at all): then nothing is known about any post."""
    from teodub.facebook_web_post import _navigation_interrupted
    unclear = [item['id'] for item in wanted if not key_of(item['body'])]
    looked = [item for item in wanted if item['id'] not in unclear]
    tab.goto(LIST_URL, wait_until='domcontentloaded', timeout=45000)
    deadline = time.monotonic()+WAIT_SECONDS
    found, shown = {}, False

    def look():
        nonlocal shown
        text = tab.evaluate('document.body.innerText')
        shown = shown or list_shown(text)
        for ident, clock in find(text, looked).items():
            if found.get(ident) != '':  # Seen at its time once is enough: rows may leave the page while it scrolls.
                found[ident] = clock
        return len(found) == len(looked) and not any(found.values())

    while True:
        _stop(cancel, finished)
        tab.wait_for_timeout(1000)
        if 'professional_dashboard' not in tab.url:
            raise ValueError('Facebook không mở mục Nội dung đã lên lịch của Page (đang ở '+tab.url[:80]+').')
        try:
            if look():
                break
        except Exception as exc:
            if not _navigation_interrupted(exc) or time.monotonic() >= deadline:
                raise
            continue
        if time.monotonic() >= deadline:
            break
        try:
            tab.evaluate(SCROLL_SCRIPT)
        except Exception as exc:
            if not _navigation_interrupted(exc):
                raise
    if len(found) < len(looked) and (found or shown):
        _sweep(tab, look, cancel=cancel, finished=finished)
    if looked and not found and not shown:
        raise ValueError(f'Không thấy bài nào trong mục Nội dung đã lên lịch sau {WAIT_SECONDS} giây (trống, mạng chậm hoặc Facebook '
                         'đổi cách hiển thị).')
    return dict(seen=[ident for ident, clock in found.items() if not clock],
                other={ident: clock for ident, clock in found.items() if clock},
                missing=[item['id'] for item in looked if item['id'] not in found], unclear=unclear)


def published_part(text):
    """The page's text without the posts marked "Scheduled • Thursday at 5:20 PM" (the caption stands on the line above): were the
    published list ever to show those too, they are not out."""
    lines = []
    for line in str(text or '').split('\n'):
        flat = ' '.join(line.split())
        if not (STATUS_LINE.match(flat) and any(c.isdigit() for c in flat)):
            lines.append(line)
            continue
        while lines and not lines[-1].strip():
            lines.pop()
        if lines:
            lines.pop()
    return '\n'.join(lines)


def read_published(tab, asked, known=(), *, cancel=None, finished=None):
    """Which posts of `asked` are in the Page's list of published posts? Read only.

    asked: [{id, body, since}], since = the earliest moment Facebook can have put it out (until, when it is known to be out by then).
    known: [{id, body, until}], other posts of the Page and when they were out at the latest (proof=False: it may not be there at all).
    The list is newest first. So once PROOF_POSTS posts older than an asked one show (or the only one there is), everything newer was shown
    too, and the asked one is not there. Without such posts nothing can be said of one that does not show.

    Returns dict(found=[asked and there], absent=[asked and surely not there], unclear=[asked, caption too short or used twice],
    shown=[known and there])."""
    from teodub.facebook_web_post import _navigation_interrupted
    posts = [*asked, *known]
    times = Counter(key_of(item['body']) for item in posts)
    keys = {item['id']: key_of(item['body']) for item in posts if key_of(item['body']) and times[key_of(item['body'])] == 1}
    older = {item['id']: {other['id'] for other in posts if other['id'] in keys and other.get('proof', True)
                          and float(other.get('until', math.inf)) < float(item.get('since') or 0)-OLDER_SECONDS}
             for item in asked if item['id'] in keys}
    shown = set()

    def settled(ident):
        return ident in shown or bool(older[ident]) and len(older[ident] & shown) >= min(PROOF_POSTS, len(older[ident]))

    def look():
        flat = letters(published_part(tab.evaluate('document.body.innerText')))
        shown.update(ident for ident, key in keys.items() if key in flat)
        return shown.issuperset(older)

    for url in PUBLISHED_URLS if older else ():
        tab.goto(url, wait_until='domcontentloaded', timeout=45000)
        deadline = time.monotonic()+WAIT_SECONDS+MORE_SECONDS*(len(older)-1)
        while True:
            _stop(cancel, finished)
            tab.wait_for_timeout(1000)
            if 'professional_dashboard' not in tab.url:
                break
            try:
                if look() or all(settled(ident) for ident in older) or time.monotonic() >= deadline:
                    break
                tab.evaluate(SCROLL_SCRIPT)
            except Exception as exc:
                if not _navigation_interrupted(exc) or time.monotonic() >= deadline:
                    raise
        if any(ident not in shown and settled(ident) for ident in older):
            _sweep(tab, look, cancel=cancel, finished=finished)
        if all(settled(ident) for ident in older):
            break
    return dict(found=[ident for ident in older if ident in shown], absent=[ident for ident in older if ident not in shown and settled(ident)],
                unclear=[item['id'] for item in asked if item['id'] not in older],
                shown=[item['id'] for item in known if item['id'] in shown])


def _picture(tab, data_dir):
    """Best effort: what Tèo saw when a post was not in the list (page-publishing/schedule-checks, the last SCREENSHOTS_KEPT)."""
    try:
        folder = Path(data_dir)/'page-publishing'/'schedule-checks'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder/(datetime.now().strftime('%Y%m%d-%H%M%S')+'.png')
        tab.evaluate('() => window.scrollTo(0, 0)')
        tab.screenshot(path=str(path), timeout=10000)
        for old in sorted(folder.glob('*.png'))[:-SCREENSHOTS_KEPT]:
            old.unlink(missing_ok=True)
        return str(path)
    except Exception:
        return ''


def _or_problem(read, optional):
    """(what `read` returns, ''), or (None, why not) when it failed and `optional` (the other list is worth having all the same)."""
    try:
        return read(), ''
    except Cancelled:
        raise
    except Exception as exc:
        if not optional:
            raise
        from teodub.chrome_errors import brief
        return None, brief(str(exc)) or type(exc).__name__


def check(context, data_dir, account_id, page_key, wanted, *, again=(), posted=(), proof=(), cancel=None, finished=None, progress=None):
    """One visit of the Page's content library. Returns read_list's dict for `wanted`, plus `picture` and `problem`.

    wanted: posts to find in the Scheduled list (none: it is not opened).
    again: ids of `wanted` Tèo is about to schedule again (with `since`, see read_published); those still missing are also looked for among the
    published posts: result['published'].
    posted: posts that just went out (see read_published): are they on the Page? result['posted'] is read_published's dict plus `problem` and
    `waiting`: those with `at` (Facebook's own schedule) that are not there because Facebook still has them in the Scheduled list.
    proof: other posts of the Page, the `known` of read_published.

    With both, one list that could not be read (problem) does not cost the other. Raises when nothing could be read."""
    from teodub.facebook_page_identity import ensure_page_actor, verify_page_actor
    from teodub.page_activity import PageActivity
    target = PageActivity(data_dir).page(account_id, page_key)
    _stop(cancel, finished)
    if progress:
        progress(('Đang xem bài vừa đăng trên Page ' if posted else 'Đang kiểm tra bài đã hẹn trên Facebook của ')+target['name']+'…')
    first = context.new_page()
    try:
        first.goto(target['url'], wait_until='domcontentloaded', timeout=45000)
        ensure_page_actor(context, first, target, cancel=cancel, finished=finished)
    finally:
        try:
            first.close()
        except Exception:
            pass
    tab, stops = context.new_page(), dict(cancel=cancel, finished=finished)
    result, picture = dict(seen=[], other={}, missing=[], unclear=[], problem=''), ''
    out, late = None, []
    try:
        if posted:
            out, problem = _or_problem(lambda: read_published(tab, posted, proof, **stops), bool(wanted))
            result['posted'] = dict(out or dict(found=[], absent=[], unclear=[], shown=[]), waiting=[], problem=problem)
            late = [item for item in posted if out and item.get('at') and item['id'] not in out['found']+out['unclear']]
            if out is None or len(out['found']) < len(posted):
                picture = _picture(tab, data_dir)
        if wanted or late:
            listed, problem = _or_problem(lambda: read_list(tab, [*wanted, *late], **stops), out is not None)
            if listed is None:
                if wanted:
                    result['problem'], picture = problem, _picture(tab, data_dir)
            else:
                asked = {item['id'] for item in wanted}
                if late:
                    result['posted']['waiting'] = [item['id'] for item in late if item['id'] in {*listed['seen'], *listed['other']}]
                result.update(other={ident: clock for ident, clock in listed['other'].items() if ident in asked},
                              **{name: [ident for ident in listed[name] if ident in asked] for name in ('seen', 'missing', 'unclear')})
                if result['missing'] or result['other']:
                    picture = _picture(tab, data_dir)
        asked = [item for item in wanted if item['id'] in set(again) & set(result['missing'])]
        if asked:
            result['published'] = read_published(tab, asked, proof, **stops)
    finally:
        try:
            tab.close()
        except Exception:
            pass
    if result['missing'] or out and out['absent']:  # Was it still this Page's list? Another identity would show none of its posts.
        verify_page_actor(context, target, **stops)
    return dict(result, picture=picture)
