"""11/12/2026 (owner): "Bỏ nguồn" in a Page's AI settings also takes that campaign's never-sent schedules off this Page.

What the owner does
-------------------
In Đăng theo kế hoạch AI → Nguồn video the owner presses "Bỏ nguồn" for one or more campaigns, then "Lưu thiết lập & hẹn giờ".
When a campaign removed in that edit still has never-sent schedules on this Page, the panel asks first (page_ai_ui):
- "Có, ẩn lịch": the settings are saved first (nothing else happens when that fails). Then each such schedule leaves the list
  exactly as with the "Xóa video" button (`PageScheduleController.remove_many` → `page_schedule_removal.remove_one`): the video
  file, caption and history are kept, its time is free again, and its video is released, so the AI may schedule it again (with a
  new caption) once the campaign is a source again. A video ever sent keeps its reservation and never comes back.
  With "kéo lên" ticked, the Page's other armed, never-sent video posts after the first freed time move up onto the Page's daily
  posting times, order and caption kept, with the rules of "Xếp lại theo giờ của Page" (`page_schedule_replan`: pause →
  build_plan → apply_plan, which arms them again). Nothing moves when the plan changed since the owner saw it; a post that is not
  moved is armed again at its old time.
- "Không, chỉ bỏ nguồn": the old behaviour, only the source list changes.
- "Hủy": nothing is saved.

What is never touched
---------------------
A schedule with any attempt (Chrome was opened for it), submitted / published / in-flight rows, posts Facebook holds ("Hẹn giờ
đăng trên Facebook"), text posts, other campaigns and other Pages. Nothing here posts, arms a post that was not armed, calls the
AI or Facebook, or writes a new kind of data: the removal history is the one "Xóa video" writes.
"""
import time

from teodub import page_schedule_facebook as facebook
from teodub.page_schedule import display_time
from teodub.page_schedule_removal import _untouched  # The test "Xóa video" uses to release a video.
from teodub.page_schedule_replan import apply_plan, build_plan, free_slots, page_times

UNSENT_STATES = frozenset({'scheduled', 'armed', 'paused', 'needs_attention'})
GONE_STATES = frozenset({'removed', 'cancelled'})
_ATTEMPT_FIELDS = ('attempted_at', 'request_id', 'phase', 'finished_at')
CHANGED = ('Chưa dời bài nào vì lịch đã thay đổi từ lúc bạn xem; các bài giữ giờ cũ và vẫn bật. '
           'Có thể dùng “Xếp lại theo giờ của Page…” ở tab Lịch đăng.')


def campaign_of(row):
    """The campaign id of a video schedule; '' for a text post."""
    source = row.get('source') or {}
    key = str(source.get('key') or '')
    if source.get('kind') == 'text' or ':' not in key:
        return ''
    return key.split(':', 1)[0]


def never_sent(row):
    """A video schedule Tèo never opened Chrome for, still holding its own video."""
    return (row.get('state') in UNSENT_STATES and not any(row.get(field) for field in _ATTEMPT_FIELDS)
            and bool(campaign_of(row)) and row.get('source_key') == (row.get('source') or {}).get('key'))


def movable(row):
    """An armed video post Tèo never sent, as "Xếp lại theo giờ của Page" sees it: a phase 'validate' left by a check made before
    Chrome (03/12/2026: demo · Video 88 on du lịch toàn cầu, armed again later) does not stop it from moving."""
    return (row.get('state') == 'armed' and not any(row.get(field) for field in ('attempted_at', 'request_id', 'finished_at'))
            and (row.get('phase') or '') in {'', 'validate'} and bool(campaign_of(row))
            and row.get('source_key') == (row.get('source') or {}).get('key'))


def removed_campaigns(saved, chosen):
    """The campaigns of the saved source list that the owner's new list no longer has, in saved order."""
    keep = set(chosen or ())
    return [campaign for campaign in dict.fromkeys(saved or ()) if campaign not in keep]


def _sending(controller):
    return set(getattr(controller, 'fb_runs', None) or ())


