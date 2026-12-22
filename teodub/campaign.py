"""Persistent serial campaigns. Each video retains its own immutable pipeline job."""
import argparse
import hashlib
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

from teodub.common import atomic_json, hash_file, protect_worker
from teodub.downloaders.video_download import share_url
from teodub.pipeline import _job_lock
from teodub.wording import validate_wording

DONE = {'completed', 'review_required'}
EXCLUDED = 'excluded'  # 04/11/2026 (owner): a video the owner marked "Loại trừ"; never dubbed or subtitled, does not hold the link back.
EXCLUDE_REQUESTS = 'exclude-*.json'  # Left by the desktop while the link's worker runs; the worker marks the videos between two videos.
CONFIG_KEYS = ('voice_provider', 'voice', 'reference_audio', 'reference_sha256',
               'reading_style', 'voice_speed', 'speed', 'original_gain', 'voice_gain',
               'asr_model', 'translation_model', 'translation_effort', 'tts_model',
               'burn_subtitles', 'subtitle_color', 'subtitle_weight', 'subtitle_size', 'subtitle_box', 'wording',
               'drive_upload', 'drive_data_dir', 'subtitle_clean', 'remove_original_voice',
               'keep_sound_without_speech')


REDO_TRIES = 3  # Owner 16/11/2026: a remake that fails is tried again at once, 3 tries in all; then the video is dropped for good.
STOP_WORDS = ('hạn mức', 'quota', 'usage limit', 'rate limit', 'đăng nhập', 'login', 'credits')  # A pause, not the video's fault.
REDO_REQUESTS = 'redo-*.json'  # 05/11/2026 (owner): "make this finished video again with the link's newest voice".
PRIORITY_REQUESTS = 'first-*.json'  # 13/11/2026 (owner): "Chạy video đã chọn": these videos go first (see mark_selected).
REDO_KEEP = ('outputs', 'message', 'completed_at', 'execution_job', 'execution_config_sha256', 'settings_version', 'google_drive')


def should_process(item, *, retry_failed=False):
    """One selection rule shared by the worker and its read-only GUI preview."""
    if item['status'] == 'completed' and item.get('redo'):
        return True  # A finished video asked to be made again: it stays "completed" (with its old output) until the new one is ready.
    return (item['status'] not in DONE and item['status'] != EXCLUDED
            and (retry_failed or item['status'] != 'failed' or item.get('retry_once') is True))


def likes_of(row):
    value = row.get('likes')
    return value if type(value) is int and value >= 0 else None


def likes_first(rows):
    """Most liked first; a row without a known count goes after the others; ties keep their order (a stable sort)."""
    return sorted(rows, key=lambda row: (likes_of(row) is None, -(likes_of(row) or 0)))


def run_order(manifest):
    """03/11/2026 (owner): the order videos are picked in. `order: likes` = most liked first WITHOUT renumbering: numbers, job
    folders, outputs and Page schedules stay tied to their Video number, only the picking order changes."""
    items = manifest['items']
    return likes_first(items) if manifest.get('order') == 'likes' else items


def picking_order(directory, manifest):
    """06/11/2026 (owner): the videos in the order a worker takes them, ONE AT A TIME so the order is looked at again before every
    video: finished videos waiting to be made again whose Page schedule is soonest first (by due time), then the link's usual
    `run_order`. Each video is given once per run. `manifest` is edited in place by the caller, so videos marked for a redo while
    the link runs are seen here too."""
    taken, again = set(), set()
    while True:
        absorb_redo(directory, manifest)  # A redo asked for while the link runs is part of the order for the very next video.
        absorb_priority(directory, manifest)  # 13/11/2026: so is a "Chạy video đã chọn" asked for while the link runs.
        chosen = chosen_items(manifest)
        try:
            from teodub.campaign_redo import redo_priority
            first = redo_priority(directory, manifest)
        except Exception:  # The schedules cannot be read: the usual order, never a stopped link.
            first = []
        urgent = {item['number'] for item in first}|{item['number'] for item in chosen}
        item = next((item for item in [*chosen, *first, *(x for x in run_order(manifest) if x['number'] not in urgent)]
                     if item['number'] not in taken or (item.get('redo') and item['number'] not in again)), None)
        if item is None:
            return
        if item['number'] in taken:  # 22/11/2026: finished in this run with older settings, now to be made again: once more.
            again.add(item['number'])
        taken.add(item['number'])
        yield item


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


# Thử lại video lỗi on a link's tab (owner 24/10/2026) also works while links take turns: the desktop writes a
# request, and the worker, the only writer of campaign.json, marks those failed videos `retry_once` when the campaign
# next runs. A marked video is picked like a pending one; the mark goes when it starts, so it is tried once.
RETRY_REQUESTS = 'retry-*.json'


def request_retry(directory):
    """Ask for one more try of every video of this campaign that has failed now; returns how many."""
    directory = Path(directory)
    numbers = sorted(item['number'] for item in read_json(directory/'campaign.json')['items'] if item['status'] == 'failed')
    if numbers:
        atomic_json(directory/f'retry-{uuid.uuid4().hex}.json', dict(videos=numbers))
    return len(numbers)


