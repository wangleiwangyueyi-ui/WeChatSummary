"""Local loopback API and SSE bridge for the WebView2 Liquid Glass desktop UI.

Binds strictly to 127.0.0.1 on an ephemeral port with a per-launch random token.
All WeChat database decryption, OCR, ASR, DPAPI secrets, Gemini and PushPlus logic
remain 100% in existing verified Python modules.
"""
from __future__ import annotations

import copy
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import mimetypes
import os
from pathlib import Path
import queue
import re
import secrets as pysecrets
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlparse
import uuid
import webbrowser

from app_info import APP_NAME, AUTHOR_EMAIL, GEMINI_LIMIT_URL, PUSHPLUS_LIMIT_URL, TAGLINE
from app_paths import APP_DIR, DATA_DIR, INSTALLED, MODEL_DIR
from credentials import CredentialPool, account_limit, accounts, active_account, bucket, store_accounts
from db_reader import active_sessions, attachment_chat_hashes, contacts, latest_update, verify_database_keys, storage, message_sources, snapshot, display
from group_search import group_catalog, is_group_chat, matching_groups
from help_content import PAGES as HELP_PAGES
from jobs import Cancelled, export_directory, extract, plan_text, push, times
from model_catalog import FREE_TEXT_MODELS
from quota_service import sync_pushplus
from report_format import save_reading_copy
from scheduler import Scheduler, next_due
from secure_store import (
    load_config,
    load_database_key_backup,
    load_secrets,
    safe_error,
    save_config,
    save_secrets,
)
from task_control import check_cancel
from update_service import RELEASES_URL, choose_asset, download_verified, read_release
from usage_tracker import UsageTracker, format_usage
from version import VERSION

GEMINI_KEYS_URL = 'https://aistudio.google.com/api-keys'
PUSHPLUS_KEYS_URL = 'https://www.pushplus.plus/'
PUSHPLUS_SETUP_URL = 'https://www.pushplus.plus/doc/guide/openApi.html'
PUSHPLUS_SETUP = '''1. 用自己的微信登录 PushPlus 官网，在“我的 → 开发设置”中开启开放接口。
2. 按官网要求设置 secretKey（建议至少 32 位随机大小写字母和数字），保存到本机输入框。
3. 把本机请求所用的公网出口 IP 加入安全 IP。不是 127.0.0.1、192.168.x.x 或代理端口。
4. 同步接口使用“用户 Token”，不支持消息 Token；填写对应账号的 secretKey 后保存。
5. 点击“同步官网额度”。若返回 403 / IP 未授权，核对本机请求出口与该账号已保存的白名单是否一致。'''

TASK_NAMES = {
    'job': '手动导出 / 汇总',
    'export': '仅导出记录',
    'analysis': '导出与 Gemini 分析',
    'scheduled': '定时汇总',
    'groups': '刷新聊天列表',
    'health': '检查运行状态',
    'push': '测试手机推送',
    'quota': '查询 API 额度',
}


def scan_history_participants(cfg, secrets, rooms, cancel):
    import hashlib
    import sqlite3

    people = contacts(cfg, secrets, cancel)
    wanted = {'Msg_' + hashlib.md5(rid.encode()).hexdigest() for rid in rooms}
    members = set()
    missing = []
    for source in message_sources(storage(cfg)):
        check_cancel(cancel)
        try:
            with snapshot(source, secrets.get('db_keys', {}), cancel) as connection:
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if wanted & tables and 'Name2Id' not in tables:
                    missing.append(source.name)
                    continue
                for table in wanted & tables:
                    check_cancel(cancel)
                    members.update(
                        row[0]
                        for row in connection.execute(
                            f'SELECT DISTINCT n.user_name FROM "{table}" m JOIN Name2Id n ON n.rowid=m.real_sender_id'
                        )
                        if row[0]
                    )
        except Cancelled:
            raise
        except (KeyError, ValueError, RuntimeError, OSError, sqlite3.Error):
            missing.append(source.name)
    rows = [
        (uid, display(people, uid), str(people.get(uid, {}).get('nick_name') or ''), str(people.get(uid, {}).get('remark') or ''))
        for uid in members
    ]
    return sorted(rows, key=lambda row: (row[1].casefold(), row[0])), missing


def display_chat_name(name: str) -> str:
    return re.sub(r'([0-9#*])[\ufe0e\ufe0f]?\u20e3', r'\1', str(name or '')).replace('\U0001f51f', '10')


class ReportTracker:
    """Tracks determinate report progress, records, elapsed time, and ETA."""

    TITLES = {
        'export': '仅导出记录',
        'job': '导出、分析与推送',
        'analysis': '导出与分析',
        'scheduled': '定时日报',
    }

    def __init__(self, kind: str, started: float, stage: str):
        self.kind = kind
        self.title = self.TITLES.get(kind, '正在执行')
        self.started = started
        self.stage = stage
        self.state = 'running'
        self.counts: dict[str, int] = {}
        self.percent = 0.0
        self.elapsed = 0.0
        self.estimate: float | None = None
        self.waiting: float | None = None
        self.phase_start = (0.0, 0.0)

    def update(self, stage: str, percent: float, details: dict):
        self.stage = stage
        for key in ('scanned', 'matched', 'records', 'groups', 'group_index'):
            if key in details:
                self.counts[key] = int(details[key])
        if percent <= self.percent:
            return
        self.percent = float(percent)
        elapsed = time.monotonic() - self.started
        if round(percent) == 55:
            self.phase_start = (self.percent, elapsed)
            self.estimate = None
        base, start = self.phase_start
        if self.percent - base >= 3 and elapsed - start >= 1:
            self.estimate = elapsed + (elapsed - start) * (100.0 - self.percent) / (self.percent - base)

    def finish(self, outcome: str):
        self.elapsed = time.monotonic() - self.started
        self.state = {'done': 'done', 'cancel': 'idle'}.get(outcome, 'error')
        self.stage = {'done': '已完成', 'cancel': '已取消'}.get(outcome, '执行失败')
        if outcome == 'done':
            self.percent = 100.0

    @staticmethod
    def _fmt_duration(seconds: float) -> str:
        mins, secs = divmod(max(0, int(seconds)), 60)
        hours, mins = divmod(mins, 60)
        return (f'{hours} 小时 ' if hours else '') + (f'{mins} 分 ' if hours or mins else '') + f'{secs} 秒'

    def snapshot(self, cancelling: bool = False) -> dict:
        running = self.state == 'running'
        now_ref = self.waiting if self.waiting is not None else time.monotonic()
        elapsed = (now_ref - self.started) if running else self.elapsed
        clock = ('已用 ' if running else '用时 ') + self._fmt_duration(elapsed)
        stage = self.stage
        eta_text = ''
        c = self.counts
        if running and cancelling:
            stage = '正在取消'
        elif running and self.waiting is None:
            remaining = (self.estimate - elapsed) if self.estimate is not None else 0
            eta_text = ('预计剩余 ' + self._fmt_duration(max(1, round(remaining)))) if remaining > 0 else '剩余时间估算中'
            clock += '    ' + eta_text
            if c.get('group_index') and c.get('groups'):
                stage += f' · 第 {c["group_index"]}/{c["groups"]} 项'
        if 'records' in c:
            records_text = f'有效记录共 {c["records"]:,} 条'
        elif 'scanned' in c:
            records_text = f'已检查 {c["scanned"]:,} 条 · 有效 {c.get("matched", 0):,} 条'
        else:
            records_text = '正在统计记录…' if running else '未完成记录统计'
        return {
            'title': self.title,
            'state': self.state,
            'stage': stage,
            'percent': round(self.percent, 1),
            'caption': f'{self.title}  ·  {stage}  {self.percent:.0f}%',
            'recordsText': records_text,
            'clockText': clock,
            'etaText': eta_text,
            'counts': dict(c),
            'cancelling': bool(running and cancelling),
            'waitingApproval': self.waiting is not None,
        }


