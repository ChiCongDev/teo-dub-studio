"""The "Web số liệu…" window (owner 14/12/2026), opened from the Quản lý Page tab: paste the connection code from the
owner's web page, turn sending on or off, send once now, and see exactly what would be sent. Tk only; the work is done
by stats_share (its sender thread never touches Tk)."""
import json
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from teodub import stats_share

TITLE = 'Web số liệu'
POLL_MS = 1000
SEND_WAIT_SECONDS = 45  # "Đang gửi…" is shown at most this long after "Gửi thử ngay".
EXPLAIN = ('Tèo gửi bảng số liệu ở tab Quản lý Page của máy này (người theo dõi, đăng hôm nay, lượt xem các khoảng ngày) lên trang '
           'web riêng của bạn, để xem số liệu của tất cả các máy ở một chỗ. Chỉ gửi tên Page, tên tài khoản bạn đặt và những con số đó; '
           'không gửi mật khẩu, cookie, video, nội dung bài hay lịch đăng. Trang web không điều khiển được Tèo.\n'
           'Lấy mã kết nối ở trang web: mục Máy → Thêm máy (mỗi máy một mã).')
_WINDOWS = {}


class StatsShareWindow(tk.Toplevel):
    def __init__(self, master, studio):
        super().__init__(master)
        self.title(TITLE)
        self.resizable(False, False)
        self.studio = studio
        self.data_dir = studio.data_dir
        self.results = queue.Queue()
        self.closed = False
        self.asked_at = None
        self.preview_window = None
        body = ttk.Frame(self, padding=14)
        body.pack(fill='both', expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text='Gửi số liệu Page của máy này lên trang web của bạn', font=('Segoe UI', 12, 'bold')).grid(
            row=0, column=0, columnspan=3, sticky='w')
        ttk.Label(body, text=EXPLAIN, wraplength=640, justify='left').grid(row=1, column=0, columnspan=3, sticky='w', pady=(6, 12))
        ttk.Label(body, text='Mã kết nối').grid(row=2, column=0, sticky='w', padx=(0, 8))
        self.code = tk.StringVar(self)
        self.code_entry = ttk.Entry(body, textvariable=self.code, show='•', width=58)
        self.code_entry.grid(row=2, column=1, sticky='ew')
        self.code_entry.bind('<Return>', lambda _: self.save_code())
        self.save_button = ttk.Button(body, text='Lưu mã', command=self.save_code)
        self.save_button.grid(row=2, column=2, padx=(6, 0))
        self.enabled = tk.BooleanVar(self, False)
        self.enabled_box = ttk.Checkbutton(body, text='Bật gửi số liệu lên web (tự gửi khi số liệu đổi, cách nhau ít nhất 15 phút)',
                                           variable=self.enabled, command=self.toggle)
        self.enabled_box.grid(row=3, column=0, columnspan=3, sticky='w', pady=(12, 0))
        self.status = tk.StringVar(self)
        ttk.Label(body, textvariable=self.status, wraplength=640, justify='left').grid(row=4, column=0, columnspan=3, sticky='w', pady=(12, 0))
        footer = ttk.Frame(body)
        footer.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(16, 0))
        self.send_button = ttk.Button(footer, text='Gửi thử ngay', command=self.send_now)
        self.send_button.pack(side='left')
        self.preview_button = ttk.Button(footer, text='Xem trước nội dung sẽ gửi…', command=self.preview)
        self.preview_button.pack(side='left', padx=(8, 0))
        self.forget_button = ttk.Button(footer, text='Xóa mã khỏi máy này', command=self.forget)
        self.forget_button.pack(side='left', padx=(8, 0))
        ttk.Button(footer, text='Đóng', command=self.close).pack(side='right')
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.refresh()
        self.timer = self.after(POLL_MS, self.poll)

    # ---- the sender thread started by app.main (or now, if that start failed) ----
    def sender(self):
        sender = getattr(self.studio, 'stats_share', None)
        if sender is None:
            sender = stats_share.start_in_background(self.data_dir)
            try:
                self.studio.stats_share = sender
            except Exception:
                pass
        return sender

    def ask_send(self):
        sender = self.sender()
        if sender is None:
            messagebox.showerror(TITLE, 'Chưa chạy được phần gửi số liệu. Đóng và mở lại Tèo rồi thử lại.', parent=self)
            return
        self.asked_at = time.time()
        sender.send_now()

    # ---- owner actions ----
    def save_code(self):
        try:
            stats_share.save_code(self.data_dir, self.code.get(), enabled=True)
        except ValueError as exc:
            messagebox.showerror(TITLE, str(exc), parent=self)
            return
        except OSError as exc:
            messagebox.showerror(TITLE, 'Chưa lưu được mã: '+str(exc)[:200], parent=self)
            return
        self.code.set('')  # The key is kept sealed on disk only, not in the window.
        self.ask_send()
        self.refresh()

    def toggle(self):
        try:
            settings = stats_share.set_enabled(self.data_dir, self.enabled.get())
        except (ValueError, OSError) as exc:
            messagebox.showerror(TITLE, str(exc), parent=self)
            self.refresh()
            return
        if settings['enabled']:
            self.ask_send()
        self.refresh()

    def send_now(self):
        self.ask_send()
        self.refresh()

    def forget(self):
        if not messagebox.askyesno(TITLE, 'Xóa mã kết nối khỏi máy này? Tèo sẽ thôi gửi số liệu. Muốn gửi lại thì dán lại mã '
                                          '(hoặc lấy mã mới ở trang web, mục Máy).', parent=self):
            return
        try:
            stats_share.forget_code(self.data_dir)
        except OSError as exc:
            messagebox.showerror(TITLE, 'Chưa xóa được mã: '+str(exc)[:200], parent=self)
        self.asked_at = None
        self.refresh()

    def preview(self):
        self.preview_button.configure(state='disabled')

        def work():
            try:
                self.results.put(('preview', stats_share.build_snapshot(self.data_dir)))
            except Exception as exc:
                self.results.put(('preview-error', str(exc)))

        threading.Thread(target=work, name='teo-stats-preview', daemon=True).start()

    # ---- display ----
    def refresh(self):
        if self.closed:
            return
        settings = stats_share.load_settings(self.data_dir)
        status = stats_share.load_status(self.data_dir)
        coded = bool(settings['machine'])
        self.enabled.set(settings['enabled'])
        self.enabled_box.configure(state='normal' if coded else 'disabled')
        self.forget_button.configure(state='normal' if coded else 'disabled')
        line = stats_share.describe(settings, status)
        sending = False
        if self.asked_at is not None:
            if stats_share._number(status.get('last_try')) >= self.asked_at-1 or time.time()-self.asked_at > SEND_WAIT_SECONDS:
                self.asked_at = None
            else:
                sending = True
        self.send_button.configure(state='normal' if coded and not sending else 'disabled')
        self.status.set(('Đang gửi… ' if sending else '')+line)

    def poll(self):
        if self.closed:
            return
        try:
            while True:
                kind, value = self.results.get_nowait()
                if kind == 'preview':
                    self.show_preview(value)
                else:
                    messagebox.showerror(TITLE, 'Chưa đọc được số liệu của máy này: '+value[:300], parent=self)
                self.preview_button.configure(state='normal')
        except queue.Empty:
            pass
        try:
            self.refresh()
        except tk.TclError:
            return
        self.timer = self.after(POLL_MS, self.poll)

    def show_preview(self, snapshot):
        if self.preview_window is not None and self.preview_window.winfo_exists():
            self.preview_window.destroy()
        self.preview_window = PreviewWindow(self, snapshot)

    def close(self):
        self.closed = True
        try:
            self.after_cancel(self.timer)
        except (tk.TclError, ValueError):
            pass
        _WINDOWS.pop(id(self.studio), None)
        self.destroy()