def requested_retries(directory, paths=None):
    """Video numbers asked for one more try that the worker has not marked yet."""
    numbers = set()
    for path in sorted(Path(directory).glob(RETRY_REQUESTS)) if paths is None else paths:
        try:
            videos = None if path.is_symlink() else read_json(path).get('videos')
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(videos, list):
            numbers.update(number for number in videos if type(number) is int)
    return numbers


WAITING_SOURCE = 'Chờ nguồn tải'
WAIT_FALLBACK_S = 30*60  # With no download service paused as a whole, the waiting video is tried again after this.
# Campaigns in turns (owner 23/10/2026): one video of each campaign, then the next campaign. A campaign that has
# had its turn rests with this message; the desktop asks a running campaign to hand over with ROTATION_REQUEST,
# which it honours only between two videos.
ROTATION_WAIT = 'Đang chạy xen kẽ với chiến dịch khác; chờ tới lượt.'
ROTATION_REQUEST = 'rotation.request'


def _source_retry_at(now=None):
    """When to try a waiting video again: the first moment one of the paused download services is usable again.

    Services that failed only for that video are not paused, so they cannot say when; the video then simply waits
    WAIT_FALLBACK_S.
    """
    from teodub.downloaders.download_provider_registry import PROVIDERS
    from teodub.downloaders.provider_health import ProviderHealth
    now = time.time() if now is None else now
    health = ProviderHealth()
    paused = [state[0] for state in (health.unavailable(service.id, now) for service in PROVIDERS) if state]
    return min(paused) if paused else now+WAIT_FALLBACK_S


def auto_resume_due(manifest, now):
    """A campaign paused only because no download service worked, once the wait is over."""
    after = manifest.get('resume_after')
    return (manifest.get('status') == 'paused' and not manifest.get('archived_at')
            and type(after) in (int, float) and math.isfinite(after) and after <= now)


MAX_CAMPAIGN_VIDEOS = 10000  # Owner 29/10/2026 (was 1.000).
CREATE_PROGRESS_EVERY = 250  # Videos between two progress reports while a campaign is being saved.


def parse_links(text):
    text = re.sub(r'\[[^\]]*\]\((https?://[^\s)]+)\)', r'\1', text)
    urls = re.findall(r'https?://[^\s<>"\u3000]+', text)
    result, seen = [], set()
    for raw in urls:
        url = share_url(raw)
        if url not in seen:
            seen.add(url)
            result.append(dict(url=url, title=''))
    if not result:
        raise ValueError('Dán ít nhất một link video Douyin/TikTok.')
    if len(result) > MAX_CAMPAIGN_VIDEOS:
        raise ValueError('Mỗi chiến dịch tối đa 10.000 video; chia thành nhiều chiến dịch.')
    return result


def safe_name(value):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', value)
    return ' '.join(value.split()).strip(' .')[:55] or 'Chien dich'


def is_running(directory):
    directory = Path(directory)
    if not directory.exists():
        return False
    try:
        with _job_lock(directory):
            return False
    except (OSError, ValueError):
        return True


def mark_excluded(manifest, numbers, restore=False):
    """04/11/2026 (owner): mark these videos Loại trừ (or bring them back with restore=True). Edits `manifest` in place and
    returns the numbers that changed. A finished video is never dubbed again: it only gets (or loses) `no_post`, "Không đăng",
    which Page posting honours. A running one is marked only by a caller that knows no worker has it (the desktop holding the
    lock, or a worker between two videos)."""
    wanted, changed, remade = {number for number in numbers if type(number) is int}, [], 0
    stamp = datetime.now().astimezone().isoformat(timespec='seconds')
    for item in manifest['items']:
        if item['number'] not in wanted:
            continue
        if restore:
            if item['status'] == EXCLUDED:
                item.update(status='pending', message='Chờ xử lý (đã bỏ loại trừ)')
                item.pop('excluded_at', None)
                changed.append(item['number'])
                remade += 1
            elif item.get('no_post'):  # A finished video: only its "Không đăng" mark goes; nothing is made again.
                item.pop('no_post')
                changed.append(item['number'])
        elif item['status'] in DONE:
            if not item.get('no_post'):  # 04/11/2026: finished but never posted. The output stays; Page posting skips it.
                item['no_post'] = stamp
                changed.append(item['number'])
        elif item['status'] != EXCLUDED:
            item.update(status=EXCLUDED, message='Đã loại trừ: không lồng tiếng hay Vietsub video này.', excluded_at=stamp)
            item.pop('retry_once', None)
            changed.append(item['number'])
    if changed and manifest.get('status') != 'running':
        everything = all(x['status'] in DONE or x['status'] == EXCLUDED for x in manifest['items'])
        if not restore and everything:
            manifest['status'], manifest['message'] = 'completed', 'Đã hoàn tất: các video còn lại đã xong hoặc được loại trừ.'
        elif restore and remade and manifest.get('status') == 'completed':
            manifest['status'], manifest['message'] = 'paused', f'Đã bỏ loại trừ {remade} video; bấm Chạy để làm tiếp.'
    return changed


