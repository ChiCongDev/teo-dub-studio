"""24/12/2026: "Dồn lịch cho liền…" on a Page's schedule tab — the waiting videos move forward into the Page's free posting times.
A preview first (each video: old time → new time); nothing changes until the owner presses the save button. No AI call."""
import tkinter as tk
from tkinter import ttk

from teodub.page_schedule import display_time
from teodub.page_schedule_compact import SAFE_SECONDS, apply_plan, build_plan

SKIPPED_TEXT = {'text': 'bài chữ', 'busy': 'đang xử lý hoặc đã có lượt gửi', 'soon': f'sắp đến giờ (trong {SAFE_SECONDS//60} phút)',
                'voice': 'đang chờ giọng mới'}


class ScheduleCompactDialog(tk.Toplevel):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel, self.controller = panel, panel.controller
        self.account_id, self.page_key = panel.manager.account_id, panel.manager.page_key
        self.plan = None
        self.saving = False
        self.title('Dồn lịch đăng cho liền')
        self.geometry('980x720')
        self.minsize(860, 600)
        self.transient(panel.winfo_toplevel())
        self.summary = tk.StringVar(self)
        self.status = tk.StringVar(self)
        shell = ttk.Frame(self, padding=16)
        shell.pack(fill='both', expand=True)
        ttk.Label(shell, text='Dồn lịch đăng cho liền', font=('Segoe UI', 17, 'bold')).pack(anchor='w')
        ttk.Label(shell, wraplength=920, text='Các video đang chờ giờ đăng được kéo SỚM LÊN vào những giờ đăng còn trống của Page '
                  '(các giờ đăng mỗi ngày trong thiết lập AI, không giới hạn số video mỗi ngày, mỗi bài cách bài khác của Page vài chục phút). '
                  'Thứ tự các video giữ nguyên; video chỉ được dời sớm hơn, không bao giờ muộn hơn. Mỗi lịch giữ video, caption và trạng thái; '
                  'chỉ giờ đăng đổi. Bài chữ, lịch đã gửi, đang xử lý, tạm dừng, sắp đến giờ hoặc đang chờ giọng mới giữ nguyên. '
                  'Không gọi AI, không mở Chrome.').pack(anchor='w', pady=(4, 8))
        # The buttons and the notice are packed first, at the bottom, so a long list never pushes them out of the window.
        actions = ttk.Frame(shell)
        actions.pack(side='bottom', fill='x')
        ttk.Label(shell, textvariable=self.status, wraplength=920).pack(side='bottom', anchor='w', pady=6)
        self.save_button = ttk.Button(actions, text='Lưu lịch đã dồn', command=self.save, state='disabled')
        self.save_button.pack(side='left')
        ttk.Button(actions, text='Xem lại', command=self.show_plan).pack(side='left', padx=8)
        ttk.Button(actions, text='Đóng', command=self.destroy).pack(side='right')
        ttk.Label(shell, textvariable=self.summary, wraplength=920, font=('Segoe UI', 11, 'bold')).pack(anchor='w', pady=(0, 6))
        body = ttk.Frame(shell)
        body.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(body, columns=('video', 'old', 'new'), show='headings', height=14)
        for key, label, width in (('video', 'Video', 380), ('old', 'Giờ cũ (UTC+7)', 260), ('new', 'Giờ mới (UTC+7)', 260)):
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, minwidth=100)
        self.tree.tag_configure('moved', background='#fff4d6')
        self.tree.pack(side='left', fill='both', expand=True)
        scroll = ttk.Scrollbar(body, orient='vertical', command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.show_plan()

    def show_plan(self):
        self.tree.delete(*self.tree.get_children())
        try:
            plan = build_plan(self.controller, self.account_id, self.page_key)
        except (OSError, ValueError, RuntimeError) as exc:
            self.plan = None
            self.summary.set('')
            self.status.set(str(exc))
            self.save_button.configure(state='disabled')
            return
        self.plan = plan
        for entry in plan['entries']:
            moved = entry['due_at'] != entry['old_due_at']
            self.tree.insert('', 'end', tags=('moved',) if moved else (), values=(
                entry['label'], display_time(entry['old_due_at']),
                display_time(entry['due_at'])+(('  ← sớm hơn'+(' (dọn dấu cũ)' if entry['revive'] else '')) if moved else '  (giữ nguyên)')))
        total = len(plan['entries'])
        skipped = ', '.join(f'{count} {SKIPPED_TEXT[key]}' for key, count in plan['skipped'].items())
        if not total:
            self.summary.set('Page này chưa có lịch video nào đủ điều kiện để dồn.')
        else:
            self.summary.set(f"{total} lịch video đang chờ · {plan['changed']} lịch sẽ được kéo sớm lên."
                             +(f" {plan['revived']} lịch còn dấu \"đang kiểm tra\" cũ (Tèo từng bị dừng ngang, chưa gửi lần nào): Tèo tạm dừng, đổi giờ rồi bật lại từng lịch đó."
                               if plan['revived'] else '')
                             +('' if plan['changed'] else ' Lịch đã liền, không có gì để dồn.'))
        self.status.set(('Giữ nguyên: '+skipped+'. ' if skipped else '')+
                        ('Bấm Lưu lịch đã dồn để áp dụng. Tèo đăng đúng các giờ mới; giữ Tèo mở và Chrome có phiên đăng nhập.'
                         if plan['changed'] else ''))
        self.save_button.configure(state='normal' if plan['changed'] and not self.saving else 'disabled')

    def save(self):
        if self.saving or self.plan is None:
            return
        self.saving = True
        self.save_button.configure(state='disabled')
        try:
            report = []
            moved = apply_plan(self.controller, self.account_id, self.page_key, self.plan, report)
            text = f'Đã dồn lịch cho liền: {moved} lịch được kéo sớm lên các giờ đăng còn trống của Page.'
            self.panel.status.set(text+(' Chưa xong: '+' | '.join(report) if report else ''))
            self.panel.refresh()
            if report:  # Keep the window open so the owner reads what could not move.
                self.saving = False
                self.plan = None
                self.status.set(text+'\n'+'\n'.join(report))
                self.save_button.configure(state='disabled')
            else:
                self.destroy()
        except (OSError, ValueError, RuntimeError, tk.TclError) as exc:
            self.saving = False
            self.status.set(str(exc))
            self.save_button.configure(state='normal')