def preview_text(snapshot):
    """A readable list of what one send holds, then the exact text that goes out."""
    body = json.dumps(snapshot, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    lines = [f'Máy: {snapshot.get("may", "")} · Tèo {snapshot.get("teo", "")} · ngày {snapshot.get("ngay", "")}', '']
    for page in snapshot.get('trang', []):
        month = page.get('k', {}).get('28d') or {}
        views = (month.get('xem') or {}).get('s', '—')
        lines.append(f'{page.get("tk", "")} · {page.get("ten", "")} (ID {page.get("pid") or "chưa có"}): người theo dõi '
                     f'{(page.get("td") or {}).get("s", "—")} · đăng hôm nay {(page.get("dh") or {}).get("s", "—")} · '
                     f'lượt xem 28 ngày {views} · {len(page.get("k", {}))} khoảng ngày có số liệu')
    lines += ['', f'Tổng: {len(snapshot.get("trang", []))} Page, {max(1, round(len(body)/1024))} KB mỗi lần gửi. Không có mật khẩu, '
                  'cookie, video, nội dung bài hay lịch đăng.', '', '— Nội dung gửi đi, đúng từng chữ —',
              json.dumps(snapshot, ensure_ascii=False, indent=1)]
    return '\n'.join(lines)


class PreviewWindow(tk.Toplevel):
    def __init__(self, master, snapshot):
        super().__init__(master)
        self.title(TITLE+' — xem trước')
        self.geometry('900x600')
        frame = ttk.Frame(self, padding=10)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.text = tk.Text(frame, wrap='word', font=('Consolas', 10))
        self.text.grid(row=0, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.text.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.text.configure(yscrollcommand=scroll.set)
        self.text.insert('1.0', preview_text(snapshot))
        self.text.configure(state='disabled')
        ttk.Button(frame, text='Đóng', command=self.destroy).grid(row=1, column=0, columnspan=2, sticky='e', pady=(8, 0))


def open_window(master, studio):
    """One window per Tèo; a second click brings it to the front."""
    window = _WINDOWS.get(id(studio))
    if window is not None:
        try:
            if window.winfo_exists():
                window.deiconify()
                window.lift()
                window.focus_set()
                return window
        except tk.TclError:
            pass
    window = StatsShareWindow(master, studio)
    window.transient(master.winfo_toplevel())
    _WINDOWS[id(studio)] = window
    return window