def absorb_exclusions(directory, manifest):
    """Apply the requests the desktop left while this campaign's worker ran (`exclude-*.json`), then save the manifest and only
    after that remove them (a crash in between applies them again, no harm). Returns the numbers that changed."""
    changed = []
    paths = sorted(Path(directory).glob(EXCLUDE_REQUESTS))
    for path in paths:
        try:
            request = read_json(path)
            changed += mark_excluded(manifest, request.get('numbers', []), restore=request.get('action') == 'restore')
        except (OSError, ValueError, AttributeError, TypeError):
            continue  # A damaged request is dropped below; nothing is marked from it.
    if changed:
        atomic_json(Path(directory)/'campaign.json', manifest)
    for path in paths:
        path.unlink(missing_ok=True)
    return changed


def remake_failed(result, stop):
    """A remake that came back as a plain failure (not Dừng, a restart, an AI quota or a login): worth another try."""
    if stop.exists():
        return False
    if not isinstance(result, dict) or result.get('status') not in DONE | {'failed', 'cancelled'}:
        return True
    if result['status'] in DONE:
        return not result.get('outputs')  # Finished but with nothing made: a failure too.
    return result['status'] == 'failed' and not any(word in str(result.get('message') or '').lower() for word in STOP_WORDS)


def mark_redo(manifest, numbers):
    """05/11/2026 (owner): ask for these FINISHED videos to be made again (with the link's newest saved settings, in a new
    revision job: the downloaded video and the Vietnamese lines are reused, so no download and no AI call). A video stays
    `completed` with its old output while it is made again; `redo` keeps what to put back if the new one does not finish. Edits
    `manifest` in place and returns the numbers marked. A video marked Không đăng, not finished, or already asked for is skipped."""
    wanted, changed = {number for number in numbers if type(number) is int}, []
    stamp = datetime.now().astimezone().isoformat(timespec='seconds')
    for item in manifest['items']:
        if (item['number'] in wanted and item['status'] == 'completed' and item.get('outputs')
                and not item.get('no_post') and not item.get('redo') and not item.get('redo_dropped')):
            item['redo'] = dict(at=stamp, previous={key: item[key] for key in REDO_KEEP if key in item})
            item.pop('redo_failed', None)
            changed.append(item['number'])
    if changed and manifest.get('status') in ('completed', 'needs_attention'):
        manifest['status'], manifest['message'] = 'paused', f'Đã xếp {len(changed)} video làm lại bằng giọng mới; bấm Chạy để làm.'
    return changed


def finish_redo(item, result):
    """The new version is ready: it replaces the old output. What the old output was is kept in `redone` (Page schedules that
    have not been sent follow the new file; see page_schedule_redo)."""
    redo = item.pop('redo')
    item.pop('redo_failed', None)
    item['redone'] = dict(at=datetime.now().astimezone().isoformat(timespec='seconds'),
                          previous_outputs=redo['previous'].get('outputs', {}))
    item.update(status='completed', message=str(result.get('message') or ''), outputs=result.get('outputs', {}))
    if result.get('google_drive') is not None:
        item['google_drive'] = result['google_drive']


def restore_redo(item, reason):
    """The new version did not finish: the old finished video comes back exactly as it was, with the reason noted."""
    redo = item.pop('redo')
    for key in REDO_KEEP:
        if key in redo['previous']:
            item[key] = redo['previous'][key]
        else:
            item.pop(key, None)
    item['status'] = 'completed'
    item['redo_failed'] = dict(at=datetime.now().astimezone().isoformat(timespec='seconds'), message=reason[:500])


def drop_redo(item, reason, tries):
    """Owner 16/11/2026: the remake failed `tries` times in a row. The video is dropped for good: never made again, never posted
    (its Page schedule is removed by the schedule controller, see page_schedule_voice). The old finished files stay on disk."""
    redo = item.pop('redo')
    for key in REDO_KEEP:
        if key in redo['previous']:
            item[key] = redo['previous'][key]
        else:
            item.pop(key, None)
    item.pop('redo_failed', None)
    item['status'] = 'completed'
    item['redo_dropped'] = dict(at=datetime.now().astimezone().isoformat(timespec='seconds'), tries=tries, message=reason[:500])


def hold_redo(item, reason):
    """Owner 12/11/2026: a remake that was STOPPED (Dừng, "Khởi động lại, giữ công việc", an AI quota or a login) is not the video's
    fault: the old finished video comes back as it was (as in `restore_redo`) but the video stays asked for, so the next run makes
    it again, from the steps its revision job already kept."""
    redo = item['redo']
    for key in REDO_KEEP:
        if key in redo['previous']:
            item[key] = redo['previous'][key]
        else:
            item.pop(key, None)
    item['status'] = 'completed'
    redo['stopped'] = dict(at=datetime.now().astimezone().isoformat(timespec='seconds'), message=reason[:500])


