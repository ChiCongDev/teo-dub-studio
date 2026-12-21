"""Optional reporting only. All SQLite connections opened here are read-only."""
import datetime as dt
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path


def read(path, query, args=()):
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=0.2)) as db:
        db.row_factory = sqlite3.Row
        return db.execute(query, args).fetchall()


def inventory(data, folder):
    policies = read(folder/'ai-planning.sqlite3', 'SELECT account_id,page_key,config FROM policies')
    if not policies:
        return {}
    used = defaultdict(set)
    for a,p,k in read(folder/'schedules.sqlite3','SELECT account_id,page_key,source_key FROM schedules'):
        used[a,p].add(k)
    for a,p,doc in read(folder/'content-plans.sqlite3','SELECT account_id,page_key,document FROM plans'):
        used[a,p].update(i.get('video_key') for i in json.loads(doc)['items'])
    stock, cache = {}, {}
    for a,p,raw in policies:
        try:
            ids = json.loads(raw)['campaigns']
            if not ids:
                continue
            keys = set()
            for cid in ids:
                if not isinstance(cid,str) or Path(cid).name != cid or cid in ('','.','..'):
                    raise ValueError()
                if cid not in cache:
                    manifest = json.loads((data/'campaigns'/cid/'campaign.json').read_text(encoding='utf-8'))
                    if manifest['id'] != cid or manifest.get('archived_at'):
                        raise ValueError()
                    dest = Path(manifest['output_dir']).resolve()
                    ready = set()
                    for item in manifest['items'][:1000]:
                        if item.get('status') != 'completed' or item.get('no_post'):
                            continue
                        video = Path(item['outputs']['video']).resolve()
                        if (video.is_relative_to(dest) and video.suffix.lower() in {'.mp4','.mov'}
                                and video.is_file() and video.stat().st_size):
                            ready.add(f"{cid}:{item['number']}")
                    cache[cid] = ready
                keys.update(cache[cid])
            stock[a,p] = len(keys - used[a,p])
        except (ValueError, KeyError, OSError, TypeError, AttributeError):
            continue  # Missing or unreadable source means unknown, not zero.
    return stock


def reason(label, message):
    text = (str(label or '')+' '+str(message or '')).casefold()
    for code, words in enumerate((
        ('đăng nhập', 'login', 'checkpoint'),
        ('trước khi bấm', 'trước lúc bấm', 'trước khi đăng'),
        ('không thấy bài', 'không tìm thấy bài', 'mất bài', 'chưa thấy trên page',
         'facebook chưa có bài này', 'facebook không còn bài này'),
        ('hết thời gian', 'quá thời gian', 'timeout', 'timed out'),
        ('mất kết nối', 'lỗi mạng', 'network'),
        ('không tìm thấy video', 'thiếu video', 'không còn tệp'),
        ('menu tài khoản', 'chuyển trang', 'chuyển page'),
        ('giới hạn', 'hạn chế', 'bị chặn'),
    ), 1):
        if any(word in text for word in words):
            return code
    return 0


def collect(data_dir, today):
    from teodub.page_schedule import PageScheduleStore
    from teodub.page_post_look import label as look
    from teodub.page_schedule_facebook import label as facebook
    from teodub.page_schedule_recovery import attempt_label, STOPPED_BEFORE_PUBLISH
    from teodub.stats_share import counts_of, posts_today_text
    store = PageScheduleStore(data_dir)
    # The activity reader normally initializes tables. Override only this private instance.
    from contextlib import contextmanager
    @contextmanager
    def readonly():
        with closing(sqlite3.connect(store.activity.path.as_uri()+'?mode=ro', uri=True, timeout=.2)) as db:
            db.row_factory = sqlite3.Row
            yield db
    store.activity.database = readonly
    start = dt.datetime.combine(today, dt.time())
    rows = read(store.path, 'SELECT id,account_id,page_key,post_id,due_at,state,phase,attempted_at,message,source '
                'FROM schedules WHERE due_at>=? AND due_at<? ORDER BY due_at,created_at',
                ((start-dt.timedelta(days=59)).timestamp(), (start+dt.timedelta(days=2)).timestamp()))
    groups = defaultdict(list)
    for raw in rows:
        row = dict(raw)
        instant = dt.datetime.fromtimestamp(row['due_at'])
        special = look(store,row) or facebook(store,row) or attempt_label(store,row)
        counts = counts_of(posts_today_text([row],row['due_at'],row['due_at']+1,lambda _: special))
        if 1 not in counts:
            continue
        slot = counts.index(1)
        src = json.loads(row['source'])
        number = src.get('number') if isinstance(src,dict) else None
        video = number if type(number) is int and 0 < number <= 9999999 else 0
        code = (2 if special == STOPPED_BEFORE_PUBLISH else reason(special,row['message'])) if slot == 1 else 0
        groups[row['account_id'],row['page_key']].append([
            (instant.date()-today).days, instant.hour*60+instant.minute, slot, video, code])
    try:
        stock = inventory(Path(data_dir),store.path.parent)
    except Exception:
        stock = {}
    return groups, stock


def enrich(snapshot, keys, data_dir, today, limit):
    groups, stock = collect(data_dir,today)
    size = len(json.dumps(snapshot,ensure_ascii=False,separators=(',',':')).encode())
    additions = []
    for page,key in zip(snapshot['trang'],keys):
        events = groups.get(key,[])
        if len(events) > 10000:
            continue
        # The scheduler can update while the two independent reads run. Keep the original
        # totals and withhold detail for that Page until a consistent reading is available.
        if 'dh' in page:
            counts = [0,0,0]
            for offset,_,slot,_,_ in events:
                if offset == 0:
                    counts[slot] += 1
            if counts != page['dh']['n']:
                continue
        extra = {'events':events}
        if key in stock:
            extra['left'] = stock[key]
        size += len(json.dumps(extra,separators=(',',':'))) + len(',"ops":')
        if size > limit:
            return  # Never displace the original snapshot or partially report a day.
        additions.append((page,extra))
    for page,extra in additions:
        page['ops'] = extra
