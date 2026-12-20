"""Windows desktop entry point. Daily execution never imports the bootstrap scanner."""
import copy
import ctypes
from datetime import datetime, timedelta
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import customtkinter as ctk
from macos_theme import MACOS_THEME
import macos_ui
from tkinter import ttk, messagebox, filedialog
from secure_store import BASE, load_config, save_config, load_secrets, save_secrets, safe_error, load_database_key_backup
from db_reader import active_sessions, attachment_chat_hashes, contacts, latest_update, verify_database_keys
from group_search import group_catalog, is_group_chat, matching_groups, month_before
from jobs import times, due_slots, extract, push, Cancelled, export_directory, plan_text
from scheduler import Scheduler
from app_info import APP_NAME, TAGLINE
from ui_extras import build_usage_panel, refresh_usage, show_quota_settings, show_help, show_author
from credentials import accounts, bucket
from credential_ui import show_credentials, show_image_key_help, GEMINI_KEYS_URL, PUSHPLUS_KEYS_URL
from quota_service import sync_pushplus
from task_control import check_cancel
from task_manager_ui import TASK_NAMES, show_tasks
from app_paths import APP_DIR
import webbrowser

class ReportProgress:
    """One report's progress, independent of background quota and health checks."""
    def __init__(self,kind,started,stage):
        self.title={'export':'仅导出记录','job':'导出、分析与推送','analysis':'导出与分析','scheduled':'定时日报'}[kind]
        self.started=started
        self.stage=stage
        self.state='running'
        self.counts={}
        self.percent=0
        self.elapsed=0
        self.estimate=None
        self.waiting=None
        self.phase_start=(0,0)

    def update(self,stage,percent,details):
        self.stage=stage
        for key in ('scanned','matched','records','groups','group_index'):
            if key in details:
                self.counts[key]=details[key]
        if percent<=self.percent:
            return
        self.percent=percent
        elapsed=time.monotonic()-self.started
        if percent==55:
            # Local processing speed cannot predict the cost of cloud requests.
            self.phase_start=(percent,elapsed)
            self.estimate=None
        base,start=self.phase_start
        if percent-base>=3 and elapsed-start>=1:
            self.estimate=elapsed+(elapsed-start)*(100-percent)/(percent-base)

    def finish(self,kind):
        self.elapsed=time.monotonic()-self.started
        self.state={'done':'done','cancel':'idle'}.get(kind,'error')
        self.stage={'done':'已完成','cancel':'已取消'}.get(kind,'执行失败')
        if kind=='done':
            self.percent=100

    def display(self,cancelling=False):
        def duration(seconds):
            mins,secs=divmod(max(0,int(seconds)),60)
            hours,mins=divmod(mins,60)
            return (f'{hours} 小时 ' if hours else '')+(f'{mins} 分 ' if hours or mins else '')+f'{secs} 秒'
        running=self.state=='running'
        elapsed=(self.waiting if self.waiting is not None else time.monotonic())-self.started if running else self.elapsed
        clock=('已用 ' if running else '用时 ')+duration(elapsed)
        stage=self.stage
        c=self.counts
        if running and cancelling:
            stage='正在取消'
        elif running and self.waiting is None:
            remaining=self.estimate-elapsed if self.estimate is not None else 0
            clock+='    '+('预计剩余 '+duration(max(1,round(remaining))) if remaining>0 else '剩余时间估算中')
            if c.get('group_index') and c.get('groups'):
                stage+=f' · 第 {c["group_index"]}/{c["groups"]} 项'
        if 'records' in c:
            records=f'有效记录共 {c["records"]:,} 条'
        elif 'scanned' in c:
            records=f'已检查 {c["scanned"]:,} 条 · 有效 {c["matched"]:,} 条'
        else:
            records='正在统计记录…' if running else '未完成记录统计'
        return f'{self.title}  ·  {stage}  {self.percent:.0f}%',records,clock


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = load_config()
        self.secrets = load_secrets()
        self.offline_export_keys = None
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.tray = None
        self.scheduler = Scheduler()
        self.active_schedule = None
        self.startup_ready = time.monotonic()+45
        self.next_wechat_check = 0
        self.wechat_running = False
        self.closing = False
        self.show_event = None
        self.groups = {}
        self.group_aliases = {}
        self.active_personal = None
        self.selected = {}
        self.group_layout_task = None
        self.scroll_targets = []
        self.progress_value = tk.DoubleVar(value=0)
        self.progress_text = tk.StringVar(value='等待任务')
        self.task_kind = None
        self.task_started = None
        self.report_progress = None
        self.last_task = None
        self.discard_on_cancel = False
        self.progress_stage = '等待任务'
        self.next_usage_refresh = 0
        self.next_quota_sync = time.monotonic()+15
        self.next_health = time.monotonic()+30
        tabs = macos_ui.build_shell(self)
        self.refresh_banner()
        self.root.after(150,self.poll)
        self.root.after(1000,self.tick)
        if self.secrets.get('db_keys'):
            self.root.after(300,self.refresh_groups)
        else:
            tabs.select(self.config)
        from auto_update import start_auto_updates
        start_auto_updates(self)

    def build_config(self):
        macos_ui.build_config(self)

    def choose_export_dir(self):
        selected = filedialog.askdirectory(parent=self.root,title='选择聊天记录和复盘保存目录',
                                          initialdir=self.fields['export_dir'].get(),mustexist=False)
        if selected:
            self.fields['export_dir'].set(selected)

    def choose_wechat_dir(self):
        selected = filedialog.askdirectory(parent=self.root,title='选择包含 db_storage 的微信账号文件夹')
        if selected:
            self.fields['wechat_dir'].set(selected)

    def check_updates(self):
        from update_ui import show_updates
        show_updates(self)

    def optional_components(self):
        from update_ui import show_updates
        show_updates(self, components=True)

    def refresh_banner(self):
        enabled = self.cfg['enabled']
        saved_groups = {rid: name for rid, name in self.cfg['selected_groups'].items() if is_group_chat(rid)}
        count = len(saved_groups)
        self.ui_controls['restore_daily'].configure(state='normal' if count else 'disabled')
        self.toggle.configure(text='暂停定时计划' if enabled else '恢复定时计划' if count else '启用定时计划')
        if count:
            state = '定时计划已启用' if enabled else '定时计划已暂停'
            self.banner.set(f'{state}  ·  {count} 个群  ·  {self.cfg["schedule_times"]}')
        else:
            self.banner.set('未设置定时计划')

    def pause(self):
        enabling = not self.cfg['enabled']
        saved_groups = {rid: name for rid, name in self.cfg['selected_groups'].items() if is_group_chat(rid)}
        if enabling and (not saved_groups or not self.secrets.get('db_keys') or not any(a.get('enabled',True) for a in accounts(self.cfg,self.secrets,'gemini'))):
            messagebox.showinfo('尚未配置完成','请先完成数据库初始化、填写 Gemini Key，并选择群聊保存定时日报。')
            return
        self.cfg['enabled'] = enabling
        if enabling:
            self.scheduler.activate(datetime.now())
        save_config(self.cfg)
        self.refresh_banner()

    def revoke_daily_plan(self):
        """Remove the saved recurring plan and cancel an active scheduled run."""
        cfg = dict(self.cfg, enabled=False, selected_groups={})
        previous_state = self.scheduler.state
        self.scheduler.clear_plan()
        try:
            save_config(cfg)
        except OSError:
            self.scheduler.replace_state(previous_state)
            raise

        self.cfg = cfg
        if self.task_kind == 'scheduled' and self.busy:
            self.cancel_task()
        self.refresh_banner()
        self.status.set('定时计划已撤销，正在停止本轮定时汇总' if self.busy and self.task_kind == 'scheduled'
                        else '定时计划已撤销')

    def checked_rooms(self):
        return tuple(rid for rid, flag in self.selected.items() if rid in self.groups and flag.get())

    def restore_daily_groups(self):
        saved = {rid: name for rid, name in self.cfg['selected_groups'].items() if is_group_chat(rid)}
        if not saved or not self.groups:
            self.status.set('请先刷新列表并确认已保存定时日报群。')
            return
        for rid, flag in self.selected.items():
            flag.set(rid in saved)
        self.selected_groups_marked.clear()
        self.selected_groups_snapshot = None
        self.search.set('')
        self.draw_groups()
        count = len(self.checked_rooms())
        self.status.set(f'已载入 {count} 个日报群' + (f'，有 {len(saved)-count} 个群不在当前列表中' if count<len(saved) else ''))

    def edit_schedule(self):
        from macos_dialogs import schedule_dialog
        checked = self.checked_rooms()
        rooms = tuple(rid for rid in checked if is_group_chat(rid))
        if not rooms:
            msg = ('定时日报仅支持群聊，不包含个人联系人。请先勾选至少一个群聊，或点击“载入日报群”。'
                   if checked else '请先勾选至少一个群聊，或点击“载入日报群”恢复已保存的名单。')
            messagebox.showinfo('定时日报设置', msg, parent=self.root)
            return
        ignored_personal = len(checked) - len(rooms)
        names = [macos_ui.display_group_name(self.groups[rid]) for rid in rooms]
        return schedule_dialog(self.root, self.schedule, names, self.save_daily, ignored_personal=ignored_personal)

    def save_daily(self, schedule=None):
        try:
            group_rooms = [rid for rid in self.checked_rooms() if is_group_chat(rid)]
            cfg = dict(self.cfg, schedule_times=', '.join(times(self.schedule.get() if schedule is None else schedule)),
                       selected_groups={rid:self.groups[rid] for rid in group_rooms},
                       enable_image_ocr=self.ocr.get(), enable_voice_asr=self.asr.get())
            save_config(cfg)
            self.cfg = cfg
            self.schedule.set(cfg['schedule_times'])
            self.refresh_banner()
            self.status.set('定时日报已保存' + ('，请点击“启用定时计划”或“恢复定时计划”开始自动运行' if not cfg['enabled'] else ''))
            return True
        except Exception as exc:
            messagebox.showerror('保存失败',safe_error(exc,self.secrets))
            return False

    def save_base(self):
        if self.busy:
            messagebox.showinfo('任务运行中','请等待任务结束再修改基础参数。')
            return False
        try:
            newcfg, secret = copy.deepcopy(self.cfg), load_secrets()
            for key,var in self.fields.items():
                (secret if key in ('gemini_api_key','pushplus_token','image_key_hex') else newcfg)[key] = var.get().strip()
            if secret.get('image_key_hex'):
                if len(bytes.fromhex(secret['image_key_hex'])) != 16:
                    raise ValueError('V2 图片密钥必须是 32 位十六进制字符串')
            if not newcfg['model']:
                raise ValueError('模型名称不能为空')
            folder = export_directory(newcfg)
            folder.mkdir(parents=True,exist_ok=True)
            import tempfile
            with tempfile.TemporaryFile(dir=folder):
                pass
            save_secrets(secret)
            save_config(newcfg)
            if newcfg['wechat_dir'] != self.cfg['wechat_dir']:
                self.offline_export_keys = None
            self.cfg,self.secrets = newcfg,secret
            self.status.set('基础参数已保存。可点击“刷新列表”验证。')
            self.key_status.set(f'本机已保存数据库密钥：{len(secret.get("db_keys",{}))} 个')
            refresh_usage(self)
            return True
        except Exception as exc:
            messagebox.showerror('保存失败',safe_error(exc,self.secrets))
            return False

    def open_wizard(self):
        from database_key_setup import open_setup
        open_setup(self)

    def import_export_keys(self):
        path = filedialog.askopenfilename(parent=self.root, title='选择本机的 WeChatSummary 凭据备份',
                                         filetypes=[('WeChatSummary 凭据备份', '*.dpapi')])
        if not path:
            return
        self.offline_export_keys = None
        try:
            backup = load_database_key_backup(path)
            self.offline_export_keys = verify_database_keys(self.cfg, self.secrets.get('db_keys', {}), backup)
        except (OSError, ValueError) as exc:
            messagebox.showerror('凭据验证失败', safe_error(exc, self.secrets), parent=self.root)
            return
        messagebox.showinfo('数据库凭据已验证',
                            '请选择群聊或联系人与时间范围，再点击“仅导出记录”。凭据将用于下一次本地导出，并随任务结束清除。',
                            parent=self.root)

    def check_export_sources(self):
        keys = self.offline_export_keys or self.secrets.get('db_keys', {})
        try:
            verify_database_keys(self.cfg, keys)
        except (OSError, ValueError) as exc:
            messagebox.showerror('分库校验未通过', safe_error(exc, self.secrets), parent=self.root)
            return
        messagebox.showinfo('分库校验通过', '联系人数据库及全部消息分库均通过凭据校验。可以尝试仅导出记录。',
                            parent=self.root)

    def open_image_wizard(self):
        self.open_wizard()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if not self.busy:
            self.secrets = load_secrets()
            self.fields['image_key_hex'].set(self.secrets.get('image_key_hex',''))
            self.key_status.set(f'数据库密钥：{len(self.secrets.get("db_keys",{}))} 个；图片密钥：'+('已保存' if self.secrets.get('image_key_hex') else '尚未初始化'))

    def hide(self):
        if self.tray is None:
            self.status.set('托盘尚未就绪，暂时最小化；可从任务栏恢复')
            self.root.iconify()
        else:
            self.root.withdraw()

    def start_tray(self):
        import pystray
        from PIL import Image, ImageDraw
        try:
            with Image.open(APP_DIR/'assets'/'wechat-summary.ico') as source:
                picture = source.convert('RGBA')
        except OSError:
            # Keep the tray usable if a portable installation loses its icon file.
            picture = Image.new('RGBA',(64,64),(0,0,0,0))
            draw = ImageDraw.Draw(picture)
            draw.rounded_rectangle((4,5,60,53),radius=14,fill='#23885b')
            draw.polygon([(15,48),(14,61),(30,50)],fill='#23885b')
            for y in (19,29,39):
                draw.rounded_rectangle((17,y,47,y+4),radius=2,fill='white')
        def event(name):
            return lambda icon,item:self.events.put((name,None))
        menu = pystray.Menu(pystray.MenuItem('打开设置',event('ui_show'),default=True),
            pystray.MenuItem('任务管理',event('ui_tasks')),
            pystray.MenuItem(lambda item:'暂停自动运行' if self.cfg['enabled'] else '恢复自动运行',event('ui_pause')),
            pystray.MenuItem('退出软件',event('ui_exit')))
        self.tray = pystray.Icon('WeChatSummary',picture,APP_NAME,menu)
        self.tray.run_detached()

    def launch(self, task, kind='job'):
        setup = getattr(self, 'database_setup_process', None)
        if setup is not None and setup.poll() is None:
            self.status.set('密钥初始化向导尚未关闭，请完成初始化后再运行任务。')
            return False
        if self.busy:
            self.status.set('已有任务运行，请等待或取消当前任务')
            return False
        self.busy = True
        self.discard_on_cancel = False
        self.progress_bar.set_state('running')
        self.task_kind = kind
        self.task_started = time.monotonic()
        self.progress_value.set(0)
        self.progress_stage = {'job':'本地预检','export':'本地导出','scheduled':'定时任务本地预检','groups':'刷新聊天列表',
                               'health':'检查运行状态','push':'测试手机推送','quota':'查询 API 额度'}.get(kind,'正在执行')
        self.progress_text.set(self.progress_stage+' · 约 0%')
        determinate = kind in ('job','export','analysis','scheduled')
        self.progress_bar.configure(mode='determinate' if determinate else 'indeterminate')
        if not determinate:
            self.progress_bar.start(12)
        self.cancel.clear()
        self.status.set('正在执行…')
        if determinate:
            self.report_progress = ReportProgress(kind,self.task_started,self.progress_stage)
            self.write_log(f'—— {datetime.now():%m-%d %H:%M:%S}  {self.report_progress.title} ——')
            if kind!='scheduled' or self.root.state() in ('normal','zoomed'):
                macos_ui.show_log(self)
        def run():
            try:
                result = task()
                check_cancel(self.cancel)
                self.events.put(('done',(kind,result)))
            except Cancelled as exc:
                self.events.put(('cancel',str(exc)))
            except Exception as exc:
                if self.cancel.is_set():
                    self.events.put(('cancel','任务已取消；当前请求已结束，未继续重试或推送'))
                    return
                error = safe_error(exc,self.secrets)
                if kind not in ('export','analysis','health','quota') and accounts(self.cfg,self.secrets,'pushplus'):
                    try:
                        push(self.secrets.get('pushplus_token',''),'⚠️ 运行异常提醒',error,self.cfg,self.progress,self.cancel,secrets=self.secrets)
                        self.events.put(('error_sent',error))
                        return
                    except Cancelled as stopped:
                        self.events.put(('cancel',str(stopped)))
                        return
                    except Exception:
                        error += '；异常推送未成功，将在自动运行启用时重试'
                self.events.put(('error',error))
        threading.Thread(target=run,daemon=True).start()
        return True

    def cancel_task(self, discard=True):
        if not self.busy:
            self.status.set('当前没有正在运行的任务')
            return
        self.discard_on_cancel = self.discard_on_cancel or discard
        if self.cancel.is_set():
            return
        self.cancel.set()
        self.status.set('正在取消：停止后续处理、重试和推送；等待当前本地操作或网络请求返回')
        self.progress_text.set('正在取消 · 等待当前操作结束')
        self.progress_bar.set_state('running')

    def progress(self, value):
        self.events.put(('progress',value))

    def approve_plan(self, plan):
        ready,decision = threading.Event(),{}
        self.events.put(('plan',(plan,ready,decision)))
        while not ready.wait(.2):
            if self.cancel.is_set() or self.closing:
                return False
        return decision.get('approved',False) and not self.cancel.is_set()

    def refresh_groups(self):
        import hashlib
        self.secrets = load_secrets()
        cfg,secret = copy.deepcopy(self.cfg),copy.deepcopy(self.secrets)
        keep = tuple(rid for rid in cfg.get('selected_groups', ()) if is_group_chat(rid))
        def load_catalog():
            people = contacts(cfg, secret, self.cancel)
            sessions = active_sessions(cfg, secret, self.cancel)
            chats, aliases = group_catalog(people, sessions, keep)
            attach_md5 = attachment_chat_hashes(cfg)
            active = {
                uid for uid in chats
                if not is_group_chat(uid) and (
                    uid in sessions
                    or uid == 'filehelper'
                    or hashlib.md5(uid.encode()).hexdigest() in attach_md5
                )
            }
            return chats, aliases, active
        self.launch(load_catalog, 'groups')

    def set_groups(self, catalog):
        if len(catalog) == 3:
            self.groups, self.group_aliases, self.active_personal = catalog
        else:
            self.groups, self.group_aliases = catalog
            self.active_personal = None
        saved_groups = {rid for rid in self.cfg['selected_groups'] if is_group_chat(rid)}
        for rid in self.groups:
            if rid not in self.selected:
                self.selected[rid] = tk.BooleanVar(value=rid in saved_groups)
        self.draw_groups()

    def group_label(self, rid, name):
        other_names = [value for value in self.group_aliases.get(rid, []) if value != name]
        kind_label = '群名' if is_group_chat(rid) else '昵称'
        return macos_ui.display_group_name(name + (f'（{kind_label}：' + ' / '.join(other_names) + '）' if other_names else ''))

    def draw_groups(self):
        if self.group_search_task is not None:
            self.root.after_cancel(self.group_search_task)
            self.group_search_task = None
        query = self.search.get()
        if not query.strip() and self.active_personal is not None:
            visible_pool = {
                rid: name for rid, name in self.groups.items()
                if is_group_chat(rid) or rid in self.active_personal or self.selected[rid].get()
            }
        else:
            visible_pool = self.groups
        matches = matching_groups(visible_pool, self.group_aliases, query)
        listing = self.group_canvas
        visible_ids = {rid for rid, _ in matches}
        removed = set(listing.get_children()) - visible_ids
        if removed:
            listing.delete(*removed)
        for index, (rid, name) in enumerate(matches):
            tag = '[群聊]' if is_group_chat(rid) else '[个人]'
            text = f'  {tag} {self.group_label(rid,name)}  ({rid})'
            image = self.root._group_check_icons[int(self.selected[rid].get())]
            if listing.exists(rid):
                listing.item(rid,text=text,image=image)
                listing.move(rid,'',index)
            else:
                listing.insert('',index,iid=rid,text=text,image=image)
        group_total = sum(1 for uid in self.groups if is_group_chat(uid))
        person_total = len(self.groups) - group_total
        if self.active_personal is not None and person_total > len(self.active_personal) and not query.strip():
            shown_personal = len(visible_pool) - group_total
            self.group_count.set(
                f'显示 {len(matches)} 项（群 {group_total} · 常聊个人 {shown_personal}）；输入名称可搜全部 {person_total} 位好友'
            )
        else:
            self.group_count.set(
                f'显示 {len(matches)} / {len(self.groups)} 项（群聊 {group_total} · 个人 {person_total}）；搜索不会取消已勾选项'
            )
        if not matches:
            text = '没有匹配的群聊或联系人，请换个关键词或刷新列表。' if self.groups else '尚未读取聊天列表，请点击“刷新列表”。'
            listing.insert('','end',iid='__empty_groups__',text=text)
        self.reset_group_scroll()

    def reset_group_scroll(self):
        self.group_layout_task = None
        self.group_canvas.yview_moveto(0)

    def scroll_groups(self, event):
        # A wheel event delivered to a list already has an unambiguous target.
        # Use pointer hit testing only for events routed through the top-level.
        target = event.widget
        if not any(target is view for view, _ in self.scroll_targets):
            target = self.root.winfo_containing(event.x_root,event.y_root)
        while target is not None:
            for canvas,scrollbar in self.scroll_targets:
                if target in (canvas,scrollbar):
                    if event.delta:
                        steps = max(1,abs(int(event.delta))//120)
                        canvas.yview_scroll(-3*steps if event.delta > 0 else 3*steps,'units')
                    return 'break'
            target = getattr(target,'master',None)

    def clear_person(self):
        self.selected_participant = None
        self.person.set('')

    def date_edited(self, *_):
        if not self.setting_range:
            self.range_mode = '自定义'
            macos_ui.update_range(self)

    def query_range(self):
        if self.range_mode == '自定义':
            start = datetime.strptime(self.start.get().strip(),'%Y-%m-%d %H:%M')
            end = datetime.strptime(self.end.get().strip(),'%Y-%m-%d %H:%M') + timedelta(seconds=59)
            if start > end:
                raise ValueError('起始时间不能晚于结束时间')
            return start, end
        end = datetime.now()
        if self.range_mode == '过去24小时':
            return end-timedelta(hours=24), end
        if self.range_mode == '近1个月':
            start = month_before(end)
        elif self.range_mode == '近7天':
            start = end-timedelta(days=7)
        else:
            years = int(self.range_mode[1:-1])
            try:
                start = end.replace(year=end.year-years)
            except ValueError:
                start = end.replace(year=end.year-years,day=28)
        return start.replace(hour=0,minute=0,second=0,microsecond=0), end

    def update_range_dates(self):
        start, end = self.query_range()
        self.setting_range = True
        try:
            for field, value in ((self.start,start),(self.end,end)):
                shown = value.strftime('%Y-%m-%d %H:%M')
                if field.get() != shown:
                    field.set(shown)
        finally:
            self.setting_range = False
        return start, end

    def quick(self, preset):
        self.range_mode = preset
        self.update_range_dates()
        macos_ui.update_range(self)

    def custom(self, summarize):
        try:
            from history_selectors import participant_filter
            rooms = self.checked_rooms()
            if not rooms:
                raise ValueError('请先在左侧勾选一个或多个群聊或联系人')
            start, end = self.update_range_dates()
            self.run_extract(list(rooms),start,end,participant_filter(self),summarize,
                             history_batch=True,send_reports=summarize)
        except Exception as exc:
            messagebox.showerror('输入有误',str(exc),parent=self.root)

    def run_extract(self, rooms, start, end, person, summarize, *, history_batch=False, send_reports=True):
        cfg,secret = copy.deepcopy(self.cfg),copy.deepcopy(self.secrets)
        cfg.update(enable_image_ocr=self.ocr.get(), enable_voice_asr=self.asr.get())
        kind = ('job' if send_reports else 'analysis') if summarize else 'export'
        if not summarize and self.offline_export_keys is not None:
            secret['db_keys'] = self.offline_export_keys
        started = self.launch(lambda:extract(cfg,secret,rooms,start,end,person,summarize,self.cancel,self.progress,
                              self.approve_plan,history_batch=history_batch,send_reports=send_reports),kind)
        if started and not summarize:
            self.offline_export_keys = None
        return started

    def test_push(self):
        token = self.secrets.get('pushplus_token','')
        if messagebox.askokcancel('调用次数提示','本次测试：Gemini 0 次；PushPlus 1 次。继续发送？'):
            self.launch(lambda:push(token,APP_NAME+' 测试','这是一条由本机配置界面发起的测试消息。',self.cfg,self.progress,self.cancel,secrets=self.secrets),'push')

    def health(self):
        cfg,secret = copy.deepcopy(self.cfg),copy.deepcopy(self.secrets)
        def check():
            check_cancel(self.cancel)
            pending = cfg.get('pending_alert')
            if pending:
                push(secret.get('pushplus_token',''),'⚠️ 运行异常提醒',pending,cfg,self.progress,self.cancel,secrets=secret)
                return 'alert_sent'
            last = latest_update(cfg)
            if last and time.time()-last > 18*3600 and time.time()-cfg.get('last_stale_alert',0)>6*3600:
                hours = (time.time()-last)/3600
                warning = f'消息数据库及 WAL 已约 {hours:.1f} 小时未更新，可能未同步或无新消息；仅凭文件时间不能确认微信掉线。'
                push(secret.get('pushplus_token',''),'⚠️ 运行异常提醒',warning,cfg,self.progress,self.cancel,secrets=secret)
                return ('stale',warning)
            return 'health_ok'
        self.launch(check,'health')

    def tick(self):
        if self.range_mode != '自定义':
            self.update_range_dates()
        if not self.busy and time.monotonic() >= self.next_quota_sync:
            self.next_quota_sync = time.monotonic()+1800
            candidates = [a for a in accounts(self.cfg,self.secrets,'pushplus')
                          if a.get('enabled',True) and a.get('auto_sync',True) and a.get('secret_key')]
            candidates = list({bucket(a):a for a in reversed(candidates)}.values())
            if candidates:
                secret = copy.deepcopy(self.secrets)
                self.launch(lambda:[sync_pushplus(secret,self.usage,a,self.cancel) for a in candidates],'quota')
        if self.cfg['enabled'] and not self.busy and time.monotonic() >= self.startup_ready:
            if time.monotonic() >= self.next_wechat_check:
                try:
                    result = subprocess.run(['tasklist','/FI','IMAGENAME eq Weixin.exe','/FO','CSV','/NH'],
                        capture_output=True,text=True,timeout=8,creationflags=subprocess.CREATE_NO_WINDOW)
                    self.wechat_running = result.returncode == 0 and 'weixin.exe' in result.stdout.lower()
                except (OSError,subprocess.TimeoutExpired):
                    self.wechat_running = False
                self.next_wechat_check = time.monotonic()+30
            if not self.wechat_running:
                self.status.set('等待微信启动和同步；错过的定时任务已保留')
                self.root.after(10000,self.tick)
                return
            scheduled_groups = {rid: name for rid, name in self.cfg['selected_groups'].items() if is_group_chat(rid)}
            job = self.scheduler.prepare(datetime.now(),self.cfg['schedule_times'],scheduled_groups)
            if job:
                cfg,secret = copy.deepcopy(self.cfg),load_secrets()
                cfg['scheduled_job_id'] = job['id']
                self.active_schedule = job['id']
                self.launch(lambda:extract(cfg,secret,job['rooms'],datetime.fromisoformat(job['start']),
                    datetime.fromisoformat(job['end']),'',True,self.cancel,self.progress),'scheduled')
            elif time.monotonic() >= self.next_health:
                self.next_health = time.monotonic()+900
                self.health()
        self.root.after(10000,self.tick)

    def write_log(self, text):
        self.log_lines.append(text+'\n')
        if self.log is not None and self.log.winfo_exists():
            self.log.configure(state='normal')
            self.log.insert('end',text+'\n')
            self.log.see('end')
            self.log.configure(state='disabled')

    def poll(self):
        if time.monotonic() >= self.next_usage_refresh:
            refresh_usage(self)
            self.next_usage_refresh = time.monotonic()+10
        if self.show_event and ctypes.windll.kernel32.WaitForSingleObject(self.show_event,0) == 0:
            self.show()
        while not self.events.empty():
            kind,value = self.events.get()
            if kind == 'plan':
                plan,ready,decision = value
                if self.cancel.is_set():
                    decision['approved'] = False
                else:
                    report=self.report_progress
                    report.waiting=time.monotonic()
                    self.progress_stage=report.stage='等待确认导出' if plan.get('local_only') else '等待确认分析及推送'
                    self.progress_text.set(self.progress_stage+' · 55%')
                    macos_ui.update_log_progress(self)
                    prompt=plan_text(plan)
                    if not plan.get('local_only'):
                        prompt+='\n'+self.usage_vars['gemini'].get()+'\n'+self.usage_vars['pushplus'].get()
                    parent=self.log.winfo_toplevel() if self.log is not None and self.log.winfo_exists() and self.log.winfo_viewable() else self.root
                    try:
                        decision['approved']=messagebox.askyesno('确认本次导出' if plan.get('local_only') else '确认分析与手机推送',
                                                                 prompt+'\n\n是否继续？',parent=parent)
                    except tk.TclError:
                        # Closing the parent dialog must not leave a worker waiting for approval.
                        decision['approved']=False
                    finally:
                        report.started+=time.monotonic()-report.waiting
                        report.waiting=None
                        report.stage='导出记录' if decision.get('approved') else '正在取消'
                ready.set()
                continue
            if kind.startswith('ui_'):
                if kind == 'ui_tasks':
                    self.show()
                    show_tasks(self)
                else:
                    {'ui_show':self.show,'ui_pause':self.pause,'ui_exit':self.exit}[kind]()
                if self.closing:
                    return
                continue
            if kind == 'progress':
                if isinstance(value,dict):
                    if value.get('model_version'):
                        self.generated_model.set('本次实际模型：'+value['model_version'])
                    if value.get('usage_changed'):
                        refresh_usage(self)
                if self.cancel.is_set():
                    continue
                if isinstance(value,dict):
                    if 'percent' in value:
                        self.progress_bar.stop()
                        self.progress_bar.configure(mode='determinate')
                        self.progress_value.set(max(self.progress_value.get(),min(99,float(value['percent']))))
                    self.progress_stage = value.get('stage',self.progress_stage)
                    if self.report_progress and self.report_progress.state=='running':
                        self.report_progress.update(self.progress_stage,self.progress_value.get(),value)
                    if 'scanned' in value and not value.get('text'):
                        continue
                    value = value.get('text','')
                value = value or self.progress_stage
                self.status.set(value.splitlines()[0])
                self.progress_text.set(f'{self.progress_stage} · 约 {self.progress_value.get():.0f}% · {value.splitlines()[0][:75]}')
                self.write_log(value)
                continue
            self.busy = False
            if self.report_progress and self.report_progress.state=='running':
                self.report_progress.finish(kind)
                macos_ui.update_log_progress(self)
            self.progress_bar.stop()
            self.progress_bar.configure(mode='determinate')
            if kind == 'done':
                task,result = value
                if task == 'groups':
                    self.set_groups(result)
                    group_total = sum(1 for uid in self.groups if is_group_chat(uid))
                    person_total = len(self.groups) - group_total
                    if self.active_personal is not None and person_total > len(self.active_personal):
                        msg = f'列表读取成功：{group_total} 个群聊 + {len(self.active_personal)} 位常聊联系人（输入名称可搜全部 {person_total} 位好友）'
                    else:
                        msg = f'列表读取成功：共 {len(self.groups)} 项（{group_total} 个群聊、{person_total} 位联系人）'
                elif task == 'health':
                    if result == 'alert_sent':
                        self.cfg.pop('pending_alert',None)
                        msg = '上次异常提醒已提交 PushPlus'
                    elif isinstance(result,tuple):
                        self.cfg['last_stale_alert'] = time.time()
                        msg = result[1]
                    else:
                        msg = '数据库更新时间检查正常'
                elif task in ('job','scheduled'):
                    if task == 'scheduled':
                        self.scheduler.finish(self.active_schedule)
                        self.active_schedule = None
                    msg = f'任务完成，生成 {len(result)} 个本地文件；推送状态见运行记录'
                elif task == 'analysis':
                    msg = f'分析完成，生成 {len(result)} 个本地文件'
                elif task == 'export':
                    msg = f'导出完成，生成 {len(result)} 个本地文件'
                elif task == 'quota':
                    values = result if isinstance(result,list) else [result]
                    for info in values:
                        if info.get('group','default') == 'default':
                            self.cfg['pushplus_daily_limit'] = info['limit']
                        else:
                            for account in self.secrets.get('pushplus_accounts',[]):
                                if account.get('group','default').casefold() == info['group'].casefold():
                                    account['limit'] = info['limit']
                            save_secrets(self.secrets)
                    self.next_quota_sync = time.monotonic()+1800
                    msg = f'PushPlus 官网校准完成：{len(values)} 组；用量来源和时间见额度面板'
                else:
                    msg = str(result)
            elif kind == 'cancel':
                msg = value
            else:
                msg = '执行失败：'+value
                if kind != 'error_sent' and self.task_kind not in ('export','analysis','quota'):
                    self.cfg['pending_alert'] = msg
                if self.task_kind != 'export':
                    self.next_health = min(self.next_health,time.monotonic()+20)
            if kind == 'done':
                self.progress_bar.set_state('done')
                self.progress_value.set(100)
                completed = {'groups':'聊天列表读取完成','health':'状态检查完成','push':'测试推送已提交','quota':'额度查询完成'}.get(task,'任务已完成')
                self.progress_text.set(completed+' · 100%')
            else:
                self.progress_bar.set_state('idle' if kind == 'cancel' else 'error')
                self.progress_text.set(('已取消' if kind == 'cancel' else '未完成')+f' · 停止于约 {self.progress_value.get():.0f}%')
            refresh_usage(self)
            if self.active_schedule:
                if kind == 'cancel' and self.discard_on_cancel:
                    try:
                        if self.scheduler.cancel(self.active_schedule):
                            msg += '。该次定时任务已撤销，不再重试。'
                    except OSError as exc:
                        msg += '。无法保存撤销状态：'+safe_error(exc,self.secrets)
                else:
                    self.scheduler.failed(datetime.now())
                self.active_schedule = None
            self.last_task = (TASK_NAMES.get(self.task_kind,'任务'), msg)
            status = f'{datetime.now():%m-%d %H:%M} {msg}'
            if self.task_kind != 'export':
                self.cfg['last_run_status'] = status
                save_config(self.cfg)
            self.status.set(status)
            self.write_log(status)
        if self.report_progress and self.report_progress.state=='running':
            macos_ui.update_log_progress(self)
        self.root.after(150,self.poll)

    def open_exports(self):
        try:
            folder = export_directory(self.cfg)
            folder.mkdir(parents=True,exist_ok=True)
            os.startfile(folder)
        except Exception as exc:
            messagebox.showerror('打开目录失败',str(exc))

    def exit(self):
        if self.busy:
            self.cancel_task(discard=False)
            messagebox.showinfo('正在停止','已请求取消。请等待当前复制或 API 请求结束，再退出软件。')
            return
        if self.tray:
            self.tray.stop()
        self.closing = True
        self.root.destroy()

def main():
    kernel = ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p,ctypes.c_bool,ctypes.c_wchar_p]
    kernel.CreateEventW.restype = ctypes.c_void_p
    kernel.CreateEventW.argtypes = [ctypes.c_void_p,ctypes.c_bool,ctypes.c_bool,ctypes.c_wchar_p]
    kernel.SetEvent.argtypes = [ctypes.c_void_p]
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p,ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    mutex = kernel.CreateMutexW(None,False,'Local\\WeChatSummaryDesktop')
    existing = ctypes.get_last_error() == 183
    show_event = kernel.CreateEventW(None,False,False,'Local\\WeChatSummaryShow')
    if existing:
        if '--background' not in sys.argv:
            kernel.SetEvent(show_event)
        kernel.CloseHandle(show_event)
        kernel.CloseHandle(mutex)
        return
    try:
        from liquid_host import can_use_liquid_ui, run_desktop
        use_liquid = can_use_liquid_ui()
    except Exception:
        use_liquid = False
    if use_liquid:
        try:
            run_desktop(show_event)
        except Exception as exc:
            ctypes.windll.user32.MessageBoxW(0, safe_error(exc), '启动失败', 0x10)
        finally:
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel.CloseHandle(mutex)
            kernel.CloseHandle(show_event)
        return
    root = ctk.CTk()
    root.withdraw()
    try:
        app = App(root)
        app.show_event = show_event
        try:
            app.start_tray()
        except Exception as exc:
            app.tray = None
            app.status.set('托盘初始化失败：'+safe_error(exc))
        if '--background' not in sys.argv or app.tray is None:
            root.deiconify()
        root.mainloop()
    except Exception as exc:
        messagebox.showerror('启动失败',safe_error(exc))
    finally:
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle(mutex)
        kernel.CloseHandle(show_event)

if __name__ == '__main__':
    main()