def plan(controller, account_id, page_key, campaigns, names=None, *, clock=None):
    """What "Có, ẩn lịch" would do now. Reads only.

    Returns dict(campaigns, previews, pull): per campaign its name and how many schedules would leave the list (`hide`, from
    `first` to `last`), how many stay because they were sent or may have been (`kept`) and how many Facebook holds
    (`facebook`); `previews` are the "Xóa video" snapshots of the schedules that would leave; `pull` is pull_plan's answer."""
    clock = time.time() if clock is None else float(clock)
    store = controller.store
    wanted = list(dict.fromkeys(campaigns))
    rows = store.list(account_id, page_key)
    sending = _sending(controller)
    picked = [row['id'] for row in rows if campaign_of(row) in wanted and never_sent(row) and row['id'] not in sending]
    previews = [value for value in (store.removal_preview(picked, account_id, page_key) if picked else []) if _untouched(value)]
    hidden = {value['id'] for value in previews}
    groups = []
    for campaign in wanted:
        own = [row for row in rows if campaign_of(row) == campaign and row['state'] not in GONE_STATES]
        times = [row['due_at'] for row in own if row['id'] in hidden]
        held = sum(1 for row in own if row['id'] not in hidden and row['state'] == 'submitted'
                   and (facebook.held(store, row) or 0) > clock)
        groups.append(dict(id=campaign, name=str((names or {}).get(campaign) or 'Chiến dịch '+campaign[:8]),
                           hide=len(times), first=min(times, default=None), last=max(times, default=None),
                           kept=len(own)-len(times)-held, facebook=held))
    return dict(campaigns=groups, previews=previews, pull=pull_plan(controller, account_id, page_key, rows, hidden, clock))


def pull_plan(controller, account_id, page_key, rows, hidden, clock):
    """Moving the Page's other armed, never-sent video posts up into the times the `hidden` schedules free; None when nothing moves.

    The rules of "Xếp lại theo giờ của Page" (`build_plan`): the Page's daily times, open mode, order kept, `hidden` rows count as
    removed. Only posts after the first freed future time move, and never to a later time. Not offered while "Hẹn giờ đăng trên
    Facebook" is on for the Page (its blocks lay the posts out on the Page's times themselves) or the Page has no daily times.
    Returns dict(times, start, clock, entries=[dict(id, label, old, new)])."""
    if facebook.entry(controller.store, account_id, page_key).get('enabled'):
        return None
    times = page_times(controller.store.data_dir, account_id, page_key)
    freed = [row['due_at'] for row in rows if row['id'] in hidden and row['due_at'] > clock]
    if not times or not freed:
        return None
    start = min(freed)
    sending = _sending(controller)
    movers = sorted((row for row in rows if row['id'] not in hidden and movable(row)
                     and row['source'].get('path') and row['due_at'] > start and row['id'] not in sending),
                    key=lambda row: (row['due_at'], row['source'].get('number', 0), row['id']))
    while movers:
        moving = {row['id'] for row in movers}
        others = [dict(row, state='removed') if row['id'] in hidden else row for row in rows if row['id'] not in moving]
        try:
            slots = free_slots(times, len(movers), others, clock, start, cap=False)
        except ValueError:
            return None
        later = next((row for row, stamp in zip(movers, slots) if stamp > row['due_at']), None)
        if later is not None:  # A post at a time of its own keeps it rather than go later.
            movers = [row for row in movers if row['id'] != later['id']]
            continue
        same = {row['id'] for row, stamp in zip(movers, slots) if stamp == row['due_at']}
        if same:  # Already where it would go: left alone.
            movers = [row for row in movers if row['id'] not in same]
            continue
        entries = [dict(id=row['id'], label=row['source'].get('label', row['id']), old=row['due_at'], new=stamp)
                   for row, stamp in zip(movers, slots)]
        return dict(times=times, start=start, clock=clock, entries=entries)
    return None


def _moves(pull):
    return [(entry['id'], entry['new']) for entry in pull['entries']] if pull else []


def apply(controller, account_id, page_key, campaigns, *, pull=None):
    """Take the never-sent schedules of `campaigns` off this Page, then, when `pull` (the plan the owner saw) is given, move the
    other posts up. Called after the settings were saved. One schedule that cannot be changed never stops the others: the result
    says what was done: dict(removed, skipped={id: reason}, labels={id: label}, pull=None or dict(moved, message, not_armed))."""
    current = plan(controller, account_id, page_key, campaigns)
    labels = {value['id']: value['schedule']['source'].get('label', value['id']) for value in current['previews']}
    outcome = (controller.remove_many(current['previews'], account_id=account_id, page_key=page_key)
               if current['previews'] else dict(removed=[], skipped={}))
    result = dict(removed=list(outcome['removed']), skipped=dict(outcome['skipped']), labels=labels, pull=None)
    if pull:
        result['pull'] = _pull(controller, account_id, page_key, pull, set(result['removed']))
    return result


