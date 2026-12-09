"""Campaign folders the owner moved to another drive.

03/12/2026: the owner moved whole campaign folders out of <data>/campaigns to free drive C and left, at the old place,
a link (junction) with the same name that points to the new place (D:/TeoDubStudio-campaigns/<id>). Paths Tèo saved
before the move still start with the old place, while `resolve()` gives the new one, so exact comparisons failed:
"Video không thuộc chiến dịch đã lưu của Tèo" and finished videos of those campaigns could not be posted or scheduled.

Only the campaign folder itself may be such a link; folders inside it stay plain (callers keep their own checks).
Running, editing or removing a moved campaign is still refused by campaign_batch._campaign_path.
"""
from pathlib import Path
import re

CAMPAIGN_ID = re.compile(r'[0-9a-f]{32}')


def is_link(path):
    path = Path(path)
    return path.is_symlink() or path.is_junction()


def campaign_place(data_dir, directory):
    """(saved, real) for a campaign folder named directly in <data>/campaigns.

    `saved` is <data>/campaigns/<id>, the form Tèo saves in schedules; `real` is that folder, or for a moved campaign
    the folder its link points to, which must be an existing plain folder with the same <id> name.
    """
    given = Path(str(directory))
    root = Path(data_dir).resolve()/'campaigns'
    if not CAMPAIGN_ID.fullmatch(given.name) or given.parent.resolve() != root:
        raise ValueError('Video không thuộc chiến dịch đã lưu của Tèo.')
    saved = root/given.name
    if not is_link(saved):
        return saved, saved
    real = saved.resolve()
    if real.name != saved.name or is_link(real) or not real.is_dir():
        raise ValueError('Thư mục chiến dịch đã chuyển sang chỗ khác nhưng không khớp tên chiến dịch.')
    return saved, real


def same_place(saved, expected):
    """True when a path Tèo saved names `expected`: equal as written, or equal once a moved campaign's link is followed."""
    saved, expected = Path(str(saved)), Path(expected)
    if saved == expected:
        return True
    try:
        return saved.resolve() == expected.resolve()
    except (OSError, RuntimeError):
        return False