class LiquidBackend:
    """Thread-safe controller owning application state, tasks, scheduler, and SSE subscribers."""

    def __init__(self, ui_dir: Path | None = None, hooks: dict | None = None):
        self.ui_dir = Path(ui_dir or (APP_DIR / 'ui_dist'))
        self.hooks = hooks or {}
        self.token = pysecrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.subscribers: list[queue.Queue] = []

        self.cfg = load_config()
        self.secrets = load_secrets()
        self.offline_export_keys: dict | None = None
        self.usage = UsageTracker()
        self.scheduler = Scheduler()

        self.cancel = threading.Event()
        self.busy = False
        self.closing = False
        self.window_visible = True
        self.task_kind: str | None = None
        self.task_started: float | None = None
        self.active_schedule: str | None = None
        self.discard_on_cancel = False

        self.progress_percent = 0.0
        self.progress_stage = '等待任务'
        self.progress_text = '等待任务'
        self.progress_state = 'idle'  # idle | running | done | error
        self.report_tracker: ReportTracker | None = None
        self.last_task: tuple[str, str] | None = None
        self.status_text = self.cfg.get('last_run_status', '等待任务')
        self.generated_model = '本次模型：尚未生成 · 额度按所选模型统计'
        self.log_lines: list[str] = []

        # Chat catalog
        self.groups: dict[str, str] = {}
        self.group_aliases: dict[str, list[str]] = {}
        self.active_personal: set[str] | None = None

        # Pending plan confirmation
        self._pending_plan: dict | None = None

        # Wizard subprocess
        self.database_setup_process: subprocess.Popen | None = None

        # Update download state
        self._update_state: dict = {'release': None, 'asset': None, 'path': None, 'downloading': False, 'components': False}
        self._update_cancel = threading.Event()
        self._notified_versions: set[str] = set()

        # Timers
        self.startup_ready = time.monotonic() + 45
        self.next_wechat_check = 0.0
        self.wechat_running = False
        self.next_quota_sync = time.monotonic() + 15
        self.next_health = time.monotonic() + 30
        self.next_auto_update = time.monotonic() + 15
        self._bg_thread: threading.Thread | None = None

    def start_background_loops(self):
        if self._bg_thread is not None:
            return
        self._bg_thread = threading.Thread(target=self._background_loop, daemon=True)
        self._bg_thread.start()
        if self.secrets.get('db_keys'):
            threading.Timer(0.25, self.refresh_chats_async).start()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=256)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def emit(self, event: str, payload: dict):
        message = f'event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n'
        with self.lock:
            dead = []
            for q in self.subscribers:
                try:
                    q.put_nowait(message)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                if q in self.subscribers:
                    self.subscribers.remove(q)

    def broadcast_state(self):
        self.emit('state', self.get_state())

    def toast(self, title: str, description: str = '', kind: str = 'info'):
        self.emit('toast', {'title': title, 'description': description, 'kind': kind})

    def write_log(self, text: str):
        line = str(text or '').rstrip('\n')
        if not line:
            return
        with self.lock:
            self.log_lines.append(line)
            if len(self.log_lines) > 4000:
                self.log_lines = self.log_lines[-3000:]
        self.emit('log', {'line': line})

    def _usage_snapshot(self) -> dict:
        out = {}
        try:
            sources, current = [], []
            for service, label, model in [('gemini', 'Gemini', self.cfg['model']), ('pushplus', 'PushPlus', '')]:
                account = active_account(self.cfg, self.secrets, service, self.usage)
                limit_val = account_limit(self.cfg, account, service, model)
                info = self.usage.summary(service, bucket(account, model), limit_val)
                total = CredentialPool(self.cfg, self.secrets, service, self.usage).summary()
                title = f'{label} 合计（{total["groups"]} 组）'
                full_text = format_usage(title, total) if total['groups'] else f'{label}：未配置已启用凭据'
                match = re.search(r'(\d+)/(\d+).*?（([\d.]+)%）', full_text)
                if match:
                    used_n, limit_n, rem_pct = int(match[1]), int(match[2]), match[3]
                    badge = f'{label}  {used_n}/{limit_n}  余{rem_pct}%'
                else:
                    used_n, limit_n = 0, 0
                    badge = f'{label} · 待配置/确认'
                lim_str = '待确认' if info['limit'] is None else str(info['limit'])
                current.append(f'当前 {label} · {account["label"][:14]}：{info["used"]}/{lim_str} 次')
                src = info['source']
                brief = (
                    '官网同步' if src.startswith('官网同步')
                    else '截图校准' if src.startswith('截图校准')
                    else '手动校准' if src.startswith('手动')
                    else '本机估算'
                )
                sources.append(('G' if service == 'gemini' else 'P') + ': ' + brief)
                out[service] = {
                    'badge': badge,
                    'used': used_n,
                    'limit': limit_n,
                    'fullText': full_text,
                    'groups': total['groups'],
                }
            out['currentText'] = '\n'.join(current)
            out['sourceText'] = '；'.join(sources) + ' ｜本地 OCR/语音：0 次 API'
        except Exception:
            for service, label in [('gemini', 'Gemini'), ('pushplus', 'PushPlus')]:
                out[service] = {'badge': f'{label} · 待确认', 'used': 0, 'limit': 0, 'fullText': '读取失败', 'groups': 0}
            out['currentText'] = ''
            out['sourceText'] = '本地 OCR/语音：0 次 API'
        return out

    def _schedule_snapshot(self) -> dict:
        enabled = bool(self.cfg.get('enabled'))
        saved_groups = {rid: name for rid, name in self.cfg.get('selected_groups', {}).items() if is_group_chat(rid)}
        count = len(saved_groups)
        hours = self.cfg.get('schedule_times', '17:50, 21:30')
        if count:
            state_str = '定时计划已启用' if enabled else '定时计划已暂停'
            banner = f'{state_str} · {count} 个群 · {hours}'
        else:
            banner = '未设置定时计划'
        next_str = ''
        if enabled and count:
            try:
                next_str = next_due(datetime.now(), hours).strftime('%m-%d %H:%M')
            except ValueError:
                next_str = '时间格式有误'
        pending = self.scheduler.state.get('pending')
        pending_due = ''
        if pending and pending.get('id') != self.active_schedule:
            pending_due = str(pending.get('due', '')).replace('T', ' ')[:16]
        return {
            'enabled': enabled,
            'groupCount': count,
            'savedGroups': saved_groups,
            'scheduleTimes': hours,
            'banner': banner,
            'nextDue': next_str,
            'pendingDue': pending_due,
            'runningScheduled': bool(pending and pending.get('id') == self.active_schedule),
        }

    def get_state(self) -> dict:
        with self.lock:
            db_key_count = len(self.secrets.get('db_keys', {}))
            has_img_key = bool(self.secrets.get('image_key_hex'))
            ocr_installed = importlib.util.find_spec('rapidocr_onnxruntime') is not None
            voice_installed = (
                importlib.util.find_spec('sherpa_onnx') is not None and (MODEL_DIR / 'model.int8.onnx').is_file()
            )
            cancelling = self.busy and self.cancel.is_set()
            elapsed = max(0, int(time.monotonic() - (self.task_started or time.monotonic()))) if self.busy else 0
            try:
                exp_dir = str(export_directory(self.cfg))
            except Exception:
                exp_dir = self.cfg.get('export_dir', '')
            return {
                'version': VERSION,
                'appName': f'微信聊天总结分析助手',
                'fullAppName': APP_NAME,
                'tagline': TAGLINE,
                'authorEmail': AUTHOR_EMAIL,
                'hasDbKeys': db_key_count > 0,
                'dbKeyCount': db_key_count,
                'hasImageKey': has_img_key,
                'hasOfflineBackupKeys': self.offline_export_keys is not None,
                'keyStatus': f'数据库密钥：{db_key_count} 个 · 图片密钥：{"已保存" if has_img_key else "未初始化"}',
                'mediaStatus': {'ocrInstalled': ocr_installed, 'voiceInstalled': voice_installed},
                'config': {
                    'wechat_dir': self.cfg.get('wechat_dir', ''),
                    'export_dir': exp_dir,
                    'proxy_url': self.cfg.get('proxy_url', ''),
                    'model': self.cfg.get('model', FREE_TEXT_MODELS[0]),
                    'enable_image_ocr': bool(self.cfg.get('enable_image_ocr', True)),
                    'enable_voice_asr': bool(self.cfg.get('enable_voice_asr', True)),
                    'max_api_calls': int(self.cfg.get('max_api_calls', 100)),
                    'gemini_api_key': self.secrets.get('gemini_api_key', ''),
                    'pushplus_token': self.secrets.get('pushplus_token', ''),
                    'image_key_hex': self.secrets.get('image_key_hex', ''),
                },
                'models': list(FREE_TEXT_MODELS),
                'usage': self._usage_snapshot(),
                'schedule': self._schedule_snapshot(),
                'generatedModel': self.generated_model,
                'status': self.status_text,
                'busy': self.busy,
                'cancelling': cancelling,
                'taskKind': self.task_kind,
                'taskName': TASK_NAMES.get(self.task_kind, '任务') if self.task_kind else '',
                'taskElapsed': elapsed,
                'progressPercent': round(self.progress_percent, 1),
                'progressStage': self.progress_stage,
                'progressText': self.progress_text,
                'progressState': self.progress_state,
                'reportProgress': self.report_tracker.snapshot(cancelling) if self.report_tracker else None,
                'pendingPlan': self._pending_plan['public'] if self._pending_plan else None,
                'lastTask': {'name': self.last_task[0], 'result': self.last_task[1]} if self.last_task else None,
                'wizardOpen': bool(self.database_setup_process and self.database_setup_process.poll() is None),
                'urls': {
                    'geminiKeys': GEMINI_KEYS_URL,
                    'geminiLimits': GEMINI_LIMIT_URL,
                    'pushplusKeys': PUSHPLUS_KEYS_URL,
                    'pushplusLimits': PUSHPLUS_LIMIT_URL,
                    'pushplusSetup': PUSHPLUS_SETUP_URL,
                    'releases': RELEASES_URL,
                },
            }

    def get_help_data(self) -> dict:
        return {
            'pages': HELP_PAGES,
            'pushplusSetup': PUSHPLUS_SETUP,
            'authorEmail': AUTHOR_EMAIL,
        }

    def get_chats(self) -> dict:
        with self.lock:
            items = []
            group_total = 0
            person_total = 0
            active_set = self.active_personal
            sorted_matches = matching_groups(self.groups, self.group_aliases, '')
            for rid, name in sorted_matches:
                group_flag = is_group_chat(rid)
                if group_flag:
                    group_total += 1
                else:
                    person_total += 1
                other = [v for v in self.group_aliases.get(rid, []) if v != name]
                kind_label = '群名' if group_flag else '昵称'
                full_label = display_chat_name(name + (f'（{kind_label}：' + ' / '.join(other) + '）' if other else ''))
                is_active = True if (group_flag or active_set is None) else (rid in active_set)
                items.append({
                    'id': rid,
                    'name': display_chat_name(name),
                    'label': full_label,
                    'isGroup': group_flag,
                    'defaultVisible': is_active,
                    'searchBlob': ' '.join([rid, name, *self.group_aliases.get(rid, [])]).casefold(),
                })
            saved_daily = [rid for rid in self.cfg.get('selected_groups', {}) if is_group_chat(rid)]
            return {
                'items': items,
                'groupTotal': group_total,
                'personTotal': person_total,
                'activePersonalTotal': len(active_set) if active_set is not None else person_total,
                'hasActiveFilter': active_set is not None and person_total > len(active_set),
                'savedDailyGroups': saved_daily,
            }

    # -- Task execution ----------------------------------------------------
    def launch(self, task_fn, kind: str = 'job') -> tuple[bool, str]:
        with self.lock:
            if self.database_setup_process is not None and self.database_setup_process.poll() is None:
                msg = '密钥初始化向导尚未关闭，请完成初始化后再运行任务。'
                self.status_text = msg
                self.broadcast_state()
                return False, msg
            if self.busy:
                msg = '已有任务正在运行，请等待或取消当前任务。'
                self.status_text = msg
                self.broadcast_state()
                return False, msg
            self.busy = True
            self.discard_on_cancel = False
            self.task_kind = kind
            self.task_started = time.monotonic()
            self.progress_percent = 0.0
            self.progress_state = 'running'
            self.progress_stage = {
                'job': '本地预检',
                'export': '本地导出',
                'analysis': '本地预检',
                'scheduled': '定时任务本地预检',
                'groups': '刷新聊天列表',
                'health': '检查运行状态',
                'push': '测试手机推送',
                'quota': '查询 API 额度',
            }.get(kind, '正在执行')
            self.progress_text = f'{self.progress_stage} · 约 0%'
            self.cancel.clear()
            self.status_text = '正在执行…'
            determinate = kind in ('job', 'export', 'analysis', 'scheduled')
            if determinate:
                self.report_tracker = ReportTracker(kind, self.task_started, self.progress_stage)
            else:
                self.report_tracker = None

        if determinate and self.report_tracker:
            self.write_log(f'—— {datetime.now():%m-%d %H:%M:%S}  {self.report_tracker.title} ——')
            if kind != 'scheduled':
                self.emit('open_log', {})
        self.broadcast_state()

        def worker():
            try:
                result = task_fn()
                check_cancel(self.cancel)
                self._finish_task('done', (kind, result))
            except Cancelled as exc:
                self._finish_task('cancel', str(exc))
            except Exception as exc:
                if self.cancel.is_set():
                    self._finish_task('cancel', '任务已取消；当前请求已结束，未继续重试或推送')
                    return
                error = safe_error(exc, self.secrets)
                if kind not in ('export', 'analysis', 'health', 'quota', 'groups') and accounts(self.cfg, self.secrets, 'pushplus'):
                    try:
                        push(
                            self.secrets.get('pushplus_token', ''),
                            '⚠️ 运行异常提醒',
                            error,
                            self.cfg,
                            self.on_progress,
                            self.cancel,
                            secrets=self.secrets,
                        )
                        self._finish_task('error_sent', error)
                        return
                    except Cancelled as stopped:
                        self._finish_task('cancel', str(stopped))
                        return
                    except Exception:
                        error += '；异常推送未成功，将在自动运行启用时重试'
                self._finish_task('error', error)

        threading.Thread(target=worker, daemon=True).start()
        return True, 'started'

    def on_progress(self, value):
        if isinstance(value, dict):
            with self.lock:
                if value.get('model_version'):
                    self.generated_model = '本次实际模型：' + str(value['model_version'])
                if not self.cancel.is_set():
                    if 'percent' in value:
                        self.progress_percent = max(self.progress_percent, min(99.0, float(value['percent'])))
                    self.progress_stage = value.get('stage', self.progress_stage)
                    if self.report_tracker and self.report_tracker.state == 'running':
                        self.report_tracker.update(self.progress_stage, self.progress_percent, value)
                    if 'scanned' in value and not value.get('text'):
                        self.broadcast_state()
                        return
                text = str(value.get('text', '') or '')
        else:
            text = str(value or '')
        if self.cancel.is_set():
            return
        with self.lock:
            display_line = (text or self.progress_stage).splitlines()[0]
            self.status_text = display_line
            self.progress_text = f'{self.progress_stage} · 约 {self.progress_percent:.0f}% · {display_line[:75]}'
        if text:
            self.write_log(text)
        self.broadcast_state()

    def approve_plan(self, plan: dict) -> bool:
        ready = threading.Event()
        decision: dict[str, bool] = {}
        plan_id = uuid.uuid4().hex
        usage = self._usage_snapshot()
        prompt = plan_text(plan)
        if not plan.get('local_only'):
            prompt += '\n' + usage['gemini']['fullText'] + '\n' + usage['pushplus']['fullText']
        public_plan = {
            'id': plan_id,
            'title': '确认本次导出' if plan.get('local_only') else '确认分析与手机推送',
            'text': prompt,
            'localOnly': bool(plan.get('local_only')),
            'records': plan.get('records', 0),
            'groups': plan.get('groups', 0),
            'geminiEstimate': plan.get('gemini_estimate', 0),
            'pushplusEstimate': plan.get('pushplus_estimate', 0),
        }
        with self.lock:
            if self.cancel.is_set() or self.closing:
                return False
            if self.report_tracker:
                self.report_tracker.waiting = time.monotonic()
                self.progress_stage = self.report_tracker.stage = (
                    '等待确认导出' if plan.get('local_only') else '等待确认分析及推送'
                )
                self.progress_text = f'{self.progress_stage} · 55%'
            self._pending_plan = {'id': plan_id, 'ready': ready, 'decision': decision, 'public': public_plan}
        self.broadcast_state()
        self.emit('plan', public_plan)
        while not ready.wait(0.2):
            if self.cancel.is_set() or self.closing:
                with self.lock:
                    self._pending_plan = None
                return False
        with self.lock:
            if self.report_tracker and self.report_tracker.waiting is not None:
                self.report_tracker.started += time.monotonic() - self.report_tracker.waiting
                self.report_tracker.waiting = None
                self.report_tracker.stage = '导出记录' if decision.get('approved') else '正在取消'
            self._pending_plan = None
        self.broadcast_state()
        return decision.get('approved', False) and not self.cancel.is_set()

    def decide_plan(self, plan_id: str, approved: bool) -> bool:
        with self.lock:
            pending = self._pending_plan
            if not pending or (plan_id and pending['id'] != plan_id):
                return False
            pending['decision']['approved'] = bool(approved)
            pending['ready'].set()
            return True

    def cancel_task(self, discard: bool = True) -> dict:
        with self.lock:
            if not self.busy:
                self.status_text = '当前没有正在运行的任务'
                self.broadcast_state()
                return {'ok': False, 'message': self.status_text}
            self.discard_on_cancel = self.discard_on_cancel or discard
            if self._pending_plan:
                self._pending_plan['decision']['approved'] = False
                self._pending_plan['ready'].set()
            if not self.cancel.is_set():
                self.cancel.set()
                self.status_text = '正在取消：停止后续处理、重试和推送；等待当前操作返回'
                self.progress_text = '正在取消 · 等待当前操作结束'
        self.broadcast_state()
        return {'ok': True, 'message': self.status_text}

    def _finish_task(self, outcome: str, payload):
        chats_changed = False
        toast_payload = None
        with self.lock:
            finished_kind = self.task_kind
            self.busy = False
            if self.report_tracker and self.report_tracker.state == 'running':
                self.report_tracker.finish(outcome)
            if outcome == 'done':
                task, result = payload
                if task == 'groups':
                    if len(result) == 3:
                        self.groups, self.group_aliases, self.active_personal = result
                    else:
                        self.groups, self.group_aliases = result
                        self.active_personal = None
                    chats_changed = True
                    group_total = sum(1 for uid in self.groups if is_group_chat(uid))
                    person_total = len(self.groups) - group_total
                    if self.active_personal is not None and person_total > len(self.active_personal):
                        msg = f'列表读取成功：{group_total} 个群聊 + {len(self.active_personal)} 位常聊联系人（搜索可查全部 {person_total} 位好友）'
                    else:
                        msg = f'列表读取成功：共 {len(self.groups)} 项（{group_total} 个群聊、{person_total} 位联系人）'
                elif task == 'health':
                    if result == 'alert_sent':
                        self.cfg.pop('pending_alert', None)
                        msg = '上次异常提醒已提交 PushPlus'
                    elif isinstance(result, tuple):
                        self.cfg['last_stale_alert'] = time.time()
                        msg = result[1]
                    else:
                        msg = '数据库更新时间检查正常'
                elif task in ('job', 'scheduled'):
                    if task == 'scheduled':
                        self.scheduler.finish(self.active_schedule)
                        self.active_schedule = None
                    msg = f'任务完成，生成 {len(result)} 个本地文件；推送状态见运行日志'
                    toast_payload = ('汇总与推送完成', f'已生成 {len(result)} 个本地文件', 'success')
                elif task == 'analysis':
                    msg = f'分析完成，生成 {len(result)} 个本地文件'
                    toast_payload = ('Gemini 分析完成', f'已生成 {len(result)} 个本地文件', 'success')
                elif task == 'export':
                    msg = f'导出完成，生成 {len(result)} 个本地文件'
                    toast_payload = ('聊天记录导出完成', f'已保存 {len(result)} 份 Markdown 文件', 'success')
                elif task == 'quota':
                    values = result if isinstance(result, list) else [result]
                    for info in values:
                        if info.get('group', 'default') == 'default':
                            self.cfg['pushplus_daily_limit'] = info['limit']
                        else:
                            for account in self.secrets.get('pushplus_accounts', []):
                                if account.get('group', 'default').casefold() == info['group'].casefold():
                                    account['limit'] = info['limit']
                            save_secrets(self.secrets)
                    self.next_quota_sync = time.monotonic() + 1800
                    msg = f'PushPlus 官网校准完成：{len(values)} 组'
                    toast_payload = ('官网额度已同步', msg, 'success')
                elif task == 'push':
                    msg = str(result)
                    toast_payload = ('测试推送已提交', msg, 'success')
                else:
                    msg = str(result)
                self.progress_state = 'done'
                self.progress_percent = 100.0
                completed = {
                    'groups': '聊天列表读取完成',
                    'health': '状态检查完成',
                    'push': '测试推送已提交',
                    'quota': '额度查询完成',
                }.get(task, '任务已完成')
                self.progress_text = f'{completed} · 100%'
            elif outcome == 'cancel':
                msg = str(payload)
                self.progress_state = 'idle'
                self.progress_text = f'已取消 · 停止于约 {self.progress_percent:.0f}%'
            else:
                msg = '执行失败：' + str(payload)
                if outcome != 'error_sent' and finished_kind not in ('export', 'analysis', 'quota', 'groups'):
                    self.cfg['pending_alert'] = msg
                if finished_kind != 'export':
                    self.next_health = min(self.next_health, time.monotonic() + 20)
                self.progress_state = 'error'
                self.progress_text = f'未完成 · 停止于约 {self.progress_percent:.0f}%'
                toast_payload = ('执行未完成', str(payload)[:140], 'error')

            if self.active_schedule:
                if outcome == 'cancel' and self.discard_on_cancel:
                    try:
                        if self.scheduler.cancel(self.active_schedule):
                            msg += '。该次定时任务已撤销，不再重试。'
                    except OSError as exc:
                        msg += '。无法保存撤销状态：' + safe_error(exc, self.secrets)
                else:
                    self.scheduler.failed(datetime.now())
                self.active_schedule = None

            self.last_task = (TASK_NAMES.get(finished_kind, '任务'), msg)
            status = f'{datetime.now():%m-%d %H:%M} {msg}'
            if finished_kind != 'export':
                self.cfg['last_run_status'] = status
                try:
                    save_config(self.cfg)
                except OSError:
                    pass
            self.status_text = status

        self.write_log(status)
        if chats_changed:
            self.emit('chats_updated', self.get_chats())
        if toast_payload:
            self.toast(*toast_payload)
        self.broadcast_state()

    # -- Operations --------------------------------------------------------
    def refresh_chats_async(self) -> tuple[bool, str]:
        import hashlib

        with self.lock:
            self.secrets = load_secrets()
            cfg, secret = copy.deepcopy(self.cfg), copy.deepcopy(self.secrets)
            keep = tuple(rid for rid in cfg.get('selected_groups', ()) if is_group_chat(rid))

        def load_catalog():
            people = contacts(cfg, secret, self.cancel)
            sessions = active_sessions(cfg, secret, self.cancel)
            chats, aliases = group_catalog(people, sessions, keep)
            attach_md5 = attachment_chat_hashes(cfg)
            active = {
                uid
                for uid in chats
                if not is_group_chat(uid)
                and (
                    uid in sessions
                    or uid == 'filehelper'
                    or hashlib.md5(uid.encode()).hexdigest() in attach_md5
                )
            }
            return chats, aliases, active

        return self.launch(load_catalog, 'groups')

    def start_extract(
        self,
        rooms: list[str],
        start_str: str,
        end_str: str,
        person_filter: str,
        summarize: bool,
        enable_ocr: bool,
        enable_asr: bool,
    ) -> dict:
        if not rooms:
            raise ValueError('请先在左侧勾选至少一个群聊或联系人')
        start_dt = datetime.strptime(start_str.strip(), '%Y-%m-%d %H:%M')
        end_dt = datetime.strptime(end_str.strip(), '%Y-%m-%d %H:%M').replace(second=59)
        if start_dt > end_dt:
            raise ValueError('结束时间不能早于起始时间')
        with self.lock:
            cfg, secret = copy.deepcopy(self.cfg), copy.deepcopy(self.secrets)
            cfg.update(enable_image_ocr=bool(enable_ocr), enable_voice_asr=bool(enable_asr))
            if not summarize and self.offline_export_keys is not None:
                secret['db_keys'] = dict(self.offline_export_keys)
        kind = 'job' if summarize else 'export'
        ok, msg = self.launch(
            lambda: extract(
                cfg,
                secret,
                list(rooms),
                start_dt,
                end_dt,
                person_filter.strip(),
                bool(summarize),
                self.cancel,
                self.on_progress,
                self.approve_plan,
                history_batch=True,
                send_reports=bool(summarize),
            ),
            kind,
        )
        if ok and not summarize:
            with self.lock:
                self.offline_export_keys = None
        return {'ok': ok, 'message': msg}

    def query_participants(self, rooms: list[str]) -> dict:
        if not rooms:
            raise ValueError('请先在左侧勾选一个或多个群聊或联系人')
        if self.busy:
            raise ValueError('请等当前任务结束后再加载发言人列表')
        with self.lock:
            cfg, secret = copy.deepcopy(self.cfg), copy.deepcopy(self.secrets)
            if self.offline_export_keys is not None:
                secret['db_keys'] = dict(self.offline_export_keys)
        stop = threading.Event()
        rows, missing = scan_history_participants(cfg, secret, tuple(rooms), stop)
        return {
            'participants': [
                {'id': uid, 'name': name, 'nickname': nickname, 'remark': remark}
                for uid, name, nickname, remark in rows
            ],
            'missingShards': missing,
        }

    def save_daily_schedule(self, rooms: list[str], schedule_str: str, enable_ocr: bool, enable_asr: bool) -> dict:
        group_rooms = [rid for rid in rooms if is_group_chat(rid)]
        if not group_rooms:
            raise ValueError('定时日报仅支持群聊，不包含个人联系人。请至少勾选一个群聊。')
        normalized_times = ', '.join(times(schedule_str))
        with self.lock:
            selected_map = {rid: self.groups.get(rid, rid) for rid in group_rooms}
            cfg = dict(
                self.cfg,
                schedule_times=normalized_times,
                selected_groups=selected_map,
                enable_image_ocr=bool(enable_ocr),
                enable_voice_asr=bool(enable_asr),
            )
            save_config(cfg)
            self.cfg = cfg
            ignored = len(rooms) - len(group_rooms)
            note = '定时日报已保存'
            if ignored:
                note += f'（已自动忽略 {ignored} 位个人联系人）'
            if not cfg.get('enabled'):
                note += '，可点击“启用定时计划”开始自动运行'
            self.status_text = note
        self.broadcast_state()
        return {'ok': True, 'message': note, 'ignoredPersonal': ignored}

    def toggle_schedule(self) -> dict:
        with self.lock:
            enabling = not self.cfg.get('enabled')
            saved_groups = {rid: name for rid, name in self.cfg.get('selected_groups', {}).items() if is_group_chat(rid)}
            if enabling and (
                not saved_groups
                or not self.secrets.get('db_keys')
                or not any(a.get('enabled', True) for a in accounts(self.cfg, self.secrets, 'gemini'))
            ):
                raise ValueError('请先完成数据库密钥初始化、填写 Gemini API Key，并勾选群聊保存定时日报。')
            self.cfg['enabled'] = enabling
            if enabling:
                self.scheduler.activate(datetime.now())
            save_config(self.cfg)
            msg = '定时计划已启用' if enabling else '定时计划已暂停'
            self.status_text = msg
        self.broadcast_state()
        return {'ok': True, 'enabled': enabling, 'message': msg}

    def revoke_schedule(self) -> dict:
        with self.lock:
            cfg = dict(self.cfg, enabled=False, selected_groups={})
            previous_state = self.scheduler.state
            self.scheduler.clear_plan()
            try:
                save_config(cfg)
            except OSError:
                self.scheduler.replace_state(previous_state)
                raise
            self.cfg = cfg
            cancelling_now = self.busy and self.task_kind == 'scheduled'
        if cancelling_now:
            self.cancel_task(discard=True)
        with self.lock:
            self.status_text = '定时计划已撤销，正在停止本轮定时汇总' if cancelling_now else '定时计划已撤销'
        self.broadcast_state()
        return {'ok': True, 'message': self.status_text}

    def discard_pending_schedule(self) -> dict:
        with self.lock:
            pending = self.scheduler.state.get('pending')
            if not pending or pending.get('id') == self.active_schedule:
                return {'ok': False, 'message': '当前没有可撤销的待重试定时任务'}
            if self.scheduler.cancel(pending['id']):
                self.status_text = '该次待重试的定时任务已撤销'
        self.broadcast_state()
        return {'ok': True, 'message': self.status_text}

    def save_base_config(self, payload: dict) -> dict:
        with self.lock:
            if self.busy:
                raise ValueError('任务正在运行中，请等待任务结束后再保存基础配置')
            newcfg = copy.deepcopy(self.cfg)
            secret = load_secrets()
            for key in ('wechat_dir', 'export_dir', 'proxy_url', 'model', 'enable_image_ocr', 'enable_voice_asr'):
                if key in payload:
                    val = payload[key]
                    newcfg[key] = val.strip() if isinstance(val, str) else bool(val)
            for key in ('gemini_api_key', 'pushplus_token', 'image_key_hex'):
                if key in payload and isinstance(payload[key], str):
                    secret[key] = payload[key].strip()
            if secret.get('image_key_hex'):
                try:
                    raw = bytes.fromhex(secret['image_key_hex'])
                except ValueError as exc:
                    raise ValueError('V2 图片密钥必须是 32 位十六进制字符串') from exc
                if len(raw) != 16:
                    raise ValueError('V2 图片密钥必须是 32 位十六进制字符串')
            if not str(newcfg.get('model', '')).strip():
                raise ValueError('Gemini 模型名称不能为空')
            folder = export_directory(newcfg)
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=folder):
                pass
            save_secrets(secret)
            save_config(newcfg)
            if newcfg.get('wechat_dir') != self.cfg.get('wechat_dir'):
                self.offline_export_keys = None
            self.cfg, self.secrets = newcfg, secret
            self.status_text = '基础参数已保存。可点击“刷新列表”验证。'
        self.broadcast_state()
        return {'ok': True, 'message': self.status_text}

    def get_credentials_data(self) -> dict:
        with self.lock:
            result = {}
            for service in ('gemini', 'pushplus'):
                model = self.cfg.get('model', '') if service == 'gemini' else ''
                items = accounts(self.cfg, self.secrets, service, include_empty=True)
                active_id = self.usage.active(service)
                groups = list(dict.fromkeys(['default'] + [a.get('group', 'default') for a in items]))
                serialized = []
                for idx, item in enumerate(items, 1):
                    lim = account_limit(self.cfg, item, service, model)
                    info = self.usage.summary(service, bucket(item, model), lim)
                    state = (
                        '未填写' if not item.get('key')
                        else '停用' if not item.get('enabled', True)
                        else '当前' if item['id'] == active_id
                        else '备用'
                    )
                    serialized.append({
                        'id': item['id'],
                        'index': idx,
                        'label': item.get('label', ''),
                        'key': item.get('key', ''),
                        'group': item.get('group', 'default'),
                        'secret_key': item.get('secret_key', ''),
                        'enabled': bool(item.get('enabled', True)),
                        'auto_sync': bool(item.get('auto_sync', True)),
                        'limit': '' if lim is None else str(lim),
                        'usageText': format_usage('', info).lstrip('：'),
                        'state': state,
                        'detailText': (
                            f'统计日 {info["day"]} · {info["source"]} · 本机请求 {info["local"]} 次 · 返回 Token {info["tokens"]:,}'
                        ),
                    })
                result[service] = {
                    'items': serialized,
                    'groups': groups,
                    'model': model,
                    'maxApiCalls': int(self.cfg.get('max_api_calls', 100)),
                }
            return result

    def save_credential_item(self, payload: dict) -> dict:
        with self.lock:
            if self.busy:
                raise ValueError('请等待当前任务完成后再保存凭据设置')
            service = payload.get('service')
            if service not in ('gemini', 'pushplus'):
                raise ValueError('未知服务类型')
            model = self.cfg.get('model', '') if service == 'gemini' else ''
            items = accounts(self.cfg, self.secrets, service, include_empty=True)
            action = payload.get('action', 'save')
            target_id = payload.get('id', 'primary')

            if action == 'delete':
                if target_id == 'primary':
                    raise ValueError('主项可清空或停用，不能删除')
                items = [a for a in items if a['id'] != target_id]
                cfg, secrets_data = copy.deepcopy(self.cfg), load_secrets()
                store_accounts(cfg, secrets_data, service, items)
                save_secrets(secrets_data)
                save_config(cfg)
                self.cfg, self.secrets = cfg, secrets_data
                self.status_text = '备用凭据已删除'
                self.broadcast_state()
                return {'ok': True, 'data': self.get_credentials_data()}

            item = next((a for a in items if a['id'] == target_id), None)
            if item is None:
                item = {
                    'id': target_id or uuid.uuid4().hex,
                    'label': f'备用 {len(items)}',
                    'key': '',
                    'group': 'default',
                    'enabled': True,
                    'auto_sync': True,
                }
                items.append(item)

            item['label'] = str(payload.get('label', '')).strip()
            item['key'] = str(payload.get('key', '')).strip()
            group_val = str(payload.get('group', 'default')).strip()
            if group_val == '__new__':
                existing = {a.get('group', 'default').casefold() for a in items}
                n = 1
                while f'独立组 {n}' in existing:
                    n += 1
                group_val = f'独立组 {n}'
            if not item['label'] or not group_val:
                raise ValueError('请填写凭据名称和额度组')
            if item['id'] == 'primary':
                group_val = 'default'
            item['group'] = group_val.casefold()
            if item['id'] != 'primary' and not item['key']:
                raise ValueError('请填写新增凭据的 Key / Token')
            item['secret_key'] = str(payload.get('secret_key', '')).strip()
            item['enabled'] = bool(payload.get('enabled', True))
            item['auto_sync'] = bool(payload.get('auto_sync', True))

            raw_limit = str(payload.get('limit', '')).strip()
            limit = None if not raw_limit else int(raw_limit)
            if limit is not None and limit < 0:
                raise ValueError('每日额度不能为负数')
            raw_used = str(payload.get('used', '')).strip()
            if raw_used and int(raw_used) < 0:
                raise ValueError('今日已用次数不能为负数')

            cfg, secrets_data = copy.deepcopy(self.cfg), load_secrets()
            if service == 'gemini' and 'max_api_calls' in payload:
                maximum = int(payload['max_api_calls'])
                if maximum < 1:
                    raise ValueError('单任务请求上限至少为 1')
                cfg['max_api_calls'] = maximum

            if item['group'] == 'default':
                if service == 'gemini':
                    cfg.setdefault('gemini_daily_limits', {})[model] = limit
                else:
                    cfg['pushplus_daily_limit'] = limit
            else:
                for other in items:
                    if other.get('group', 'default').casefold() == item['group']:
                        if service == 'gemini':
                            other.setdefault('limits', {})[model] = limit
                        else:
                            other['limit'] = limit

            store_accounts(cfg, secrets_data, service, items)
            save_secrets(secrets_data)
            save_config(cfg)
            self.cfg, self.secrets = cfg, secrets_data
            if raw_used:
                self.usage.calibrate(service, int(raw_used), bucket(item, model))
            self.status_text = '凭据与额度设置已保存'

        self.broadcast_state()
        return {'ok': True, 'selectedId': item['id'], 'data': self.get_credentials_data()}

    def sync_pushplus_account(self, account_id: str) -> dict:
        with self.lock:
            items = accounts(self.cfg, self.secrets, 'pushplus', include_empty=True)
            item = next((copy.deepcopy(a) for a in items if a['id'] == account_id), None)
            if not item or not item.get('secret_key', '').strip():
                raise ValueError('请先填写并保存该 PushPlus 账号的 secretKey')
            secret_copy = copy.deepcopy(self.secrets)
        ok, msg = self.launch(lambda: sync_pushplus(secret_copy, self.usage, item, self.cancel), 'quota')
        return {'ok': ok, 'message': msg}

    def open_key_wizard(self) -> dict:
        from database_key_setup import REQUIRED_FILES

        with self.lock:
            if self.busy:
                raise ValueError('请先等待当前任务结束，再打开数据库或图片密钥向导')
            if self.database_setup_process is not None and self.database_setup_process.poll() is None:
                raise ValueError('离线初始化向导已经打开，请在任务栏切换查看')
            missing = [name for name in REQUIRED_FILES if not (APP_DIR / name).is_file()]
            if missing:
                raise ValueError('初始化组件缺失，请重新安装完整安装包：' + '、'.join(missing))
            if self.cfg.get('enabled'):
                raise ValueError('请先暂停定时计划自动运行，再打开密钥初始化向导')
            if not str(self.cfg.get('wechat_dir', '')).strip():
                raise ValueError('请先在基础配置中选择包含 db_storage 的微信账号目录并保存')
            interpreter = Path(sys.executable).with_name('pythonw.exe')
            if not interpreter.is_file():
                interpreter = Path(sys.executable)
            proc = subprocess.Popen([str(interpreter), str(APP_DIR / 'initialize_offline.pyw')], cwd=APP_DIR)
            self.database_setup_process = proc
            self.status_text = '离线初始化向导已打开，请按向导步骤操作。'

        self.broadcast_state()

        def watch():
            proc.wait()
            with self.lock:
                self.database_setup_process = None
                self.secrets = load_secrets()
                count = len(self.secrets.get('db_keys', {}))
                img_ok = bool(self.secrets.get('image_key_hex'))
                self.status_text = f'密钥向导已关闭：数据库密钥 {count} 个，图片密钥{"已保存" if img_ok else "未初始化"}。'
            self.toast('密钥状态已刷新', self.status_text, 'success')
            self.broadcast_state()
            if count > 0 and not self.busy:
                self.refresh_chats_async()

        threading.Thread(target=watch, daemon=True).start()
        return {'ok': True, 'message': self.status_text}

    def check_export_sources(self) -> dict:
        with self.lock:
            keys = self.offline_export_keys or self.secrets.get('db_keys', {})
            cfg_copy = copy.deepcopy(self.cfg)
        verify_database_keys(cfg_copy, keys)
        return {'ok': True, 'message': '联系人数据库及全部消息分库均通过凭据校验，可以导出记录。'}

    def import_backup_keys(self) -> dict:
        picker = self.hooks.get('pick_file')
        if not picker:
            raise ValueError('当前窗口不支持文件选择器')
        path = picker('选择本机的 WeChatSummary 凭据备份', [('WeChatSummary 凭据备份', '*.dpapi')])
        if not path:
            return {'ok': False, 'cancelled': True}
        with self.lock:
            self.offline_export_keys = None
            backup = load_database_key_backup(path)
            verified = verify_database_keys(self.cfg, self.secrets.get('db_keys', {}), backup)
            self.offline_export_keys = verified
            self.status_text = '离线凭据备份已验证，可用于下一次“仅导出记录”任务'
        self.broadcast_state()
        return {
            'ok': True,
            'message': '凭据已通过校验。请选择会话与时间范围后点击“仅导出记录”，任务结束后将自动清除临时凭据。',
        }

    def test_phone_push(self) -> dict:
        with self.lock:
            token = self.secrets.get('pushplus_token', '')
            cfg_copy, secret_copy = copy.deepcopy(self.cfg), copy.deepcopy(self.secrets)
        ok, msg = self.launch(
            lambda: push(
                token,
                APP_NAME + ' 测试',
                '这是一条由本机 Liquid Glass 配置界面发起的测试消息。',
                cfg_copy,
                self.on_progress,
                self.cancel,
                secrets=secret_copy,
            ),
            'push',
        )
        return {'ok': ok, 'message': msg}

    def open_exports_folder(self) -> dict:
        folder = export_directory(self.cfg)
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)
        return {'ok': True, 'path': str(folder)}

    def pick_folder(self, title: str, initial: str = '') -> dict:
        picker = self.hooks.get('pick_folder')
        if not picker:
            raise ValueError('当前窗口不支持目录选择器')
        chosen = picker(title, initial)
        return {'ok': bool(chosen), 'path': chosen or ''}

    def reformat_markdown_file(self) -> dict:
        picker = self.hooks.get('pick_file')
        if not picker:
            raise ValueError('当前窗口不支持文件选择器')
        path = picker('选择已有的摘要 Markdown（0 次 API 调用）', [('Markdown 摘要', '*.md')])
        if not path:
            return {'ok': False, 'cancelled': True}
        result = save_reading_copy(path)
        webbrowser.open(result.resolve().as_uri())
        return {'ok': True, 'path': str(result), 'message': f'已生成 HTML 阅读版：{result.name}（0 次 API 调用）'}

    # -- Software updates & media components -------------------------------
    def check_release_info(self, components: bool = False) -> dict:
        rel = read_release()
        asset = choose_asset(rel, INSTALLED, components)
        if rel.get('newer') and not components:
            self._notified_versions.add(rel['version'])
        ocr = importlib.util.find_spec('rapidocr_onnxruntime') is not None
        voice = importlib.util.find_spec('sherpa_onnx') is not None and (MODEL_DIR / 'model.int8.onnx').is_file()
        with self.lock:
            self._update_state = {
                'release': rel,
                'asset': asset,
                'path': None,
                'downloading': False,
                'components': bool(components),
            }
        return {
            'currentVersion': VERSION,
            'latestVersion': rel['version'],
            'newer': bool(rel['newer']),
            'components': bool(components),
            'assetName': asset['name'],
            'sizeMB': round(asset['size'] / 1024**2, 1),
            'notes': rel.get('notes', ''),
            'ocrInstalled': ocr,
            'voiceInstalled': voice,
            'releasesUrl': RELEASES_URL,
        }

    def download_release_asset(self) -> dict:
        with self.lock:
            asset = self._update_state.get('asset')
            if not asset:
                raise ValueError('请先检查更新版本')
            if self._update_state.get('downloading'):
                return {'ok': True, 'message': '正在下载中'}
            self._update_state['downloading'] = True
            self._update_state['path'] = None
            self._update_cancel.clear()

        def worker():
            try:
                path = download_verified(
                    asset,
                    DATA_DIR / 'updates',
                    lambda n, total: self.emit(
                        'update_progress',
                        {
                            'downloadedMB': round(n / 1024**2, 1),
                            'totalMB': round(total / 1024**2, 1),
                            'percent': round(100 * n / max(1, total), 1),
                        },
                    ),
                    self._update_cancel.is_set,
                )
                with self.lock:
                    self._update_state['path'] = path
                    self._update_state['downloading'] = False
                self.emit('update_ready', {'path': str(path), 'name': Path(path).name})
            except Exception as exc:
                with self.lock:
                    self._update_state['downloading'] = False
                self.emit('update_error', {'error': str(exc)})

        threading.Thread(target=worker, daemon=True).start()
        return {'ok': True}

    def cancel_update_download(self) -> dict:
        self._update_cancel.set()
        return {'ok': True}

    def install_downloaded_update(self) -> dict:
        with self.lock:
            if self.busy:
                raise ValueError('请等待当前任务结束后再安装更新')
            path = self._update_state.get('path')
            if not path or not Path(path).is_file():
                raise ValueError('安装包尚未下载完成')
        args = [str(path), '/NORESTART']
        if INSTALLED:
            args.append('/DIR=' + str(APP_DIR))
        subprocess.Popen(args, cwd=Path(path).parent)
        self.request_exit()
        return {'ok': True}

    # -- Window & background loops -----------------------------------------
    def hide_window(self) -> dict:
        self.window_visible = False
        fn = self.hooks.get('hide_window')
        if fn:
            fn()
        return {'ok': True}

    def show_window(self) -> dict:
        self.window_visible = True
        with self.lock:
            if not self.busy:
                self.secrets = load_secrets()
        fn = self.hooks.get('show_window')
        if fn:
            fn()
        self.broadcast_state()
        return {'ok': True}

    def request_exit(self) -> dict:
        with self.lock:
            if self.busy:
                self.cancel_task(discard=False)
                return {'ok': False, 'busy': True, 'message': '已请求取消正在运行的任务，请等待当前操作返回后再退出。'}
            self.closing = True
        fn = self.hooks.get('request_exit')
        if fn:
            threading.Timer(0.05, fn).start()
        return {'ok': True}

    def _run_health_check(self):
        with self.lock:
            cfg, secret = copy.deepcopy(self.cfg), copy.deepcopy(self.secrets)

        def check():
            check_cancel(self.cancel)
            pending = cfg.get('pending_alert')
            if pending:
                push(secret.get('pushplus_token', ''), '⚠️ 运行异常提醒', pending, cfg, self.on_progress, self.cancel, secrets=secret)
                return 'alert_sent'
            last = latest_update(cfg)
            if last and time.time() - last > 18 * 3600 and time.time() - cfg.get('last_stale_alert', 0) > 6 * 3600:
                hours = (time.time() - last) / 3600
                warning = f'消息数据库及 WAL 已约 {hours:.1f} 小时未更新，可能未同步或无新消息；仅凭文件时间不能确认微信掉线。'
                push(secret.get('pushplus_token', ''), '⚠️ 运行异常提醒', warning, cfg, self.on_progress, self.cancel, secrets=secret)
                return ('stale', warning)
            return 'health_ok'

        self.launch(check, 'health')

    def _background_loop(self):
        while not self.closing:
            time.sleep(5)
            if self.closing:
                break
            now_mono = time.monotonic()

            # 1. Background formal update check (every 6h, 30m retry on offline)
            if now_mono >= self.next_auto_update and not self.busy:
                try:
                    rel = read_release()
                    choose_asset(rel, INSTALLED, False)
                    self.next_auto_update = now_mono + 6 * 3600
                    if rel.get('newer') and rel['version'] not in self._notified_versions and self.window_visible:
                        self._notified_versions.add(rel['version'])
                        self.emit('update_available', {'version': rel['version'], 'notes': rel.get('notes', '')})
                except Exception:
                    self.next_auto_update = now_mono + 1800

            # 2. Background PushPlus quota sync (every 30m)
            if not self.busy and now_mono >= self.next_quota_sync:
                self.next_quota_sync = now_mono + 1800
                with self.lock:
                    cands = [
                        a
                        for a in accounts(self.cfg, self.secrets, 'pushplus')
                        if a.get('enabled', True) and a.get('auto_sync', True) and a.get('secret_key')
                    ]
                    cands = list({bucket(a): a for a in reversed(cands)}.values())
                    secret_copy = copy.deepcopy(self.secrets)
                if cands:
                    self.launch(lambda: [sync_pushplus(secret_copy, self.usage, a, self.cancel) for a in cands], 'quota')
                    continue

            # 3. Recurring daily group schedule
            if self.cfg.get('enabled') and not self.busy and now_mono >= self.startup_ready:
                if now_mono >= self.next_wechat_check:
                    try:
                        res = subprocess.run(
                            ['tasklist', '/FI', 'IMAGENAME eq Weixin.exe', '/FO', 'CSV', '/NH'],
                            capture_output=True,
                            text=True,
                            timeout=8,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                        )
                        self.wechat_running = res.returncode == 0 and 'weixin.exe' in res.stdout.lower()
                    except (OSError, subprocess.TimeoutExpired):
                        self.wechat_running = False
                    self.next_wechat_check = now_mono + 30
                if not self.wechat_running:
                    with self.lock:
                        self.status_text = '等待微信启动和同步；错过的定时任务已保留'
                    self.broadcast_state()
                    continue
                with self.lock:
                    scheduled_groups = {
                        rid: name for rid, name in self.cfg.get('selected_groups', {}).items() if is_group_chat(rid)
                    }
                    job = self.scheduler.prepare(datetime.now(), self.cfg.get('schedule_times', '17:50'), scheduled_groups)
                if job:
                    with self.lock:
                        cfg_copy, secret_copy = copy.deepcopy(self.cfg), load_secrets()
                        cfg_copy['scheduled_job_id'] = job['id']
                        self.active_schedule = job['id']
                    self.launch(
                        lambda: extract(
                            cfg_copy,
                            secret_copy,
                            job['rooms'],
                            datetime.fromisoformat(job['start']),
                            datetime.fromisoformat(job['end']),
                            '',
                            True,
                            self.cancel,
                            self.on_progress,
                        ),
                        'scheduled',
                    )
                elif now_mono >= self.next_health:
                    self.next_health = now_mono + 900
                    self._run_health_check()