def _pull(controller, account_id, page_key, shown, hidden):
    store = controller.store
    fresh = pull_plan(controller, account_id, page_key, store.list(account_id, page_key), hidden, time.time())
    if not fresh or _moves(fresh) != _moves(shown):
        return dict(moved=[], message=CHANGED, not_armed=[])
    paused, results = [], []
    try:
        for entry in fresh['entries']:
            row = store.get(entry['id'])
            if not movable(row) or entry['id'] in _sending(controller):
                raise ValueError(CHANGED)
            controller.pause(entry['id'])
            paused.append(entry['id'])
        built = build_plan(controller, account_id, page_key, paused, fresh['times'], fresh['start'])
        if [(entry['id'], entry.get('due_at')) for entry in built['entries']] != _moves(fresh):
            raise ValueError(CHANGED)
        results = apply_plan(controller, account_id, page_key, built)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        message = str(exc) if str(exc) == CHANGED else 'Chưa dời bài nào: '+str(exc)+' Các bài giữ giờ cũ.'
        return dict(moved=[], message=message, not_armed=_arm_again(controller, account_id, page_key, paused))
    moved = [entry for entry in results if entry['outcome'] in {'armed', 'moved'}]
    back = [entry['id'] for entry in results if entry['outcome'] not in {'armed', 'moved'}]
    not_armed = [entry['label']+': '+entry['message'] for entry in moved if entry['outcome'] == 'moved']
    not_armed += _arm_again(controller, account_id, page_key, back)
    new = {entry['id']: entry['new'] for entry in fresh['entries']}
    times = sorted(new[entry['id']] for entry in moved)
    message = (f'Đã kéo {len(moved)} bài chưa đăng lên lấp giờ trống: {display_time(times[0])} → {display_time(times[-1])} (UTC+7).'
               if moved else 'Chưa dời được bài nào; các bài giữ giờ cũ.')
    return dict(moved=[entry['id'] for entry in moved], message=message, not_armed=not_armed)


def _arm_again(controller, account_id, page_key, identifiers):
    """Arm again, at their own time, posts this module paused; [label: reason] of those that could not be."""
    if not identifiers:
        return []
    return [entry['label']+': '+entry['message'] for entry in controller.start_many(account_id, page_key, identifiers)
            if entry['outcome'] not in {'started', 'active'}]


def describe(found, page_name):
    """The question the panel asks before saving."""
    lines = [f'Bỏ nguồn khỏi Page «{page_name}»:', '']
    for group in found['campaigns']:
        if not group['hide'] and not group['facebook']:
            continue
        text = f'• {group["name"]}: ẩn {group["hide"]} lịch chưa đăng'
        if group['hide']:
            text += f' ({display_time(group["first"])} → {display_time(group["last"])})'
        text += '.'
        if group['kept']:
            text += f' Giữ nguyên {group["kept"]} bài đã đăng hoặc đã gửi (không đụng tới).'
        lines.append(text)
        if group['facebook']:
            lines.append(f'   ⚠ {group["facebook"]} bài của nguồn này ĐÃ HẸN TRÊN FACEBOOK: Tèo không hủy được, tới giờ Facebook vẫn '
                         'đăng. Muốn hủy, vào Facebook → Nội dung đã lên lịch.')
    lines += ['', 'Lịch bị ẩn sẽ không tự đăng; tệp video, caption và lịch sử vẫn giữ (xem lại bằng “Hiện video đã xóa” ở tab '
              'Lịch đăng). Khi bạn thêm lại nguồn, các video này về lại “Chưa xếp lịch” để AI xếp lịch và viết caption mới. '
              'Video đã đăng trên Page không bao giờ được xếp lại.']
    return '\n'.join(lines)


PULL_LABEL = 'Kéo các bài chưa đăng còn lại lên lấp giờ trống (giữ thứ tự và caption)'


def pull_text(pull):
    """What the "kéo lên" tick box would do, under its label; '' when there is nothing to move."""
    if not pull or not pull['entries']:
        return ''
    new = sorted(entry['new'] for entry in pull['entries'])
    return f'{len(new)} bài, giờ mới từ {display_time(new[0])} đến {display_time(new[-1])} (UTC+7).'


def summary(result):
    """One status line about what was done."""
    count = len(result['removed'])
    parts = [f'Đã ẩn {count} lịch chưa đăng của nguồn đã bỏ (xem lại bằng “Hiện video đã xóa” ở tab Lịch đăng).' if count else
             'Không có lịch nào được ẩn.']
    if result['skipped']:
        reasons = [result['labels'].get(ident, ident)+': '+reason for ident, reason in result['skipped'].items()]
        parts.append(f'Giữ lại {len(reasons)} lịch: '+'; '.join(reasons[:5])+(' …' if len(reasons) > 5 else ''))
    if result.get('pull'):
        parts.append(result['pull']['message'])
        if result['pull']['not_armed']:
            items = result['pull']['not_armed']
            parts.append(f'{len(items)} bài chưa bật lại được, xem ở tab Lịch đăng: '+'; '.join(items[:5])+(' …' if len(items) > 5 else ''))
    return ' '.join(parts)