def absorb_redo(directory, manifest):
    """Apply the redo requests the desktop left while this campaign's worker ran, as `absorb_exclusions` does."""
    changed = []
    paths = sorted(Path(directory).glob(REDO_REQUESTS))
    for path in paths:
        try:
            changed += mark_redo(manifest, read_json(path).get('numbers', []))
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    if changed:
        atomic_json(Path(directory)/'campaign.json', manifest)
    for path in paths:
        path.unlink(missing_ok=True)
    return changed


def chosen_numbers(manifest):
    """The video numbers waiting at the front of the line ("Chạy video đã chọn"), in the order they were chosen."""
    found = manifest.get('priority')
    return [number for number in found if type(number) is int] if isinstance(found, list) else []


def chosen_items(manifest):
    """The chosen videos that still need work, in order. A number that no longer needs work is dropped from the list (in place)."""
    by_number = {item['number']: item for item in manifest['items']}
    keep = [number for number in chosen_numbers(manifest) if number in by_number and should_process(by_number[number])]
    if keep != manifest.get('priority'):
        if keep:
            manifest['priority'] = keep
        else:
            manifest.pop('priority', None)
    return [by_number[number] for number in keep]


def settle_priority(manifest, item):
    """A chosen video leaves the front of the line when it needs no more work (finished, or failed): a stop keeps it there."""
    chosen = chosen_numbers(manifest)
    if item['number'] in chosen and not should_process(item):
        if len(chosen) > 1:
            manifest['priority'] = [number for number in chosen if number != item['number']]
        else:
            manifest.pop('priority', None)


def mark_selected(manifest, numbers):
    """13/11/2026 (owner): put these videos first, whatever they are, and prepare each one the way its state asks: a failed one gets
    one more try (`retry_once`), an excluded one is brought back, a finished one is asked to be made again with the link's current
    config (`mark_redo`: the old output stays until the new one is ready). A pending, stopped or interrupted one needs nothing.
    Skipped here (never marked): a finished video marked Không đăng, one that needs approval, and a number the link does not have.
    A finished video that was already sent to a Page is refused by the desktop's plan before it gets here. Edits `manifest` in
    place, puts the chosen ones at the front of `priority` (the newest request first) and returns them."""
    chosen, was = [], manifest.get('status')
    for number in dict.fromkeys(number for number in numbers if type(number) is int):
        item = next((x for x in manifest['items'] if x['number'] == number), None)
        if item is None:
            continue
        status = item['status']
        if status == EXCLUDED:
            mark_excluded(manifest, [number], restore=True)
        elif status == 'failed':
            item['retry_once'] = True
        elif status == 'completed':
            if item.get('no_post') or not (item.get('redo') or mark_redo(manifest, [number])):
                continue
        elif status in DONE:
            continue
        chosen.append(number)
    if chosen:
        manifest['priority'] = chosen+[number for number in chosen_numbers(manifest) if number not in chosen]
        if was in ('completed', 'needs_attention'):  # (mark_redo may already have paused it, with its own words)
            manifest['status'] = 'paused'
            manifest['message'] = f'Đã xếp {len(chosen)} video chạy trước theo yêu cầu; bấm Chạy để làm.'
    return chosen


def absorb_priority(directory, manifest):
    """Apply the "Chạy video đã chọn" requests the desktop left while this campaign's worker ran, as `absorb_redo` does."""
    changed = []
    paths = sorted(Path(directory).glob(PRIORITY_REQUESTS))
    for path in paths:
        try:
            changed += mark_selected(manifest, read_json(path).get('numbers', []))
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    if changed:
        atomic_json(Path(directory)/'campaign.json', manifest)
    for path in paths:
        path.unlink(missing_ok=True)
    return changed


def totals(manifest):
    items = manifest['items']
    excluded = sum(x['status'] == EXCLUDED for x in items)
    return dict(total=len(items)-excluded, excluded=excluded, no_post=sum(bool(x.get('no_post')) for x in items),
                completed=sum(x['status'] in DONE for x in items),
                failed=sum(x['status'] == 'failed' for x in items),
                running=sum(x['status'] == 'running' for x in items),
                waiting=sum(x['status'] in ('pending', 'cancelled') for x in items))


