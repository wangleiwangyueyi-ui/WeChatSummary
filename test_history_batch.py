"""Offline end-to-end checks for history group selection and per-room files."""
from contextlib import ExitStack
import copy
from datetime import datetime, timedelta
import importlib.machinery
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import customtkinter as ctk
import jobs
import message_parser
import voice_reader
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
        cfg['selected_groups'] = {'other': '日常群'}
        stack.enter_context(patch.object(gui, 'load_config', return_value=cfg))
        stack.enter_context(patch.object(gui, 'load_secrets', return_value={}))
        stack.enter_context(patch.object(gui.App, 'poll'))
        stack.enter_context(patch.object(gui.App, 'tick'))
        stack.enter_context(patch('auto_update.start_auto_updates'))
        self.error = stack.enter_context(patch.object(gui.messagebox, 'showerror'))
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
        app.set_groups(({'one':'测试甲','two':'测试乙','three':'设计群','other':'日常群'},{}))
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
        self.toggle('other')
        self.toggle('one')
        app.ui_controls['export_summary'].invoke()
        args = self.extract.call_args.args
        self.assertEqual(args[2],['one'])
        self.assertEqual(args[4]-args[3],timedelta(hours=24))
        self.assertLess(datetime.now()-args[4],timedelta(seconds=5))
        self.assertEqual(args[5:7],('',True))
        self.assertTrue(self.extract.call_args.kwargs['send_reports'])
        app.search.set('测试')
        app.draw_groups()
        self.toggle('two')
        app.search.set('设计')
        app.draw_groups()
        self.toggle('three')
        self.assertEqual(app.checked_rooms(),
                         ('one','two','three'))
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
            self.assertEqual(args.args[2:7],(['one','two','three'],datetime(2026,11,1,10,1),
                                             datetime(2026,11,2,22,30,59),'id=user1',summary))
            self.assertEqual(args.kwargs,dict(history_batch=True,send_reports=summary))
            self.assertFalse(args.args[0]['enable_voice_asr'])
            self.assertFalse(args.args[0]['enable_image_ocr'])
        self.assertEqual(app.cfg['selected_groups'],{'other':'日常群'})
        self.save.assert_not_called()
        app.ui_controls['restore_daily'].invoke()
        self.assertEqual(app.checked_rooms(),('other',))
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
        self.toggle('other')
        app.quick('过去24小时')
        for key in ('export_only','export_summary'):
            self.assertEqual(app.ui_controls[key].cget('state'),'disabled')
        app.custom(True)
        self.extract.assert_not_called()
        self.toggle('two')
        app.person.set('李四')
        app.ui_controls['schedule_times'].invoke()
        self.root.update()
        dialog = self.root.grab_current()
        next(b for b in descendants(dialog,ctk.CTkButton) if b.cget('text')=='取消').invoke()
        self.save.assert_not_called()
        self.assertEqual(app.cfg['selected_groups'],{'other':'日常群'})
        app.ui_controls['schedule_times'].invoke()
        self.root.update()
        dialog = self.root.grab_current()
        next(b for b in descendants(dialog,ctk.CTkButton) if b.cget('text')=='保存定时日报').invoke()
        self.assertEqual(self.save.call_args.args[0]['selected_groups'],{'two':'测试乙'})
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
        baseline=set(grip.master.place_slaves())
        grip.event_generate('<ButtonPress-1>',x=4,y=10,time=1000)
        for x in range(-6,-97,-10):
            grip.event_generate('<B1-Motion>',x=x,y=10)
            self.root.update()
            self.assertEqual(panel.winfo_width(),initial)
            self.assertEqual(app.group_canvas.winfo_width(),left)
        guides=list(set(grip.master.place_slaves())-baseline)
        self.assertEqual(len(guides),1)
        self.assertAlmostEqual(guides[0].winfo_rootx()+guides[0].winfo_width()/2,
                               grip.winfo_rootx()+grip.winfo_width()/2-100,delta=2)
        grip.event_generate('<ButtonRelease-1>',x=-96,y=10)
        self.root.update()
        self.assertEqual(set(grip.master.place_slaves()),baseline)
        self.assertAlmostEqual(panel.winfo_width(),initial+100,delta=3)
        self.assertAlmostEqual(app.group_canvas.winfo_width(),left-100,delta=3)
        grip.focus_force()
        self.root.update()
        grip.event_generate('<ButtonPress-1>',x=4,y=10,time=1600)
        grip.event_generate('<B1-Motion>',x=110,y=10)
        grip.event_generate('<Escape>')
        grip.event_generate('<ButtonRelease-1>',x=110,y=10)
        self.root.update()
        self.assertEqual(set(grip.master.place_slaves()),baseline)
        self.assertAlmostEqual(panel.winfo_width(),initial+100,delta=3)
        grip.event_generate('<ButtonPress-1>',x=4,y=10,time=2200)
        grip.event_generate('<B1-Motion>',x=-5000,y=10)
        grip.event_generate('<ButtonRelease-1>',x=-5000,y=10)
        self.root.update()
        self.root.geometry('840x540+0+0')
        self.root.update()
        self.assertGreaterEqual(app.group_canvas.winfo_width(),250*scale)
        grip.event_generate('<ButtonPress-1>',x=4,y=10,time=2800)
        grip.event_generate('<B1-Motion>',x=5000,y=10)
        grip.event_generate('<ButtonRelease-1>',x=5000,y=10)
        self.root.update()
        self.assertAlmostEqual(panel.winfo_width(),220*scale,delta=2)
        self.assertEqual(app.checked_rooms(),('other',))
        self.assertLess(app.selected_groups_all_box.winfo_rootx()+app.selected_groups_all_box.winfo_width(),
                        app.selected_groups_delete.winfo_rootx())
        for timestamp in [3500,3570]:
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
        people = {'one':dict(nick_name='上海群',remark='本地备注'), 'two':dict(nick_name='上海群'),
                  'three':dict(nick_name='设计/交流')}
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
        self.rows.append(dict(room='one',server_id=3,create_time=110,body=''))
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
        self.assertEqual(self.calls,[['only-one'],['only-two'],['only-three']])
        self.assertTrue(any('Gemini 分析耗时' in str(v) for v in self.progress))
        self.assertEqual(self.plan['pushplus_estimate'],0)
        self.assertEqual(len([p for p in files if p.endswith('_复盘.md')]),3)
        self.push.assert_not_called()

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

    def test_media_dedup_after_filter_and_order_per_group(self):
        image = dict(room='one',server_id=9,local_type=3,create_time=501,body='image')
        voice = dict(room='one',server_id=8,local_type=34,create_time=500,body='voice')
        self.rows[:] = [dict(image,body=''),image,image,voice,voice,dict(voice,room='two')]
        jobs.ImageReader.return_value.ocr_reused = 0
        paths = self.run_batch(False)
        self.assertEqual(jobs.render.call_count,4)
        self.assertEqual(self.plan['records'],3)
        text = Path(paths[0]).read_text(encoding='utf-8')
        self.assertIn('有效记录：2',text)
        self.assertLess(text.index('voice'),text.index('image'))
        self.assertIn('voice',Path(paths[1]).read_text(encoding='utf-8'))
        scan = next(v for v in self.progress if isinstance(v,str) and '扫描耗时' in v)
        for expected in ('读取与整理','图片消息','语音消息','跳过重复媒体消息 2 条'):
            self.assertIn(expected,scan)
        self.assertFalse(any('Gemini 分析耗时' in str(v) for v in self.progress))

    def test_plain_text_and_disabled_media(self):
        row = dict(room='one',server_id=1,local_type=1,create_time=1767225600,
                   sender='abc',message_content='abc:\n会议记录与安排')
        render = message_parser.render
        self.assertIsNone(render(row,{},None,'id=other'))
        self.assertIn('会议记录与安排',render(row,{},None,'id=abc'))
        self.assertIsNone(render(dict(row,message_content='[动画表情]'),{},None))
        self.assertIsNone(render(dict(row,local_type=99),{},None))
        self.rows[:] = [row,dict(row,server_id=2,local_type=3),dict(row,server_id=3,local_type=34)]
        self.cfg.update(enable_image_ocr=False,enable_voice_asr=False)
        with patch.object(jobs,'render',render), patch.object(jobs,'VoiceReader',voice_reader.VoiceReader):
            text = Path(self.run_batch(False)[0]).read_text(encoding='utf-8')
        self.assertIn('会议记录与安排',text)
        self.assertIn('OCR 已关闭',text)
        self.assertIn('本地转写已关闭',text)
        jobs.ImageReader.return_value.read.assert_not_called()


