"""Owner request, 24–26/11/2026: the "Hẹn giờ đăng trên Facebook…" and "Tắt hẹn giờ" buttons of the Quản lý Page tab.

This module also provides the one-line note for the chosen Page and the message window for the owner. The scheduling itself lives in
page_schedule_facebook. Nothing here clicks anything on Facebook: turning it on only saves the setting, and the scheduler sends the
block from its next look."""
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from teodub import page_schedule_facebook as fb
from teodub.page_schedule import LOCAL_TIME

TITLE = 'Hẹn giờ đăng trên Facebook'
LISTED = 14


def _when(stamp):
    from datetime import datetime
    return datetime.fromtimestamp(stamp, LOCAL_TIME).strftime('%H:%M %d/%m')


def _page(tab):
    page = tab.selected_page()
    if page is None:
        messagebox.showinfo(TITLE, 'Chọn một Page trong danh sách Fanpage trước, rồi bấm lại.', parent=tab)
    return page


def turn_on(tab):
    """Ask for the days, show what will be sent, and turn it on after the owner agrees. Returns True when it was turned on."""
    page = _page(tab)
    if page is None:
        return False
    controller = tab.get_page_scheduler()
    store = controller.store
    account_id, page_key, name = page['account_id'], page['id'], page['name']
    current = fb.entry(store, account_id, page_key)
    days = simpledialog.askinteger(
        TITLE, f'Page "{name}": hẹn trước bao nhiêu ngày? (gõ số từ 1 đến {fb.MAX_DAYS}, tính cả hôm nay)\n\n'
               'Ví dụ 3 = hôm nay, ngày mai và ngày kia. Hết đợt Tèo tự hẹn tiếp đợt mới, khoảng 1 tiếng trước bài đầu tiên của đợt.',
        parent=tab, minvalue=1, maxvalue=fb.MAX_DAYS, initialvalue=current.get('days') or 3)
    if days is None:
        return False
    try:
        result = fb.preview(store, account_id, page_key, days, running=set(controller.fb_runs))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        messagebox.showerror(TITLE, 'Chưa xem trước được: '+str(exc), parent=tab)
        return False
    if result['error']:
        messagebox.showerror(TITLE, result['error'], parent=tab)
        return False
    first, last = result['block']
    span = f'{first:%d/%m} → {last:%d/%m}'
    warning = ('\n\nLưu ý: video đã hẹn trên Facebook thì xóa, đổi giờ hay làm lại giọng trong Tèo KHÔNG đổi được bài trên Facebook '
               '(phải vào Facebook → Nội dung đã lên lịch).')
    odd = ('\nGiờ đăng không tròn 5 phút ('+', '.join(result['odd_times'])+') Facebook không cho hẹn: giờ đó Tèo tự đăng như cũ.'
           if result['odd_times'] else '')
    if result['short']:
        question = (f'Page "{name}": chưa đủ video để hẹn đợt {span} — cần {result["need"]}, mới có {result["have"]} video sẵn sàng '
                    f'(thiếu {result["short"]}).\n\nVẫn BẬT hẹn giờ? Bây giờ Tèo chưa hẹn gì; khi đủ video Tèo tự hẹn đợt này. '
                    'Trong lúc chờ, các lịch vẫn do Tèo tự đăng như cũ.'+odd+warning)
    elif not result['batch']:
        question = (f'Page "{name}": đợt {span} không còn giờ đăng nào để hẹn (đã qua, quá sát hoặc đã hẹn rồi).\n\n'
                    'Bật để Tèo tự hẹn các đợt sau?'+odd+warning)
    else:
        lines = '\n'.join(f'  {_when(at)} · {label}' for _, at, label in result['batch'][:LISTED])
        more = f'\n  … và {len(result["batch"])-LISTED} video nữa' if len(result['batch']) > LISTED else ''
        moved = len([ident for ident in result['assignments'] if ident not in {item[0] for item in result['batch']}])
        question = (f'Page "{name}": Tèo sẽ hẹn {len(result["batch"])} video lên Facebook (đợt {span}):\n{lines}{more}\n\n'
                    + (f'{moved} lịch khác của Page được dời giờ cho khớp (video chưa sẵn sàng lùi xuống sau đợt).\n' if moved else '')
                    + 'Tèo mở Chrome của tài khoản và gửi lần lượt từng video (khoảng 1–2 phút mỗi video, nghỉ 1 phút giữa hai video). '
                      'Facebook sẽ tự đăng đúng giờ, kể cả khi máy tắt.'+odd+warning+'\n\nĐồng ý?')
    if not messagebox.askyesno(TITLE, question, parent=tab):
        return False
    fb.enable(store, account_id, page_key, days)
    controller._facebook_tick(time.monotonic())  # Creates the scheduler when needed.
    if controller.facebook is not None:
        controller.facebook.wake()
    refresh_note(tab)
    tab.refresh_buttons()
    return True


def turn_off(tab):
    page = _page(tab)
    if page is None:
        return False
    controller = tab.get_page_scheduler()
    if not fb.entry(controller.store, page['account_id'], page['id']).get('enabled'):
        messagebox.showinfo(TITLE, f'Page "{page["name"]}" chưa bật hẹn giờ.', parent=tab)
        return False
    if not messagebox.askyesno(TITLE, f'Tắt hẹn giờ đăng trên Facebook cho Page "{page["name"]}"?\n\n'
                               'Bài đã hẹn trên Facebook vẫn được Facebook đăng (muốn hủy: vào Facebook → Nội dung đã lên lịch). '
                               'Tèo thôi hẹn tiếp và tự đăng các lịch còn lại như cũ, không đăng trùng giờ với bài đã hẹn.',
                               parent=tab):
        return False
    fb.disable(controller.store, page['account_id'], page['id'])
    if controller.facebook is not None:
        controller.facebook.stop_page(page['account_id'], page['id'])
    refresh_note(tab)
    tab.refresh_buttons()
    return True


def enabled(tab, page):
    try:
        return bool(page and fb.entry(tab.get_page_scheduler().store, page['account_id'], page['id']).get('enabled'))
    except Exception:
        return False


def refresh_note(tab):
    """The note line under the buttons, for the Page chosen in the list. Never raises."""
    try:
        page = tab.selected_page()
        store = tab.get_page_scheduler().store
        on = [item for item in fb.load(store)['pages'].values() if item.get('enabled')]
        count = f' (đang bật cho {len(on)} Page)' if on else ''
        if page is None:
            text = ('Hẹn giờ đăng trên Facebook: chọn một Page rồi bấm "Hẹn giờ đăng trên Facebook…"'+count+'.')
        else:
            text = f'Hẹn giờ Facebook — {page["name"]}: '+fb.note(store, page['account_id'], page['id'])+count
        if tab.facebook_schedule_note.get() != text:
            tab.facebook_schedule_note.set(text)
    except Exception:
        pass


def notice(tab, title, text):
    """A message window that does not stop Tèo (several Pages may report; each new one replaces the last)."""
    old = getattr(tab, 'facebook_schedule_window', None)
    try:
        if old is not None and old.winfo_exists():
            old.destroy()
    except tk.TclError:
        pass
    window = tk.Toplevel(tab)
    window.title(title)
    window.transient(tab.winfo_toplevel())
    window.resizable(False, False)
    frame = ttk.Frame(window, padding=16)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text=text, wraplength=520, justify='left').pack(anchor='w')
    ttk.Button(frame, text='Đã hiểu', command=window.destroy).pack(anchor='e', pady=(12, 0))
    window.attributes('-topmost', True)
    tab.facebook_schedule_window = window
    return window
