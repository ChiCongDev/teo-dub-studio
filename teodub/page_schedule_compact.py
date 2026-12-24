"""24/12/2026 (owner): "Dồn lịch cho liền…" on a Page's schedule — pull the waiting videos forward into the Page's own free posting times.

Why: after the owner presses "Đăng ngay" on some videos (or videos were sent early), their old times stay empty and the days after
them are left with holes. Nothing moves the later videos up by itself.

What it does: the Page's armed, never-touched video appointments are taken in their present order and each one is given the EARLIEST
free posting time of the Page (the Page's daily times, no limit per day, every post at least `open_gap(times)` from any other post of the
Page, the same rule as the bulk re-plan). A video is only ever moved EARLIER; one that would not get an earlier time keeps its own.
Each appointment keeps its video, caption, draft and state; only `due_at` moves (`PageScheduleStore.retime`, ONE transaction, the old
times are kept in `schedule_reorders`). Text posts, sent / stopped / soon-due appointments, videos waiting for a new voice, and the
times Facebook already holds for the Page stay where they are and are never taken. A Page whose "Hẹn giờ đăng trên Facebook" is on is
refused (Tèo lays those days out in blocks itself). Nothing here posts, opens Chrome or calls an AI.

24/12/2026 (owner "cách 2"): an appointment Tèo lost right at its first step ("kiểm tra nội dung", phase 'validate') keeps that mark after
Tèo re-arms it, and the store refuses to retime it. When the evidence proves nothing was ever sent (no attempt, request or result on the
schedule; the draft untouched: state draft/failed, no review/receipt/tracking/assets/links, no event past 'draft') it is moved the way the
owner does by hand ("Tạm dừng" → "Đổi giờ" → "Bật"): `controller.pause`, `store.reschedule`, `controller.start`. If a step fails the
appointment is armed again at its old time, or left paused and reported."""
from collections import Counter
import time

from teodub.page_schedule import display_time
from teodub.page_schedule_replan import GONE, free_slots, page_times

SAFE_SECONDS = 900  # An appointment this close to its time is left alone so nothing changes under a preparation.


def _untouched(row):
    return not any(row.get(field) for field in ('attempted_at', 'request_id', 'phase', 'finished_at'))


NEVER_SENT_FIELDS = ('browser_review', 'browser_receipt', 'browser_tracking', 'remote_assets', 'external_id', 'external_url', 'manual_url')
SENT_EVENTS = ('review', 'submitting', 'processing', 'published', 'unknown')  # The same proof `PageScheduleStore.arm_now` asks for.


def stale_validate(store, row):
    """True for an armed row whose only mark is a leftover phase 'validate' and whose post was never touched (see the module doc)."""
    if row['phase'] != 'validate' or any(row[field] for field in ('attempted_at', 'request_id', 'finished_at')):
        return False
    try:
        post = store.activity.post(row['account_id'], row['page_key'], row['post_id'])
        events = store.activity.events(row['account_id'], row['page_key'], row['post_id'])
    except (OSError, ValueError, KeyError):
        return False
    return (not post['archived'] and post['state'] in {'draft', 'failed'} and not any(post.get(key) for key in NEVER_SENT_FIELDS)
            and not any(event['state'] in SENT_EVENTS for event in events))


def _facebook_times(store, account_id, page_key):
    """The minutes Facebook already holds for this Page (a row Facebook no longer holds does not count), and whether the Page has the
    Facebook schedule turned on."""
    from teodub.page_schedule_facebook import check_of, entry, load
    on = bool(entry(store, account_id, page_key).get('enabled'))
    held = [float(item['at']) for item in load(store)['rows'].values()
            if (item.get('account_id'), item.get('page_key')) == (account_id, page_key)
            and check_of(item) not in {'missing', 'posted', 'lost'}]
    return on, held