def create_campaign(data_dir, name, records, settings, original_dir, output_dir, discovery=None, *, prevent_duplicates=False,
                    progress=None, order=None):
    """Serialize GUI creation and reuse an identical, recently created campaign."""
    from teodub.drive_delivery import drive_delivery_settings
    settings = dict(settings, wording=validate_wording(settings),
                    drive_upload=drive_delivery_settings(settings, data_dir))
    if settings['drive_upload']['enabled']:
        settings['drive_data_dir'] = str(Path(data_dir).resolve())
    if not prevent_duplicates:
        return _create_campaign(data_dir, name, records, settings, original_dir, output_dir, discovery, progress, order)
    records = list(records)
    request = dict(name=name.strip(), records=records,
                   settings={key: settings[key] for key in CONFIG_KEYS if key in settings},
                   original_dir=str(Path(original_dir).resolve()), output_dir=str(Path(output_dir).resolve()),
                   discovery=discovery)
    if order:
        request['order'] = order
    fingerprint = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
    lock = Path(data_dir).resolve()/'campaign-creation'
    lock.mkdir(parents=True, exist_ok=True)
    with _job_lock(lock):
        for path in (Path(data_dir).resolve()/'campaigns').glob('*/campaign.json'):
            try:
                old = read_json(path)
                age = (datetime.now()-datetime.fromisoformat(old['created_at'])).total_seconds()
                if (old.get('creation_fingerprint') == fingerprint and old.get('name') == name.strip() and not old.get('archived_at')
                        and old.get('status') == 'ready' and 0 <= age <= 15):
                    return path.parent
            except (OSError, ValueError, KeyError, TypeError):
                continue
        directory = _create_campaign(data_dir, name, records, settings, original_dir, output_dir, discovery, progress, order)
        manifest = read_json(directory/'campaign.json')
        manifest['creation_fingerprint'] = fingerprint
        atomic_json(directory/'campaign.json', manifest)
        return directory


def _create_campaign(data_dir, name, records, settings, original_dir, output_dir, discovery=None, progress=None, order=None):
    """Create only local records; never start paid/network/model work here. order='likes' numbers the videos most liked first."""
    if not name.strip():
        raise ValueError('Đặt tên chiến dịch trước.')
    for value in (original_dir, output_dir):
        if not value or not Path(value).is_absolute():
            raise ValueError('Chọn đầy đủ thư mục video gốc và video lồng tiếng.')
    unique, seen = [], set()
    for row in records:
        url = share_url(row['url'])
        if url not in seen:
            unique.append(dict(url=url, title=str(row.get('title', ''))[:300]))
            if likes_of(row) is not None:
                unique[-1]['likes'] = likes_of(row)
            seen.add(url)
    if order == 'likes':
        unique = likes_first(unique)
    if not unique or len(unique) > MAX_CAMPAIGN_VIDEOS:
        raise ValueError('Chiến dịch cần từ 1 đến 10.000 video.')
    from teodub.ai_models import validate_models
    from teodub.subtitle_style import validate_subtitle_style
    from teodub.tts import selection_options, validate_selection
    from teodub.audio_mix import validate_audio_mix, validate_keep_sound, validate_voice_removal
    validate_audio_mix(settings)
    validate_voice_removal(settings)
    validate_keep_sound(settings)
    from teodub.subtitle_clean import validate_clean
    validate_clean(settings)
    validate_models(settings)
    validate_subtitle_style(settings)
    validate_selection(settings['voice'], **selection_options(settings))
    from teodub.drive_delivery import drive_delivery_settings
    settings = dict(settings, wording=validate_wording(settings),
                    drive_upload=drive_delivery_settings(settings, data_dir))
    if settings['drive_upload']['enabled']:
        settings['drive_data_dir'] = str(Path(data_dir).resolve())
    ident = uuid.uuid4().hex
    directory = Path(data_dir).resolve()/'campaigns'/ident
    directory.mkdir(parents=True, exist_ok=False)
    date = datetime.now().strftime('%d-%m-%Y')
    folder = safe_name(name)+'_'+date+'_'+ident[:8]
    originals, outputs = Path(original_dir).resolve()/folder, Path(output_dir).resolve()/folder
    if originals == outputs:
        originals, outputs = originals/'Video goc', outputs/'Video long tieng'
    snapshot = {key: settings[key] for key in CONFIG_KEYS if key in settings}
    items = []
    for number, row in enumerate(unique, 1):
        job = directory/'jobs'/f'{number:04}'
        basename = f'Video {number}_{date}'
        config = dict(snapshot, mode='full', directory=str(job), stop_file=str(job/'stop.request'),
                      input=row['url'], subtitles=None, original_dir=str(originals),
                      output_dir=str(outputs), campaign_basename=basename)
        atomic_json(job/'config.json', config)
        items.append(dict(number=number, title=row['title'], url=row['url'], config_sha256=hash_file(job/'config.json'),
                          job=str(job), status='pending', message='Chờ xử lý', outputs={}))
        if 'likes' in row:
            items[-1]['likes'] = row['likes']
        if progress is not None and number % CREATE_PROGRESS_EVERY == 0:
            progress(number, len(unique))
    manifest = dict(schema=1, id=ident, name=name.strip(), created_at=datetime.now().isoformat(),
                    original_dir=str(originals), output_dir=str(outputs), settings=snapshot,
                    discovery=discovery, status='ready', items=items)
    atomic_json(directory/'campaign.json', manifest)
    (directory/'links.txt').write_text('\n'.join(row['url'] for row in unique)+'\n', encoding='utf-8')
    return directory


