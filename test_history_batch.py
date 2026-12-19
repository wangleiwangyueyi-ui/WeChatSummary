"""Offline end-to-end checks for history group selection and per-room files."""
from contextlib import ExitStack
import copy
from datetime import datetime, timedelta
import importlib.machinery
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import customtkinter as ctk
import jobs
import history_selectors as selectors
from secure_store import DEFAULT

gui = importlib.machinery.SourceFileLoader('history_batch_gui', str(Path(__file__).with_name('wechat_gui.pyw'))).load_module()


# Exercise the actual dispatch loop with deterministic progress events.
launch_report, poll_events = gui.App.launch, gui.App.poll


def descendants(parent, kind):
    for child in parent.winfo_children():
        if isinstance(child, kind):
            yield child
        yield from descendants(child, kind)


class HistoryBatchUI(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        cfg = copy.deepcopy(DEFAULT)
        cfg['selected_groups'] = {'other@chatroom': '日常群'}
        stack.enter_context(patch.object(gui, 'load_config', return_value=cfg))
        stack.enter_context(patch.object(gui, 'load_secrets', return_value={}))
        stack.enter_context(patch.object(gui.App, 'poll'))
        stack.enter_context(patch.object(gui.App, 'tick'))
        stack.enter_context(patch('auto_update.start_auto_updates'))
        self.error = stack.enter_context(patch.object(gui.messagebox, 'showerror'))
        self.info = stack.enter_context(patch.object(gui.messagebox, 'showinfo'))
        self.save = stack.enter_context(patch.object(gui, 'save_config'))
        self.extract = stack.enter_context(patch.object(gui, 'extract', return_value=True))
        self.launch = stack.enter_context(patch.object(gui.App, 'launch', side_effect=lambda task,kind:task()))
        root = self.root = ctk.CTk()
        def cleanup():
            for timer in root.tk.splitlist(root.tk.call('after','info')):
                root.tk.call('after','cancel',timer)
            root.destroy()
        stack.callback(cleanup)
        app = self.app = gui.App(root)
        app.tabs.select('群聊汇总与查询')
        app.set_groups(({'one@chatroom':'测试甲','two@chatroom':'测试乙','three@chatroom':'设计群',
                         'other@chatroom':'日常群','wxid_person':'私聊客户'},{}))
        root.update()

    def toggle(self,rid):
        tree = self.app.group_canvas
        tree.focus(rid)
        tree.focus_force()
        self.root.update()
        tree.event_generate('<space>')
        self.root.update()

    def test_live_selection_and_query_scope(self):
        app = self.app
        self.assertEqual(len(app.tabs.pages),2)
        self.toggle('other@chatroom')
        self.toggle('one@chatroom')
        app.ui_controls['export_summary'].invoke()
        args = self.extract.call_args.args
        self.assertEqual(args[2],['one@chatroom'])
        self.assertEqual(args[4]-args[3],timedelta(hours=24))
        self.assertLess(datetime.now()-args[4],timedelta(seconds=5))
        self.assertEqual(args[5:7],('',True))
        self.assertTrue(self.extract.call_args.kwargs['send_reports'])
        app.search.set('测试')
        app.draw_groups()
        self.toggle('two@chatroom')
        app.search.set('设计')
        app.draw_groups()
        self.toggle('three@chatroom')
        self.assertEqual(app.checked_rooms(),
                         ('one@chatroom','two@chatroom','three@chatroom'))
        app.start.set('2026-11-01 10:01')
        app.end.set('2026-11-02 22:30')
        self.assertEqual(app.range_mode,'自定义')
        app.person.set('张三 | user1')
        app.selected_participant=(app.person.get(),'user1')
        self.assertFalse(hasattr(app,'history_push_box'))
        app.ocr.set(False)
        app.asr.set(False)
        for name,summary in [('export_only',False),('export_summary',True)]:
            app.ui_controls[name].invoke()
            args = self.extract.call_args
            self.assertEqual(args.args[2:7],(['one@chatroom','two@chatroom','three@chatroom'],datetime(2026,11,1,10,1),
                                             datetime(2026,11,2,22,30,59),'id=user1',summary))
            self.assertEqual(args.kwargs,dict(history_batch=True,send_reports=summary))
            self.assertFalse(args.args[0]['enable_voice_asr'])
            self.assertFalse(args.args[0]['enable_image_ocr'])
        self.assertEqual(app.cfg['selected_groups'],{'other@chatroom':'日常群'})
        self.save.assert_not_called()
        app.ui_controls['restore_daily'].invoke()
        self.assertEqual(app.checked_rooms(),('other@chatroom',))
        self.assertEqual(app.person.get(),'张三 | user1')
        self.assertEqual(app.start.get(),'2026-11-01 10:01')
        app.ui_controls['clear_person'].invoke()
        self.assertEqual(selectors.participant_filter(app),'')
        self.error.assert_not_called()

    def test_presets_validation_and_schedule(self):
        app = self.app
        for preset in app.range_buttons:
            app.range_buttons[preset].invoke()
            self.assertEqual(app.range_mode,preset)
            self.assertLess(*app.query_range())
        app.start.set('2026-12-01 00:00')
        app.end.set('2026-11-01 00:00')
        app.custom(False)
        self.error.assert_called_once()
        self.extract.assert_not_called()
        self.toggle('other@chatroom')
        app.quick('过去24小时')
        for key in ('export_only','export_summary'):
            self.assertEqual(app.ui_controls[key].cget('state'),'disabled')
        app.custom(True)
        self.extract.assert_not_called()
        # Checking only a personal contact must NOT open daily schedule settings.
        self.toggle('wxid_person')
        app.ui_controls['schedule_times'].invoke()
        self.info.assert_called_once()
        self.assertIn('仅支持群聊', self.info.call_args.args[1])
        self.toggle('two@chatroom')
        app.person.set('李四')
        app.ui_controls['schedule_times'].invoke()
        self.root.update()
        dialog = self.root.grab_current()
        next(b for b in descendants(dialog,ctk.CTkButton) if b.cget('text')=='取消').invoke()
        self.save.assert_not_called()
        self.assertEqual(app.cfg['selected_groups'],{'other@chatroom':'日常群'})
        app.ui_controls['schedule_times'].invoke()
        self.root.update()
        dialog = self.root.grab_current()
        next(b for b in descendants(dialog,ctk.CTkButton) if b.cget('text')=='保存定时日报').invoke()
        # Daily schedule must save ONLY the group chat and ignore wxid_person!
        self.assertEqual(self.save.call_args.args[0]['selected_groups'],{'two@chatroom':'测试乙'})
        self.assertEqual(app.person.get(),'李四')
        self.assertNotIn('person',app.cfg)

    def test_custom_range_cancel_or_confirm(self):
        app = self.app
        def confirm_date():
            dialog = self.root.grab_current()
            next(b for b in descendants(dialog, ctk.CTkButton) if b.cget('text')=='确定').invoke()
            self.root.update()
        app.ui_controls['custom_range'].invoke()
        self.root.update()
        confirm_date()
        self.root.grab_current().destroy()
        self.assertEqual(app.range_mode, '过去24小时')
        app.ui_controls['custom_range'].invoke()
        self.root.update()
        confirm_date()
        confirm_date()
        self.assertEqual(app.range_mode, '自定义')
        self.assertEqual(app.query_range()[1].second,59)

    def test_auto_log_progress_close_and_cancel(self):
        app=self.app
        with patch.object(gui.threading,'Thread'):
            self.assertTrue(launch_report(app,lambda:None,'export'))
        self.root.update()
        self.assertTrue(app.log.winfo_viewable())
        self.assertIn('仅导出记录',app.log_stage.cget('text'))
        self.assertIn('估算中',app.log_clock.cget('text'))
        app.report_progress.started-=10
        app.progress(dict(percent=25,stage='本地预检',groups=3,text='正在检查'))
        app.progress(dict(scanned=2300,matched=1234))
        poll_events(app)
        self.assertIn('2,300',app.log_records.cget('text'))
        self.assertIn('1,234',app.log_records.cget('text'))
        self.assertIn('预计剩余',app.log_clock.cget('text'))
        self.assertAlmostEqual(app.log_bar.get(),.25)
        ready=threading.Event()
        decision={}
        app.progress(dict(percent=55,records=1250,stage='确认导出范围',text='已统计'))
        app.events.put(('plan',({'records':1250,'groups':3,'local_only':True},ready,decision)))
        def confirm(title,text,parent):
            self.assertIs(parent,app.log.winfo_toplevel())
            self.assertIn('等待确认',app.log_stage.cget('text'))
            self.assertNotIn('预计剩余',app.log_clock.cget('text'))
            self.assertNotIn('Gemini:',text)
            return True
        with patch.object(gui.messagebox,'askyesno',side_effect=confirm):
            poll_events(app)
        self.assertTrue(ready.is_set() and decision['approved'])
        app.log.winfo_toplevel().destroy()
        app.progress(dict(percent=85,stage='导出记录',group_index=3,text='已导出 3 个群'))
        poll_events(app)
        self.assertFalse(app.log.winfo_exists())
        app.ui_controls['show_log'].invoke()
        self.assertIn('3/3',app.log_stage.cget('text'))
        self.assertIn('1,250',app.log_records.cget('text'))
        self.assertIn('已导出 3 个群',app.log.get('1.0','end'))
        app.events.put(('done',('export',['甲.md','乙.md','丙.md'])))
        poll_events(app)
        self.assertEqual(app.log_bar.get(),1)
        self.assertIn('已完成',app.log_stage.cget('text'))
        self.assertNotIn('预计剩余',app.log_clock.cget('text'))
        app.log.winfo_toplevel().destroy()
        with patch.object(gui.threading,'Thread'):
            self.assertTrue(launch_report(app,lambda:None,'groups'))
            self.assertFalse(app.log.winfo_exists())
            app.events.put(('done',('groups',({},{}))))
            poll_events(app)
            self.assertTrue(launch_report(app,lambda:None,'job'))
        self.assertNotIn('1,250',app.log_records.cget('text'))
        app.log_cancel.invoke()
        self.assertTrue(app.cancel.is_set())
        app.events.put(('cancel','已取消操作'))
        poll_events(app)
        self.assertIn('已取消',app.log_stage.cget('text'))

    def test_adjustable_divider(self):
        app=self.app
        grip=app.group_divider
        panel=app.selected_groups_panel
        scale=app.workspace._get_widget_scaling()
        self.root.geometry('1100x740+0+0')
        self.root.update()
        initial=panel.winfo_width()
        left=app.group_canvas.winfo_width()
        grip.event_generate('<ButtonPress-1>',x=4,y=10)
        grip.event_generate('<B1-Motion>',x=-96,y=10)
        self.root.update()
        self.assertAlmostEqual(panel.winfo_width(),initial+100,delta=3)
        self.assertAlmostEqual(app.group_canvas.winfo_width(),left-100,delta=3)
        grip.event_generate('<B1-Motion>',x=-5000,y=10)
        self.root.update()
        self.root.geometry('840x540+0+0')
        self.root.update()
        self.assertGreaterEqual(app.group_canvas.winfo_width(),250*scale)
        grip.event_generate('<B1-Motion>',x=5000,y=10)
        grip.event_generate('<ButtonRelease-1>',x=4,y=10)
        self.root.update()
        self.assertAlmostEqual(panel.winfo_width(),220*scale,delta=2)
        self.assertEqual(app.checked_rooms(),('other@chatroom',))
        self.assertLess(app.selected_groups_all_box.winfo_rootx()+app.selected_groups_all_box.winfo_width(),
                        app.selected_groups_delete.winfo_rootx())
        for timestamp in [3000,3070]:
            grip.event_generate('<ButtonPress-1>',x=5,y=10,time=timestamp)
            grip.event_generate('<ButtonRelease-1>',x=5,y=10,time=timestamp+20)
        self.root.update()
        self.assertAlmostEqual(panel.winfo_width(),initial,delta=3)

    def test_layout_and_log(self):
        app = self.app
        for size in ('840x540','980x660','1100x740'):
            self.root.geometry(size+'+0+0')
            self.root.update()
            for key in ('start','end','choose_person','clear_person','quick_近10年','restore_daily',
                        'schedule_times','export_only','export_summary','show_log','open_exports'):
                widget=app.ui_controls[key]
                self.assertTrue(widget.winfo_ismapped(),key)
                self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),
                                     self.root.winfo_rootx()+self.root.winfo_width(),key)
            for key in ('start','end'):
                date_label = app.ui_controls[key]._text_label
                self.assertTrue(date_label and date_label.winfo_ismapped(),key)
                self.assertEqual(date_label.cget('text'),getattr(app,key).get())
                self.assertGreaterEqual(date_label.winfo_width(), date_label.winfo_reqwidth()-1)
            self.assertGreater(app.selected_groups_view.winfo_height(),40*app.workspace._get_widget_scaling())
            self.assertLess(app.ui_controls['open_exports'].winfo_rootx()+app.ui_controls['open_exports'].winfo_width(),
                            app.ui_controls['export_only'].winfo_rootx())
        app.write_log('初始记录')
        app.ui_controls['show_log'].invoke()
        self.root.update()
        app.write_log('运行中')
        self.assertIn('初始记录\n运行中',app.log.get('1.0','end'))
        app.log.winfo_toplevel().destroy()
        app.write_log('已结束')
        app.ui_controls['show_log'].invoke()
        self.assertIn('已结束',app.log.get('1.0','end'))