def build_plan(controller, account_id, page_key, *, clock=None):
    from teodub.page_schedule_voice import blocked_reason
    clock = time.time() if clock is None else clock
    store = controller.store
    times = page_times(store.data_dir, account_id, page_key)
    if not times:
        raise ValueError('Page chưa có giờ đăng mỗi ngày. Đặt giờ đăng ở cửa sổ quản lý Page (AI → giờ đăng) rồi dồn lịch.')
    facebook_on, held = _facebook_times(store, account_id, page_key)
    if facebook_on:
        raise ValueError('Page này đang bật "Hẹn giờ đăng trên Facebook": Tèo tự xếp các ngày đó theo từng đợt. '
                         'Không dồn lịch ở đây để tránh đăng trùng giờ.')
    skipped, pool, manifests, revive = Counter(), [], {}, set()
    rows = store.list(account_id, page_key)
    for row in rows:
        if row['state'] != 'armed':
            continue
        source = row['source']
        if source.get('kind') == 'text' or not source.get('path'):
            skipped['text'] += 1
        elif row['id'] not in controller.active or (not _untouched(row) and not stale_validate(store, row)):
            skipped['busy'] += 1
        elif row['due_at'] <= clock+SAFE_SECONDS:
            skipped['soon'] += 1
        elif blocked_reason(row, manifests):
            skipped['voice'] += 1
        else:
            pool.append(row)
            if not _untouched(row):
                revive.add(row['id'])
    pool.sort(key=lambda row: (row['due_at'], row['created_at'], row['id']))
    ids = {row['id'] for row in pool}
    fixed = [row for row in rows if row['id'] not in ids and row['state'] not in GONE]
    fixed += [dict(state='submitted', due_at=at, source={}) for at in held]  # What Facebook holds is never taken.
    entries, last = [], clock+SAFE_SECONDS
    for index, row in enumerate(pool):
        ahead = [dict(state='armed', due_at=other['due_at'], source={}) for other in pool[index+1:]]
        done = [dict(state='armed', due_at=entry['due_at'], source={}) for entry in entries]
        new = row['due_at']
        try:
            stamp = free_slots(times, 1, fixed+done+ahead, clock, last, cap=False)[0]
            if stamp < row['due_at']:
                new = stamp  # Only ever earlier; the order of the videos stays.
        except ValueError:
            pass
        entries.append(dict(id=row['id'], label=row['source'].get('label', row['id']), old_due_at=row['due_at'], due_at=new,
                            revive=row['id'] in revive))
        last = max(last, new)
    return dict(entries=entries, clock=clock, skipped=dict(skipped), times=times,
                changed=sum(entry['due_at'] != entry['old_due_at'] for entry in entries),
                revived=sum(entry['revive'] and entry['due_at'] != entry['old_due_at'] for entry in entries))


def signature(plan):
    return [(entry['id'], entry['old_due_at'], entry['due_at'], entry['revive']) for entry in plan['entries']]


def _message(entry):
    return ('Đã dồn lịch cho liền: giờ đăng mới '+display_time(entry['due_at'])+' (UTC+7), sớm hơn giờ cũ '+display_time(entry['old_due_at'])
            +'. Giữ Tèo chạy và Chrome có phiên đăng nhập.')


def _revive(controller, entry):
    """Pause → new time → arm again, the owner's own three steps, for one appointment with a leftover 'validate' mark."""
    ident, store = entry['id'], controller.store
    controller.pause(ident)
    try:
        store.reschedule(ident, entry['due_at'])
        controller.start(ident)
    except (OSError, ValueError, RuntimeError) as exc:
        try:  # Arm it again (at the time it has now) when that is possible; otherwise it stays unarmed and the owner is told.
            if ident not in controller.active:
                controller.start(ident)
            after = 'đã bật lại, giờ hiện tại '+display_time(store.get(ident)['due_at'])+' (UTC+7)'
        except (OSError, ValueError, RuntimeError):
            after = 'lịch chưa được bật: chọn dòng đó rồi bấm Bật phần đã chọn'
        raise ValueError(f"{entry['label']}: chưa dời được ({exc}); {after}.") from None
    store.update(ident, message=_message(entry))


def apply_plan(controller, account_id, page_key, previewed, report=None):
    """Rebuild the plan now. If it differs from what the owner saw, change nothing; otherwise move the times. Returns how many moved.
    The ordinary rows move in ONE transaction first; the rows with a leftover 'validate' mark follow one by one (a failure is appended
    to `report` and the others still go on)."""
    plan = build_plan(controller, account_id, page_key)
    if signature(plan) != signature(previewed):
        raise ValueError('Lịch của Page đã thay đổi từ lúc xem trước; bấm Xem lại rồi lưu lại. Chưa đổi lịch nào.')
    moves = [entry for entry in plan['entries'] if entry['due_at'] != entry['old_due_at']]
    plain = [entry for entry in moves if not entry['revive']]
    if plain:
        controller.store.retime(account_id, page_key, {entry['id']: entry['due_at'] for entry in plain},
                                {entry['id']: entry['old_due_at'] for entry in plain}, {entry['id']: _message(entry) for entry in plain})
    moved = len(plain)
    for entry in moves:
        if entry['revive']:
            try:
                _revive(controller, entry)
                moved += 1
            except (OSError, ValueError, RuntimeError) as exc:
                if report is None:
                    raise
                report.append(str(exc))
    return moved