def child_command(config):
    if getattr(sys, 'frozen', False):
        prefix = [sys.executable]
    else:
        prefix = [sys.executable, '-X', 'utf8', '-B', str(Path(__file__).resolve().parents[1]/'launch.py')]
    return prefix+['--worker', '--config', str(config)]


def run_child(config_path, stop):
    job = config_path.parent
    config = read_json(config_path)
    if Path(config['directory']).resolve() != job.resolve() or Path(config['stop_file']).resolve() != job/'stop.request':
        raise ValueError('Phiên video không khớp chiến dịch.')
    # Do not relaunch while an orphan child still owns the job lock.
    if is_running(job):
        raise ValueError('Video vẫn đang xử lý ở tiến trình khác. Chờ rồi bấm Tiếp tục.')
    (job/'stop.request').unlink(missing_ok=True)
    # Clear the prior status before launch so a crash cannot masquerade as success.
    atomic_json(job/'result.json', dict(status='running', message='Đang khởi động video.'))
    with (job/'worker.log').open('ab') as log:
        process = subprocess.Popen(child_command(config_path), cwd=str(job), stdout=log, stderr=log,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        stopping = None
        try:
            while process.poll() is None:
                if stop.exists():
                    (job/'stop.request').touch()
                    stopping = stopping or time.monotonic()
                    if time.monotonic()-stopping > 12:
                        process.terminate()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            process.kill()
                        process.wait(timeout=3)
                        break
                time.sleep(.25)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
    try:
        result = read_json(job/'result.json')
    except (OSError, ValueError):
        result = {}
    if result.get('status') not in DONE | {'failed', 'cancelled'}:
        code = process.poll()
        result = dict(status='cancelled' if stop.exists() else 'failed',
                      message=('Đã nhận yêu cầu Dừng. Có thể tiếp tục các bước đã lưu.' if stop.exists()
                               else f'Phiên video kết thúc nhưng chưa có kết quả hợp lệ (mã thoát: {code}). '
                                    'Chưa xác định nguyên nhân; xem nhật ký video trước khi thử lại.'))
    return result


def run_campaign(directory, retry_failed=False, runner=None):
    directory = Path(directory).resolve()
    # All campaigns in this data directory share one execution lane.
    execution = directory.parent.parent/'execution'
    execution.mkdir(parents=True, exist_ok=True)
    with _job_lock(execution):
        return _run_campaign_locked(directory, retry_failed, runner)


class _StopRequests:
    """A batch stop and the ordinary campaign stop both cancel the current child."""
    def __init__(self, local, external):
        self.local, self.external = local, external

    def exists(self):
        return self.local.exists() or self.external.exists()

    def touch(self):
        self.local.touch()


def _run_campaign_locked(directory, retry_failed=False, runner=None, *, external_stop=None, max_videos=None,
                         verify_done=True):
    """Internal entry for a supervisor that already holds the shared execution lock.

    max_videos ends the campaign's turn after that many videos (a rotation); verify_done=False skips re-checking
    finished videos that this rotation already checked on the campaign's first turn. The result then carries
    turn_over=True and the campaign rests as paused with ROTATION_WAIT.
    """
    directory = Path(directory).resolve()
    runner = runner or run_child
    processed, turn_over, rest = 0, False, None
    with _job_lock(directory):
        manifest = read_json(directory/'campaign.json')
        if manifest.get('archived_at'):
            raise ValueError('Chiến dịch đã xóa khỏi danh sách. Khôi phục chiến dịch trước khi chạy.')
        local_stop = directory/'stop.request'
        local_stop.unlink(missing_ok=True)
        stop = _StopRequests(local_stop, Path(external_stop)) if external_stop is not None else local_stop
        requests = sorted(directory.glob(RETRY_REQUESTS))
        retry = requested_retries(directory, requests)
        for item in manifest['items']:
            if item['number'] in retry and item['status'] == 'failed':
                item['retry_once'] = True
        manifest['status'] = 'running'
        manifest.pop('message', None)
        manifest.pop('resume_after', None)
        manifest.pop('resume_retry_failed', None)
        atomic_json(directory/'campaign.json', manifest)
        for path in requests:  # Only after the marks are saved: a crash before this marks them again, no harm.
            path.unlink(missing_ok=True)
        atomic_json(directory/'campaign-runtime.json', dict(future_settings=1))
        try:
            absorb_exclusions(directory, manifest)
            absorb_redo(directory, manifest)
            for item in picking_order(directory, manifest):
                if stop.exists():
                    break
                absorb_exclusions(directory, manifest)  # Loại trừ asked for while this link runs: before the next video starts.
                absorb_redo(directory, manifest)
                job = directory/'jobs'/f'{item["number"]:04}'
                if Path(item['job']).resolve() != job or job.is_symlink():
                    raise ValueError('Đường dẫn video trong chiến dịch không hợp lệ.')
                if hash_file(job/'config.json') != item['config_sha256']:
                    raise ValueError(f'Cấu hình Video {item["number"]} đã bị thay đổi; chưa chạy tiếp.')
                from teodub.campaign_settings import effective_job, prepare_next_job
                redoing = item['status'] == 'completed' and bool(item.get('redo'))
                if item['status'] in DONE and not redoing and not verify_done:
                    continue
                if item['status'] in DONE and not redoing:
                    job = effective_job(directory, item)
                    if item.get('execution_job') and hash_file(job/'config.json') != item.get('execution_config_sha256'):
                        raise ValueError('Cấu hình đã chạy của video hoàn tất bị thay đổi.')
                    state = read_json(job/'state.json')
                    rendered = state.get('rendered', {})
                    if not rendered.get('outputs') or rendered['outputs'] != item['outputs']:
                        raise ValueError(f'Thành phẩm Video {item["number"]} không khớp dữ liệu đã lưu.')
                    for key, path in rendered['outputs'].items():
                        if hash_file(path) != rendered['hashes'][key]:
                            raise ValueError(f'Thành phẩm Video {item["number"]} đã thay đổi; không ghi đè.')
                    if item['status'] == 'completed':
                        from teodub.drive_delivery import upload_completed_video
                        config = read_json(job/'config.json')
                        result = dict(status='completed', outputs=item['outputs'], message=item.get('message', ''))
                        try:
                            delivery = upload_completed_video(config, result, cancel=stop)
                        except Exception:
                            delivery = dict(state='failed', message='Chưa tiếp tục được tải Google Drive. Video đã xuất trên máy được giữ.')
                        if delivery is not None:
                            item['google_drive'] = delivery
                            # This is delivery-only resumption; keep original video
                            # timestamps, processing duration and rendered output.
                            atomic_json(directory/'campaign.json', manifest)
                    continue
                if not should_process(item, retry_failed=retry_failed):
                    continue
                # 07/11/2026 (owner): "Số video mỗi ngày" — enough videos today: rest until 0h. 10/11/2026 (owner): the number counts
                # the videos made again as well as the new ones, in the order the picking order gives them. A video already
                # running was never cut off.
                from teodub.campaign_daily import rest_for
                # 13/11/2026 (owner, "Chạy video đã chọn"): a video the owner chose runs now even when the day's number is reached; the
                # normal videos after it still follow the limit.
                # 22/11/2026 (owner): so does a video made again for a Page post that is already due (the post waits for it).
                from teodub.campaign_redo import overdue_redo
                rest = (None if item['number'] in chosen_numbers(manifest) or overdue_redo(directory, manifest, item)
                        else rest_for(directory, manifest))
                if rest is not None:
                    break
                # Another campaign's turn: never in the middle of a video, only before the next one starts. Only a
                # campaign running on its own (no supervisor) hands over on request.
                hand_over = external_stop is None and (directory/ROTATION_REQUEST).is_file()
                if (max_videos is not None and processed >= max_videos) or hand_over:
                    turn_over = True
                    break
                try:
                    job = prepare_next_job(directory, item)
                except Exception:
                    if redoing:
                        restore_redo(item, 'Chưa chuẩn bị được bản làm lại; giữ bản cũ.')
                        atomic_json(directory/'campaign.json', manifest)
                    raise
                if not redoing:  # A video made again stays "completed" with its old output until the new one is ready.
                    item.update(status='running', message='Đang tải và lồng tiếng')
                item.pop('retry_once', None)
                attempt_started = time.monotonic()
                item.setdefault('started_at', datetime.now().astimezone().isoformat(timespec='seconds'))
                item['last_attempt_started_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
                if not redoing:
                    item.pop('completed_at', None)
                atomic_json(directory/'campaign.json', manifest)
                tries = 0
                while True:
                    tries += 1
                    try:
                        result = runner(job/'config.json', stop)
                    except Exception as exc:
                        result = dict(status='failed', message=str(exc) or type(exc).__name__)
                    # Owner 16/11/2026: a remake that fails is tried again at once, 3 tries in all (one video for "Số video mỗi ngày").
                    if not (redoing and tries < REDO_TRIES and remake_failed(result, stop)):
                        break
                processed += 1
                previous_seconds = item.get('processing_seconds', 0)
                if type(previous_seconds) not in (int, float) or not math.isfinite(previous_seconds) or previous_seconds < 0:
                    previous_seconds = 0
                item['processing_seconds'] = round(previous_seconds+max(0, time.monotonic()-attempt_started), 3)
                item['last_attempt_finished_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
                if not isinstance(result, dict) or result.get('status') not in DONE | {'failed', 'cancelled'}:
                    result = dict(status='failed', message='Video chưa trả kết quả kết thúc hợp lệ. Kiểm tra rồi thử lại video lỗi.')
                if redoing:
                    reason = str(result.get('message') or '')
                    stopped = result['status'] == 'cancelled' or stop.exists() or (result['status'] != 'completed' and any(
                        value in reason.lower() for value in STOP_WORDS))
                    if result['status'] == 'completed' and result.get('outputs'):
                        finish_redo(item, result)
                        item['completed_at'] = item['last_attempt_finished_at']
                    elif stopped:  # Owner 12/11/2026: stopped, not failed: old video back, still to be made again next run.
                        hold_redo(item, reason or 'Đã dừng khi đang làm lại; giữ bản cũ, lần chạy sau làm tiếp.')
                    else:  # Owner 16/11/2026: failed every try: dropped for good; the link goes on with the next video.
                        drop_redo(item, f'{reason or "Bản làm lại chưa xong"} (đã thử {tries} lần)', tries)
                    settle_priority(manifest, item)
                    atomic_json(directory/'campaign.json', manifest)
                    if stopped:
                        manifest['status'] = 'paused'
                        manifest['message'] = reason or 'Đã dừng khi đang làm lại video bằng giọng mới; giữ bản cũ.'
                        break
                    continue
                if result['status'] in DONE:
                    item['completed_at'] = item['last_attempt_finished_at']
                    item['first_completed_at'] = item['completed_at']  # "Số video mỗi ngày" counts the day a video was first finished.
                item.update(status=result['status'], message=str(result.get('message') or ''), outputs=result.get('outputs', {}))
                if result.get('google_drive') is not None:
                    item['google_drive'] = result['google_drive']
                if item['status'] == 'completed':  # 22/11/2026: made with older settings while "làm lại" was asked: made again.
                    from teodub.campaign_redo import follow_after_finish
                    follow_after_finish(directory, manifest, item, job)
                # No download service is usable: not this video's fault, so no red error; wait and try it again.
                waiting_source = item['status'] == 'failed' and item['message'].startswith(WAITING_SOURCE)
                if waiting_source:
                    item['status'] = 'cancelled'
                if item['status'] == 'failed' and not item['message']:
                    item['message'] = 'Video xử lý thất bại; chưa có nguyên nhân được ghi. Mở chi tiết để kiểm tra nhật ký.'
                elif item['status'] == 'cancelled' and not item['message']:
                    item['message'] = ('Đã nhận yêu cầu Dừng. Các bước đã hoàn tất được giữ lại.' if stop.exists()
                                       else 'Bước xử lý đã bị ngắt; chưa xác định nguyên nhân. Có thể tiếp tục phần đã lưu.')
                settle_priority(manifest, item)
                atomic_json(directory/'campaign.json', manifest)
                # Pause on interruptions or account limits instead of failing the entire channel.
                text = item['message'].lower()
                if waiting_source:
                    manifest['resume_after'] = _source_retry_at()
                    # A wait during "Thử lại video lỗi" resumes as that same pass, so later failed videos are not skipped.
                    manifest['resume_retry_failed'] = bool(retry_failed)
                if item['status'] == 'cancelled' or (item['status'] == 'failed' and any(
                    value in text for value in ('hạn mức', 'quota', 'usage limit', 'rate limit', 'đăng nhập', 'login', 'credits'))):
                    manifest['status'] = 'paused'
                    manifest['message'] = item['message']
                    break
            else:
                manifest['status'] = ('completed' if all(x['status'] in DONE or x['status'] == EXCLUDED for x in manifest['items'])
                                      else 'needs_attention')
                if manifest['status'] == 'needs_attention':
                    manifest['message'] = 'Chiến dịch còn video lỗi. Chọn dòng lỗi để xem nguyên nhân; bấm Thử lại video lỗi khi đã xử lý.'
            if rest is not None and not stop.exists():
                manifest['status'] = 'paused'
                manifest['message'] = rest['message']
                manifest['resume_after'] = rest['until']  # The desktop and the rotation start it again from this, as for a source wait.
                manifest['resume_retry_failed'] = False
            elif turn_over and not stop.exists():
                manifest['status'] = 'paused'
                manifest['message'] = ROTATION_WAIT
            elif stop.exists() or manifest['status'] == 'running':
                manifest['status'] = 'paused'
                if stop.exists():
                    manifest['message'] = 'Đã nhận yêu cầu Dừng. Giữ tiến độ và các bước đã hoàn tất; bấm Chạy / Tiếp tục khi sẵn sàng.'
                elif not manifest.get('message'):
                    manifest['message'] = 'Chiến dịch bị gián đoạn; chưa xác định nguyên nhân. Kiểm tra nhật ký rồi bấm Chạy / Tiếp tục.'
        except Exception as exc:
            manifest['status'] = 'paused'
            manifest['message'] = str(exc) or type(exc).__name__
            turn_over = False
        atomic_json(directory/'campaign.json', manifest)
        (directory/'campaign-runtime.json').unlink(missing_ok=True)
        return dict(manifest, turn_over=True) if turn_over and manifest.get('message') == ROTATION_WAIT else manifest


def main(args=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', required=True)
    parser.add_argument('--retry-failed', action='store_true')
    args = parser.parse_args(args)
    protect_worker()
    result = run_campaign(args.directory, args.retry_failed)
    return 0 if result['status'] == 'completed' else 2