class BatchFiles(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.cfg = dict(DEFAULT, export_dir=str(self.folder), wechat_dir='mock')
        people = {'one@chatroom':dict(nick_name='上海群',remark='本地备注'), 'two@chatroom':dict(nick_name='上海群'),
                  'three@chatroom':dict(nick_name='设计/交流')}
        self.rooms = list(people)
        self.rows = [dict(room=rid,server_id=1,create_time=100,body='only-'+rid) for rid in self.rooms]
        for name in ('verify_database_keys','ImageReader','VoiceReader','UsageTracker'):
            stack.enter_context(patch.object(jobs,name))
        self.accounts=stack.enter_context(patch.object(jobs,'accounts',return_value=[{'enabled':True}]))
        stack.enter_context(patch.object(jobs,'contacts',return_value=people))
        stack.enter_context(patch.object(jobs,'messages',return_value=self.rows))
        stack.enter_context(patch.object(jobs,'render',side_effect=lambda row,*args: row['body']))
        pool = stack.enter_context(patch.object(jobs,'CredentialPool'))
        pool.return_value.capacity.return_value = None
        self.push = stack.enter_context(patch.object(jobs,'push'))
        self.engine = stack.enter_context(patch.object(jobs,'Summarizer'))
        self.calls = []
        def analyze(values,focus,saved):
            chunk = list(values)
            self.calls.append(chunk)
            return '分析 ' + ' '.join(chunk)
        self.engine.return_value.summarize.side_effect = analyze

    def run_batch(self, summarize, phone=False, approve=True):
        def confirm(plan):
            self.plan = plan
            return approve
        self.progress=[]
        return jobs.extract(self.cfg,{},self.rooms,datetime(2026,1,1),datetime(2026,2,1),'',
                            summarize,threading.Event(),self.progress.append,confirm,
                            history_batch=True,send_reports=phone)

    def test_local_files_and_duplicate_names(self):
        paths = [Path(p) for p in self.run_batch(False)]
        self.assertEqual([p.name for p in paths], ['上海群.md','上海群（2）.md','设计_交流.md'])
        self.assertEqual(len(list(paths[0].parent.iterdir())),3)
        for path, room in zip(paths,self.rooms):
            body = path.read_text(encoding='utf-8')
            self.assertIn('only-'+room,body)
            self.assertEqual(body.count('only-'),1)
        self.assertNotEqual(self.run_batch(False)[0],str(paths[0]))
        self.engine.assert_not_called()
        self.push.assert_not_called()

    def test_progress_counts_unique_effective_records(self):
        self.rows.extend([self.rows[0]]*201)
        self.rows.append(dict(room='one@chatroom',server_id=3,create_time=110,body=''))
        self.run_batch(False)
        updates=[item for item in self.progress if isinstance(item,dict)]
        self.assertEqual(self.plan['records'],3)
        self.assertIn({'scanned':200,'matched':3},updates)
        self.assertEqual([(v['scanned'],v['records']) for v in updates if 'records' in v],[(205,3)])
        self.assertEqual([v['group_index'] for v in updates if 'group_index' in v],[1,2,3])
        self.assertEqual(updates[-1]['percent'],99)
        self.assertNotIn('未配置可用',jobs.plan_text(self.plan))

    def test_independent_analysis_and_no_push(self):
        files = self.run_batch(True)
        self.assertEqual(self.calls,[['only-one@chatroom'],['only-two@chatroom'],['only-three@chatroom']])
        self.assertEqual(self.plan['pushplus_estimate'],0)
        self.assertEqual(len([p for p in files if p.endswith('_复盘.md')]),3)
        self.push.assert_not_called()

    def test_personal_and_mixed_chat_export_analysis_and_push(self):
        import message_parser
        people = {
            'team@chatroom': {'nick_name': '项目协作群', 'remark': '置顶群'},
            'wxid_zhang': {'nick_name': '🍀老张', 'remark': '客户张总'},
            'wxid_me': {'nick_name': 'Boyce'},
        }
        raw_rows = [
            dict(room='team@chatroom', server_id=10, create_time=1700000000, local_type=1,
                 sender='wxid_zhang', message_content='好的'),
            dict(room='team@chatroom', server_id=11, create_time=1700000005, local_type=1,
                 sender='wxid_zhang', message_content='[强]'),
            dict(room='team@chatroom', server_id=12, create_time=1700000010, local_type=1,
                 sender='wxid_zhang', message_content='周五上午评审新方案'),
            dict(room='team@chatroom', server_id=13, create_time=1700000020, local_type=42,
                 sender='wxid_zhang', message_content='<msg nickname="法务李律师" username="wxid_lawyer"/>'),
            dict(room='team@chatroom', server_id=14, create_time=1700000030, local_type=48,
                 sender='wxid_zhang', message_content='<msg><location poiname="陆家嘴中心" label="浦东南路899号"/></msg>'),
            dict(room='team@chatroom', server_id=15, create_time=1700000040, local_type=49,
                 sender='wxid_zhang', message_content='<msg><appmsg><type>2003</type><title>微信红包</title>'
                 '<wcpayinfo><sendertitle>开工大吉</sendertitle></wcpayinfo></appmsg></msg>'),
            dict(room='team@chatroom', server_id=16, create_time=1700000050, local_type=10002,
                 sender='', message_content='<sysmsg type="revokemsg"><revokemsg><replacemsg>"老张" 撤回了一条消息</replacemsg></revokemsg></sysmsg>'),
            dict(room='wxid_zhang', server_id=20, create_time=1700000100, local_type=1,
                 sender='wxid_me', message_content='明天下午三点签约可以吗？'),
            dict(room='wxid_zhang', server_id=21, create_time=1700000120, local_type=1,
                 sender='wxid_zhang', message_content='好的'),
            dict(room='wxid_zhang', server_id=22, create_time=1700000140, local_type=49,
                 sender='wxid_zhang', message_content='<msg><appmsg><type>2000</type><title>微信转账</title>'
                 '<wcpayinfo><feedesc>￥5,000.00</feedesc><pay_memo>合同定金</pay_memo></wcpayinfo></appmsg></msg>'),
            dict(room='wxid_zhang', server_id=23, create_time=1700000160, local_type=48,
                 sender='wxid_zhang', message_content='<msg><location poiname="虹桥会议中心" label="申虹路666号"/></msg>'),
            dict(room='wxid_zhang', server_id=24, create_time=1700000180, local_type=50,
                 sender='wxid_me', message_content='<msg><voipbubbledata><msg>通话时长 12:35</msg></voipbubbledata></msg>'),
        ]
        focuses = []
        def capture_summarize(values, focus, saved):
            chunk = list(values)
            self.calls.append(chunk)
            focuses.append(focus)
            return '复盘结果'
        self.engine.return_value.summarize.side_effect = capture_summarize
        with patch.object(jobs, 'contacts', return_value=people), \
             patch.object(jobs, 'messages', return_value=raw_rows), \
             patch.object(jobs, 'render', side_effect=message_parser.render):
            self.rooms = ['team@chatroom', 'wxid_zhang']
            files = [Path(p) for p in self.run_batch(True, phone=True)]
        raw_files = [p for p in files if not p.name.endswith(('_复盘.md', '_阅读版.html'))]
        self.assertEqual([p.name for p in raw_files], ['项目协作群.md', '客户张总.md'])
        group_md = raw_files[0].read_text(encoding='utf-8')
        direct_md = raw_files[1].read_text(encoding='utf-8')
        self.assertIn('群标识：team@chatroom', group_md)
        self.assertIn('客户张总 (wxid_zhang): 好的', group_md)
        self.assertIn('客户张总 (wxid_zhang): [强]', group_md)
        self.assertIn('周五上午评审新方案', group_md)
        self.assertIn('[名片] 法务李律师', group_md)
        self.assertIn('[位置] 陆家嘴中心 浦东南路899号', group_md)
        self.assertIn('[红包] 微信红包 · 开工大吉', group_md)
        self.assertIn('[系统提示] "老张" 撤回了一条消息', group_md)
        self.assertIn('会话标识：wxid_zhang（个人对话）', direct_md)
        self.assertIn('我（Boyce） (wxid_me): 明天下午三点签约可以吗？', direct_md)
        self.assertIn('客户张总 (wxid_zhang): 好的', direct_md)
        self.assertIn('[转账] 微信转账 · ￥5,000.00 · 合同定金', direct_md)
        self.assertIn('[位置] 虹桥会议中心 申虹路666号', direct_md)
        self.assertIn('[音视频通话] 通话时长 12:35', direct_md)
        self.assertTrue(any('个人点对点对话（与 客户张总）' in f for f in focuses))
        direct_report = next(p for p in files if p.name == '客户张总_复盘.md').read_text(encoding='utf-8')
        self.assertIn('对话双方的陈述和数字未作外部核实', direct_report)
        push_titles = [call.args[1] for call in self.push.call_args_list]
        self.assertEqual(push_titles, ['群聊总结：项目协作群', '私聊总结：客户张总'])

    def test_empty_room_and_optional_phone(self):
        self.rows.pop()
        files = self.run_batch(True,phone=True)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.push.call_count,2)
        self.assertIn('有效记录：0',Path(files[2]).read_text(encoding='utf-8'))

    def test_no_push_account_is_disclosed_before_approval(self):
        self.accounts.return_value=[]
        self.run_batch(True,phone=True)
        self.assertIn('无法推送手机',jobs.plan_text(self.plan))
        self.assertTrue(any('未推送手机' in str(step) for step in self.progress))
        self.push.assert_not_called()

    def test_partial_failure_preserves_all_raw_files(self):
        self.engine.return_value.summarize.side_effect = RuntimeError('offline')
        with self.assertRaisesRegex(RuntimeError,'offline'):
            self.run_batch(True)
        self.assertEqual(len(list(self.folder.glob('*/*.md'))),3)
        self.push.assert_not_called()

    def test_phone_failure_does_not_interrupt_analysis(self):
        self.push.side_effect = RuntimeError('403')
        with self.assertRaisesRegex(RuntimeError,'403'):
            self.run_batch(True,phone=True)
        self.assertEqual(len(self.calls),3)
        self.assertEqual(len(list(self.folder.rglob('*_复盘.md'))),3)

    def test_cancel_before_export(self):
        with self.assertRaises(jobs.Cancelled):
            self.run_batch(True,approve=False)
        self.assertEqual(list(self.folder.iterdir()),[])
        self.engine.assert_not_called()
        self.push.assert_not_called()
