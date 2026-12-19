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
    def test_unified_catalog_includes_friends_and_filters_strangers_and_system(self):
        from group_search import group_catalog, matching_groups
        people = {
            '100@chatroom': {'nick_name': '项目群', '_table': 'contact', 'local_type': 2},
            'wxid_friend': {'nick_name': '老张', 'remark': '客户张总', 'alias': 'zhang88', '_table': 'contact', 'local_type': 1},
            'wxid_chatted': {'nick_name': '李工', '_table': 'contact', 'local_type': 3},
            '259800@openim': {'nick_name': '企微王经理', '_table': 'contact', 'local_type': 5},
            'filehelper': {'_table': 'contact', 'local_type': 2},
            'wxid_temp_chat': {'nick_name': '临时咨询', '_table': 'stranger', 'local_type': 4},
            'wxid_group_stranger1': {'nick_name': '群路人甲', '_table': 'stranger', 'local_type': 1},
            'wxid_group_stranger2': {'nick_name': '群路人乙', '_table': 'contact', 'local_type': 4},
            'gh_official': {'nick_name': '某公众号', '_table': 'contact', 'local_type': 1},
            'wxid_service': {'nick_name': '认证服务号', '_table': 'contact', 'local_type': 1, 'verify_flag': 24},
            'wxid_deleted': {'nick_name': '已删好友', '_table': 'contact', 'local_type': 1, 'delete_flag': 1},
            'weixin': {'nick_name': '微信团队', '_table': 'contact', 'local_type': 1},
            'notifymessage': {'nick_name': '服务通知', '_table': 'contact', 'local_type': 0},
        }
        chats, aliases = group_catalog(people, sessions={'wxid_temp_chat', 'gh_official', 'notifymessage'})
        self.assertEqual(
            set(chats),
            {'100@chatroom', 'wxid_friend', 'wxid_chatted', '259800@openim', 'filehelper', 'wxid_temp_chat'},
        )
        self.assertEqual(chats['wxid_friend'], '客户张总')
        self.assertEqual(chats['filehelper'], '文件传输助手')
        for query in ('张总', '老张', 'zhang88', 'wxid_friend'):
            self.assertEqual([uid for uid, _ in matching_groups(chats, aliases, query)], ['wxid_friend'])

    def test_thousands_of_friends_stay_collapsed_until_searched(self):
        cfg = copy.deepcopy(DEFAULT)
        cfg['selected_groups'] = {}
        chats = {
            'g1@chatroom': '项目群甲',
            'g2@chatroom': '项目群乙',
            'wxid_active': '常聊王总',
            **{f'wxid_silent_{i:04d}': f'通讯录好友{i:04d}' for i in range(3000)},
        }
        with patch.object(gui,'load_config',return_value=cfg), patch.object(gui,'load_secrets',return_value={}), \
             patch.object(gui.App,'poll'), patch.object(gui.App,'tick'), patch('auto_update.start_auto_updates'):
            root = ctk.CTk()
            try:
                app = gui.App(root)
                app.set_groups((chats, {}, {'wxid_active'}))
                root.update()
                self.assertEqual(set(app.group_canvas.get_children()), {'g1@chatroom', 'g2@chatroom', 'wxid_active'})
                self.assertIn('输入名称可搜全部 3001 位好友', app.group_count.get())
                app.search.set('通讯录好友2580')
                app.draw_groups()
                self.assertEqual(app.group_canvas.get_children(), ('wxid_silent_2580',))
                app.selected['wxid_silent_2580'].set(True)
                gui.macos_ui.refresh_selection(app)
                app.search.set('')
                app.draw_groups()
                self.assertEqual(set(app.group_canvas.get_children()),
                                 {'g1@chatroom', 'g2@chatroom', 'wxid_active', 'wxid_silent_2580'})
            finally:
                for timer in root.tk.splitlist(root.tk.call('after','info')): root.tk.call('after','cancel',timer)
                root.destroy()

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
                app.tabs.select('聊天汇总与查询')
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
        groups={
            **{f'room-{n}@chatroom':name for n,name in enumerate([
                '上海单身活动分享3\ufe0f\u20e3','客户沟通群','设计交流与案例分享群（完整长群名应该可以悬停查看）',
                '行业资讯群','分享群'])},
            'wxid_friend_5': '分享群',
            'wxid_unselected': '未勾选的联系人',
        }
        for factor in (1,1.5,2.5):
            with self.subTest(scale=factor):
                ctk.deactivate_automatic_dpi_awareness()
                ctk.set_widget_scaling(factor)
                ctk.set_window_scaling(factor)
                cfg=copy.deepcopy(DEFAULT)
                cfg['selected_groups']=dict(list(groups.items())[:5])
                with patch.object(gui,'load_config',return_value=cfg),patch.object(gui,'load_secrets',return_value={}), \
                     patch('auto_update.start_auto_updates'), \
                     patch.object(gui.App,'poll'),patch.object(gui.App,'tick'),patch.object(gui,'save_config') as save:
                    root=ctk.CTk()
                    try:
                        app=gui.App(root)
                        root.geometry('1100x740+0+0')
                        app.tabs.select('聊天汇总与查询')
                        app.set_groups((groups,{}))
                        app.selected['wxid_friend_5'].set(True)
                        app.draw_groups()
                        gui.macos_ui.refresh_selection(app)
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
                        self.assertNotIn('未勾选的联系人',content)
                        self.assertIn('room-4@chatroom',content)
                        self.assertIn('wxid_friend_5',content)
                        self.assertIn('[群聊]',app.group_canvas.item('room-0@chatroom','text'))
                        self.assertIn('[个人]',app.group_canvas.item('wxid_friend_5','text'))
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
                        self.assertEqual(app.selected_groups_title.cget('text'),'已选聊天 · 5')
                        self.assertEqual(app.selection_count.cget('text'),'已勾选 5 项')
                        app.search.set('');app.draw_groups();root.update()
                        self.assertEqual(app.group_canvas.item(rid,'image')[0],str(root._group_check_icons[0]))
                        app.save_daily()
                        saved_daily=save.call_args.args[0]['selected_groups']
                        self.assertTrue(all(k.endswith('@chatroom') for k in saved_daily))
                        self.assertNotIn('wxid_friend_5',saved_daily)
                        self.assertNotIn(rid,saved_daily)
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
                        self.assertIn('在左侧勾选群聊或联系人',captions())
                    finally:
                        for timer in root.tk.splitlist(root.tk.call('after','info')):root.tk.call('after','cancel',timer)
                        root.destroy()
        ctk.set_widget_scaling(1)
        ctk.set_window_scaling(1)


if __name__=='__main__':unittest.main()
