"""Selected names remain readable and editable independently of search."""
import copy
import importlib.machinery
from pathlib import Path
import unittest
from unittest.mock import patch
import customtkinter as ctk
from secure_store import DEFAULT

gui=importlib.machinery.SourceFileLoader('selected_groups_gui',str(Path(__file__).with_name('wechat_gui.pyw'))).load_module()


class SelectedGroupsTests(unittest.TestCase):
    def test_keycap_digits_display_without_altering_other_symbols(self):
        self.assertEqual(gui.macos_ui.display_group_name('上海单身活动分享3\ufe0f\u20e3'), '上海单身活动分享3')
        self.assertEqual(gui.macos_ui.display_group_name('分享7\u20e3 🔟'), '分享7 10')
        self.assertEqual(gui.macos_ui.display_group_name('⑥交流😊群 2026'), '⑥交流😊群 2026')

    def assert_headers_aligned(self,app):
        for tree,box in [(app.group_canvas,app.groups_all_box),
                         (app.selected_groups_view,app.selected_groups_all_box)]:
            first=tree.get_children()[0]
            x,y,w,h=tree.bbox(first,'#0')
            image=[i for i in range(min(w,110)) if 'image' in tree.identify_element(i,y+h//2)]
            self.assertTrue(image)
            center=tree.winfo_rootx()+(image[0]+image[-1]+1)/2
            self.assertAlmostEqual(box._canvas.winfo_rootx()+box._canvas.winfo_width()/2,center,delta=1)
        view=app.selected_groups_view
        x,y,w,h=view.bbox(view.get_children()[0],'remove')
        button=app.selected_groups_delete
        self.assertAlmostEqual(button.winfo_rootx()+button.winfo_width()/2,view.winfo_rootx()+x+w/2,delta=1)

    def test_select_all_applies_to_filtered_rows_including_rows_off_screen(self):
        cfg=copy.deepcopy(DEFAULT)
        cfg['selected_groups']={}
        groups={f'{i}@chatroom':f'测试群{i:03d}' for i in range(981)}
        with patch.object(gui,'load_config',return_value=cfg),patch.object(gui,'load_secrets',return_value={}), \
             patch.object(gui.App,'poll'),patch.object(gui.App,'tick'),patch.object(gui,'save_config') as save, \
             patch('auto_update.start_auto_updates'):
            root=ctk.CTk()
            try:
                app=gui.App(root)
                app.tabs.select('群聊汇总与查询')
                self.assertEqual(app.groups_all_box.cget('state'),'disabled')
                app.set_groups((groups,{}))
                root.update()
                app.groups_all_box.toggle()
                self.assertEqual(set(app.checked_rooms()),set(groups))
                self.assertTrue(app.groups_all.get())
                self.assertFalse(app.selected_groups_all.get())
                self.assertEqual(len(app.selected_groups_view.get_children()),981)
                app.search.set('测试群00')
                app.draw_groups()
                self.assertEqual(app.groups_all_box.cget('text'),'全选搜索结果')
                app.groups_all_box.toggle()
                matches={f'{i}@chatroom' for i in range(10)}
                self.assertEqual(set(app.checked_rooms()),set(groups)-matches)
                self.assertFalse(app.groups_all.get())
                app.search.set('没有此群')
                app.draw_groups()
                self.assertEqual(app.groups_all_box.cget('state'),'disabled')
                self.assertFalse(app.groups_all.get())
                app.search.set('')
                app.draw_groups()
                app.search.set('测试群000')
                app.groups_all_box.toggle()  # Before the delayed search has run.
                self.assertEqual(set(app.checked_rooms()),(set(groups)-matches)|{'0@chatroom'})
                self.assertTrue(app.groups_all.get())
                gui.macos_ui.remove_selected_group(app,'0@chatroom')
                self.assertFalse(app.groups_all.get())
                app.search.set('')
                app.draw_groups()
                app.groups_all_box.toggle()
                app.groups_all_box.toggle()
                self.assertFalse(app.checked_rooms())
                self.assertFalse(app.selected_groups_snapshot)
                save.assert_not_called()
            finally:
                for timer in root.tk.splitlist(root.tk.call('after','info')):root.tk.call('after','cancel',timer)
                root.destroy()

    def test_six_names_search_remove_save_and_scaled_layout(self):
        groups={f'room-{n}@chatroom':name for n,name in enumerate([
            '上海单身活动分享3\ufe0f\u20e3','客户沟通群','设计交流与案例分享群（完整长群名应该可以悬停查看）',
            '行业资讯群','分享群','分享群','未勾选的群'])}
        for factor in (1,1.5,2.5):
            with self.subTest(scale=factor):
                ctk.deactivate_automatic_dpi_awareness()
                ctk.set_widget_scaling(factor)
                ctk.set_window_scaling(factor)
                cfg=copy.deepcopy(DEFAULT)
                cfg['selected_groups']=dict(list(groups.items())[:6])
                with patch.object(gui,'load_config',return_value=cfg),patch.object(gui,'load_secrets',return_value={}), \
                     patch.object(gui.App,'poll'),patch.object(gui.App,'tick'),patch.object(gui,'save_config') as save:
                    root=ctk.CTk()
                    try:
                        app=gui.App(root)
                        root.geometry('1100x740+0+0')
                        app.tabs.select('群聊汇总与查询')
                        app.set_groups((groups,{}))
                        root.update()
                        self.assert_headers_aligned(app)
                        panel=app.selected_groups_panel
                        view=app.selected_groups_view
                        def captions():
                            return '\n'.join(view.item(r,'text') for r in view.get_children())
                        content=captions()
                        for rid,name in list(groups.items())[:6]:self.assertIn(gui.macos_ui.display_group_name(name),content)
                        self.assertNotIn('\u20e3',content)
                        self.assertNotIn('\u20e3',app.group_canvas.item('room-0@chatroom','text'))
                        self.assertEqual(app.groups['room-0@chatroom'],groups['room-0@chatroom'])
                        self.assertEqual(int(gui.ttk.Style(root).lookup('Groups.Treeview','rowheight')),round(21*factor))
                        self.assertNotIn('\n\n',content.rstrip('\n'))
                        # Adjacent short rows remain distinct but no longer have a blank line.
                        first,second=[view.bbox(r) for r in view.get_children()[:2]]
                        self.assertEqual(second[1]-first[1],round(21*factor))
                        self.assertEqual(second[1]-first[1],first[3])
                        self.assertEqual(view.bbox(view.get_children()[0],'remove')[0],
                                         view.bbox(view.get_children()[1],'remove')[0])
                        self.assertNotIn('未勾选的群',content)
                        self.assertIn('room-4@chatroom',content)
                        self.assertIn('room-5@chatroom',content)
                        self.assertGreaterEqual(panel.winfo_width(),280*factor)
                        self.assertGreater(app.group_canvas.winfo_width(),350*factor)
                        self.assertLessEqual(panel.winfo_rootx()+panel.winfo_width(),root.winfo_rootx()+root.winfo_width())
                        app.search.set('未勾选')
                        app.draw_groups()
                        root.update()
                        self.assertEqual(captions(),content)
                        rid=app.selected_groups_snapshot[0][0]
                        self.assertEqual(view.set(rid,'remove'),'删除')
                        view.see(rid)
                        root.update()
                        x,y,w,h=view.bbox(rid,'remove')
                        view.event_generate('<Motion>',x=x+w//2,y=y+h//2)
                        view.event_generate('<Button-1>',x=x+w//2,y=y+h//2)
                        root.update()
                        self.assertFalse(app.selected[rid].get())
                        self.assertEqual(app.selected_groups_title.cget('text'),'已选群聊 · 5')
                        self.assertEqual(app.selection_count.cget('text'),'已勾选 5 个群')
                        app.search.set('');app.draw_groups();root.update()
                        self.assertEqual(app.group_canvas.item(rid,'image')[0],str(root._group_check_icons[0]))
                        app.save_daily()
                        self.assertEqual(len(save.call_args.args[0]['selected_groups']),5)
                        self.assertNotIn(rid,save.call_args.args[0]['selected_groups'])
                        # A row checkbox marks a deletion without removing the group yet.
                        marked_id=app.selected_groups_snapshot[0][0]
                        view.see(marked_id);root.update()
                        x,y,w,h=view.bbox(marked_id,'#0')
                        view.event_generate('<Motion>',x=x+w//2,y=y+h//2)
                        view.event_generate('<Button-1>',x=x+w//2,y=y+h//2)
                        root.update()
                        self.assertEqual(app.selected_groups_marked,{marked_id})
                        self.assertTrue(app.selected[marked_id].get())
                        app.search.set('未勾选');app.draw_groups();root.update()
                        self.assertEqual(app.selected_groups_marked,{marked_id})
                        app.selected_groups_delete.invoke();root.update()
                        self.assertFalse(app.selected[marked_id].get())
                        self.assertEqual(len(app.selected_groups_snapshot),4)
                        self.assertIn('1. ',captions())
                        # All applies to every selected group, including those hidden by search.
                        app.selected_groups_all_box.toggle();root.update()
                        self.assertEqual(len(app.selected_groups_marked),4)
                        self.assertTrue(app.selected_groups_all.get())
                        self.assert_headers_aligned(app)
                        app.selected_groups_all_box.toggle();root.update()
                        self.assertEqual(app.selected_groups_marked,set())
                        app.selected_groups_all_box.toggle();root.update()
                        app.selected_groups_delete.invoke();root.update()
                        self.assertFalse(any(var.get() for var in app.selected.values()))
                        self.assertEqual(app.selected_groups_delete.cget('state'),'disabled')
                        self.assertFalse(app.selected_groups_all.get())
                        app.save_daily()
                        self.assertEqual(save.call_args.args[0]['selected_groups'],{})
                        self.assertEqual(len(app.groups),7)
                        self.assertIn('在左侧勾选群聊',captions())
                    finally:
                        for timer in root.tk.splitlist(root.tk.call('after','info')):root.tk.call('after','cancel',timer)
                        root.destroy()
        ctk.set_widget_scaling(1)
        ctk.set_window_scaling(1)


if __name__=='__main__':unittest.main()