class MediaReuse(unittest.TestCase):
    def test_ocr_identical_input_only_and_retry_errors(self):
        reader = message_parser.ImageReader('mock',{})
        result = ([[None,'测试文档中的文字内容']],None)
        reader.engine = Mock(side_effect=[ValueError('retry'),result,([],None)])
        with self.assertRaises(ValueError):
            reader.recognize(b'png1')
        first = reader.recognize(b'png1')
        self.assertEqual(first,reader.recognize(b'png1'))
        self.assertNotEqual(first,reader.recognize(b'png2'))
        self.assertEqual(reader.engine.call_count,3)
        self.assertEqual(reader.ocr_reused,1)
        self.assertEqual(message_parser.ImageReader('mock',{}).ocr_by_content,{})

    def test_voice_batches_and_no_persistence_for_local_only(self):
        for persist in (True,False):
            with tempfile.TemporaryDirectory() as tmp, patch.object(voice_reader,'BASE',Path(tmp)), \
                    patch.object(voice_reader,'protect',return_value=b'protected') as protect, \
                    patch.object(voice_reader,'atomic_bytes') as write:
                reader = voice_reader.VoiceReader({}, {}, threading.Event(), Mock(), persist_cache=persist)
                for i in range(65):
                    reader.remember(str(i),'sample')
                self.assertEqual(write.call_count,2 if persist else 0)
                reader.close()
                self.assertEqual(write.call_count,3 if persist else 0)
                self.assertEqual(protect.call_count,write.call_count)
                self.assertEqual(len(reader.cache),65)

    def test_voice_notices_throttled_without_dropping_transcripts(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(voice_reader,'BASE',Path(tmp)):
            progress = Mock()
            reader = voice_reader.VoiceReader({}, {}, threading.Event(), progress, persist_cache=False)
            reader.audio = Mock(return_value=b'test')
            reader.recognize = Mock(return_value='test')
            with patch.object(voice_reader.time,'monotonic',side_effect=[1,2,3,8]):
                for _ in range(4):
                    self.assertIn('test',reader.read({}))
            reader.close()
            self.assertEqual(reader.recognize.call_count,4)
            self.assertEqual(progress.call_count,2)