class LiquidHTTPServer:
    """Ephemeral loopback HTTP + SSE server serving ui_dist and /api/*."""

    def __init__(self, backend: LiquidBackend):
        self.backend = backend
        self.httpd: ThreadingHTTPServer | None = None
        self.port = 0

    def start(self) -> str:
        backend = self.backend

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, fmt, *args):
                return

            def _authorized(self, parsed) -> bool:
                header_tok = self.headers.get('X-Liquid-Token', '')
                if header_tok and pysecrets.compare_digest(header_tok, backend.token):
                    return True
                qs = parse_qs(parsed.query)
                q_tok = (qs.get('token') or [''])[0]
                return bool(q_tok and pysecrets.compare_digest(q_tok, backend.token))

            def _send_json(self, status: int, data: dict):
                raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                parsed = urlparse(self.path)
                path = parsed.path

                if path == '/api/events':
                    if not self._authorized(parsed):
                        self._send_json(HTTPStatus.FORBIDDEN, {'error': 'forbidden'})
                        return
                    self.send_response(HTTPStatus.OK)
                    self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                    self.send_header('Cache-Control', 'no-cache')
                    self.send_header('Connection', 'keep-alive')
                    self.end_headers()
                    q = backend.subscribe()
                    try:
                        init = f'event: state\ndata: {json.dumps(backend.get_state(), ensure_ascii=False)}\n\n'
                        self.wfile.write(init.encode('utf-8'))
                        self.wfile.flush()
                        while not backend.closing:
                            try:
                                msg = q.get(timeout=15)
                                self.wfile.write(msg.encode('utf-8'))
                                self.wfile.flush()
                            except queue.Empty:
                                self.wfile.write(b': keepalive\n\n')
                                self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        pass
                    finally:
                        backend.unsubscribe(q)
                    return

                if path.startswith('/api/'):
                    if not self._authorized(parsed):
                        self._send_json(HTTPStatus.FORBIDDEN, {'error': 'forbidden'})
                        return
                    try:
                        if path == '/api/state':
                            self._send_json(HTTPStatus.OK, backend.get_state())
                        elif path == '/api/chats':
                            self._send_json(HTTPStatus.OK, backend.get_chats())
                        elif path == '/api/logs':
                            with backend.lock:
                                lines = list(backend.log_lines)
                            self._send_json(HTTPStatus.OK, {'lines': lines})
                        elif path == '/api/credentials':
                            self._send_json(HTTPStatus.OK, backend.get_credentials_data())
                        elif path == '/api/help':
                            self._send_json(HTTPStatus.OK, backend.get_help_data())
                        else:
                            self._send_json(HTTPStatus.NOT_FOUND, {'error': 'not found'})
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {'error': safe_error(exc, backend.secrets)})
                    return

                if path in ('/brand-logo.png', '/favicon.ico'):
                    asset_file = APP_DIR / 'assets' / ('wechat-summary.png' if path == '/brand-logo.png' else 'wechat-summary.ico')
                    if not asset_file.is_file():
                        asset_file = APP_DIR / 'assets' / 'wechat-summary.ico'
                    if asset_file.is_file():
                        raw = asset_file.read_bytes()
                        ctype = 'image/png' if asset_file.suffix.lower() == '.png' else 'image/x-icon'
                        self.send_response(HTTPStatus.OK)
                        self.send_header('Content-Type', ctype)
                        self.send_header('Content-Length', str(len(raw)))
                        self.send_header('Cache-Control', 'no-cache')
                        self.end_headers()
                        self.wfile.write(raw)
                        return

                # Serve static frontend bundle from backend.ui_dir
                rel = path.lstrip('/') or 'index.html'
                target = (backend.ui_dir / rel).resolve()
                ui_root = backend.ui_dir.resolve()
                if not str(target).startswith(str(ui_root)) or not target.is_file():
                    target = ui_root / 'index.html'
                if not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {'error': 'UI bundle missing'})
                    return
                if target.name == 'index.html':
                    html = target.read_text(encoding='utf-8')
                    inject = f'<script>window.__LIQUID_TOKEN__={json.dumps(backend.token)};</script>'
                    html = html.replace('</head>', inject + '</head>', 1)
                    raw = html.encode('utf-8')
                    ctype = 'text/html; charset=utf-8'
                else:
                    raw = target.read_bytes()
                    guessed, _ = mimetypes.guess_type(target.name)
                    ctype = guessed or 'application/octet-stream'
                self.send_response(HTTPStatus.OK)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-cache' if target.name == 'index.html' else 'max-age=3600')
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                parsed = urlparse(self.path)
                if not self._authorized(parsed):
                    self._send_json(HTTPStatus.FORBIDDEN, {'error': 'forbidden'})
                    return
                length = int(self.headers.get('Content-Length', '0') or '0')
                body = json.loads(self.rfile.read(length).decode('utf-8')) if length > 0 else {}
                path = parsed.path
                try:
                    if path == '/api/chats/refresh':
                        ok, msg = backend.refresh_chats_async()
                        self._send_json(HTTPStatus.OK, {'ok': ok, 'message': msg})
                    elif path == '/api/extract':
                        res = backend.start_extract(
                            rooms=body.get('rooms', []),
                            start_str=body.get('start', ''),
                            end_str=body.get('end', ''),
                            person_filter=body.get('person', ''),
                            summarize=bool(body.get('summarize', False)),
                            enable_ocr=bool(body.get('enable_image_ocr', True)),
                            enable_asr=bool(body.get('enable_voice_asr', True)),
                        )
                        self._send_json(HTTPStatus.OK, res)
                    elif path == '/api/plan/decide':
                        ok = backend.decide_plan(body.get('id', ''), bool(body.get('approved', False)))
                        self._send_json(HTTPStatus.OK, {'ok': ok})
                    elif path == '/api/task/cancel':
                        self._send_json(HTTPStatus.OK, backend.cancel_task(bool(body.get('discard', True))))
                    elif path == '/api/participants':
                        self._send_json(HTTPStatus.OK, backend.query_participants(body.get('rooms', [])))
                    elif path == '/api/schedule/save':
                        self._send_json(
                            HTTPStatus.OK,
                            backend.save_daily_schedule(
                                body.get('rooms', []),
                                body.get('schedule_times', ''),
                                bool(body.get('enable_image_ocr', True)),
                                bool(body.get('enable_voice_asr', True)),
                            ),
                        )
                    elif path == '/api/schedule/toggle':
                        self._send_json(HTTPStatus.OK, backend.toggle_schedule())
                    elif path == '/api/schedule/revoke':
                        self._send_json(HTTPStatus.OK, backend.revoke_schedule())
                    elif path == '/api/schedule/discard_pending':
                        self._send_json(HTTPStatus.OK, backend.discard_pending_schedule())
                    elif path == '/api/config/save':
                        self._send_json(HTTPStatus.OK, backend.save_base_config(body))
                    elif path == '/api/credentials/save':
                        self._send_json(HTTPStatus.OK, backend.save_credential_item(body))
                    elif path == '/api/credentials/sync_pushplus':
                        self._send_json(HTTPStatus.OK, backend.sync_pushplus_account(body.get('id', 'primary')))
                    elif path == '/api/keys/wizard':
                        self._send_json(HTTPStatus.OK, backend.open_key_wizard())
                    elif path == '/api/keys/check_sources':
                        self._send_json(HTTPStatus.OK, backend.check_export_sources())
                    elif path == '/api/keys/import_backup':
                        self._send_json(HTTPStatus.OK, backend.import_backup_keys())
                    elif path == '/api/push/test':
                        self._send_json(HTTPStatus.OK, backend.test_phone_push())
                    elif path == '/api/exports/open':
                        self._send_json(HTTPStatus.OK, backend.open_exports_folder())
                    elif path == '/api/dialog/pick_folder':
                        self._send_json(HTTPStatus.OK, backend.pick_folder(body.get('title', '选择文件夹'), body.get('initial', '')))
                    elif path == '/api/help/reformat_markdown':
                        self._send_json(HTTPStatus.OK, backend.reformat_markdown_file())
                    elif path == '/api/help/open_asset':
                        asset_name = body.get('name', '')
                        allowed = {'总结模板预览.html', '软件使用说明.html'}
                        if asset_name not in allowed:
                            raise ValueError('不允许打开未知本地资源')
                        webbrowser.open((APP_DIR / asset_name).resolve().as_uri())
                        self._send_json(HTTPStatus.OK, {'ok': True})
                    elif path == '/api/help/open_url':
                        url = str(body.get('url', '')).strip()
                        if urlparse(url).scheme in ('http', 'https', 'mailto'):
                            webbrowser.open(url)
                        self._send_json(HTTPStatus.OK, {'ok': True})
                    elif path == '/api/updates/check':
                        self._send_json(HTTPStatus.OK, backend.check_release_info(bool(body.get('components', False))))
                    elif path == '/api/updates/download':
                        self._send_json(HTTPStatus.OK, backend.download_release_asset())
                    elif path == '/api/updates/cancel':
                        self._send_json(HTTPStatus.OK, backend.cancel_update_download())
                    elif path == '/api/updates/install':
                        self._send_json(HTTPStatus.OK, backend.install_downloaded_update())
                    elif path == '/api/window/hide':
                        self._send_json(HTTPStatus.OK, backend.hide_window())
                    elif path == '/api/window/exit':
                        self._send_json(HTTPStatus.OK, backend.request_exit())
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {'error': 'not found'})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {'error': safe_error(exc, backend.secrets)})

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return f'http://127.0.0.1:{self.port}/'

    def stop(self):
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
