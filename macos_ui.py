"""Responsive presentation layer. Existing App methods own every operation."""
import re
import tkinter as tk
from tkinter import ttk
import webbrowser
import customtkinter as ctk
from macos_theme import MACOS_THEME, family, font, frame, label, button, entry, search_entry, native_styles, PercentProgress, Tooltip, fitted_label, apply_window_icon
from motion_ui import (PhaseDots, QuotaMeter, GlassHeader, GlassTabs, bind_clear_undo,
                       copy_log, show_commands, toggle_focus)
from task_manager_ui import show_tasks

PAGES=['群聊汇总与查询','基础配置与初始化']

def display_group_name(name):
    """Render emoji keycap digits as readable text without changing stored names."""
    return re.sub(r'([0-9#*])[\ufe0e\ufe0f]?\u20e3',r'\1',name).replace('\U0001f51f','10')

class PageStack(ctk.CTkFrame):
    def __init__(self,parent):
        super().__init__(parent,fg_color='transparent',corner_radius=0)
        self.grid_rowconfigure(0,weight=1)
        self.grid_columnconfigure(0,weight=1)
        self.pages={}
        self.current=None
        self.selector=None

    def select(self,page):
        name=page if isinstance(page,str) and page in self.pages else next(n for n,p in self.pages.items() if p==page)
        if self.current: self.pages[self.current].grid_remove()
        self.pages[name].grid(row=0,column=0,sticky='nsew')
        self.current=name
        if self.selector: self.selector.set(name)

def action(app,parent,name,text,command,**kwargs):
    widget=button(parent,text,command,**kwargs)
    app.ui_controls[name]=widget
    return widget

def build_shell(app):
    from app_info import APP_NAME
    from ui_extras import build_usage_panel,show_quota_settings
    t=MACOS_THEME
    root=app.root
    ctk.set_appearance_mode('light')
    apply_window_icon(root)
    # Finish CTk's Windows titlebar setup while the window is still withdrawn.
    # Otherwise its first mainloop can hide a window deiconified before that setup.
    if isinstance(root,ctk.CTk): root.update()
    root.title(APP_NAME)
    root.geometry('980x660')
    root.minsize(840,540)
    if isinstance(root,ctk.CTk):
        from macos_dialogs import work_area
        left,top_edge,right,bottom=work_area(root)
        scale=root._get_window_scaling()
        x=max(left+12,left+(right-left-round(980*scale))//2)
        y=max(top_edge+12,top_edge+(bottom-top_edge-round(690*scale))//2)
        root.geometry(f'980x660{x:+d}{y:+d}')
    root.configure(**({'fg_color':t['bg_window']} if isinstance(root,ctk.CTk) else {'bg':t['bg_window']}))
    root.protocol('WM_DELETE_WINDOW',app.hide)
    for row in range(4): root.grid_rowconfigure(row,weight=1 if row==2 else 0)
    root.grid_columnconfigure(0,weight=1)
    app.ui_controls={}
    app.banner=tk.StringVar(root)
    app.status=tk.StringVar(root,value=app.cfg['last_run_status'])
    app.key_status=tk.StringVar(root,value=f'本机已保存数据库密钥：{len(app.secrets.get("db_keys",{}))} 个')
    from version import VERSION
    app.generated_model=tk.StringVar(root,value='本次模型：尚未生成 · 额度按所选模型统计')
    app.top_bar=GlassHeader(root,app,VERSION)
    app.top_bar.grid(row=0,column=0,sticky='ew')
    build_usage_panel(app,app.top_bar)
    nav=app.nav_bar=frame(root,height=t['nav_height'])
    nav.grid(row=1,column=0,sticky='ew',padx=16,pady=(1,0))
    nav.grid_propagate(False)
    nav.grid_columnconfigure(0,weight=1)
    app.tabs=PageStack(root)
    app.tabs.grid(row=2,column=0,sticky='nsew',padx=16,pady=8)
    for name,attribute in zip(PAGES,('workspace','config')):
        page=frame(app.tabs)
        app.tabs.pages[name]=page
        setattr(app,attribute,page)
    app.page_control=GlassTabs(nav,PAGES,app.tabs.select)
    app.page_control.grid(row=0,column=0,sticky='w')
    app.tabs.selector=app.page_control
    utilities=frame(nav)
    utilities.grid(row=0,column=1,sticky='e',padx=(8,0))
    action(app,utilities,'quota','额度管理',lambda:show_quota_settings(app),width=76,height=32).pack(side='left',padx=(0,6))
    app.toggle=action(app,utilities,'toggle','暂停定时计划',app.pause,width=108,height=32)
    app.toggle.pack(side='left',padx=(0,6))
    app.utility_commands={'hide':app.hide,'exit':app.exit}
    action(app,utilities,'tasks','任务管理',lambda:show_tasks(app),width=76,height=32).pack(side='left',padx=(0,6))
    for name,text,width in [('hide','隐藏',52),('exit','退出',52)]:
        action(app,utilities,name,text,app.utility_commands[name],width=width,height=32).pack(side='left',padx=(0,6))
    commands=action(app,utilities,'commands','快捷指令',lambda:show_commands(app),width=76,height=32)
    commands.pack(side='left')
    Tooltip(commands,'搜索页面和常用操作（Ctrl+K）')
    root.bind('<Control-k>',lambda event:show_commands(app,event) if event.widget.winfo_toplevel()==root else None,add='+')
    app.footer=footer=frame(root,fg_color=t['footer'],height=t['footer_height'])
    footer.grid(row=3,column=0,sticky='ew')
    footer.grid_propagate(False)
    footer.grid_columnconfigure(0,weight=1)
    frame(footer,fg_color=t['border_input'],height=1).grid(row=0,column=0,columnspan=5,sticky='ew')
    fitted_label(footer,app.status,width=130,size='tiny_size',height=24).grid(row=1,column=0,sticky='ew',padx=(12,6))
    fitted_label(footer,app.key_status,width=140,size='tiny_size',muted=True,height=24,
        transform=lambda text:text.replace('本机已保存数据库密钥：','本机密钥：')).grid(row=1,column=1,sticky='e',padx=4)
    fitted_label(footer,app.progress_text,width=170,size='tiny_size',height=24).grid(row=1,column=2,padx=6)
    app.progress_bar=PercentProgress(footer,app.progress_value,width=140,height=8,
        corner_radius=4,progress_color=t['progress_idle'],fg_color=t['border_card'])
    app.progress_bar.milestones=PhaseDots(footer,app.progress_value)
    app.progress_bar.milestones.grid(row=1,column=3,padx=(2,5))
    app.progress_bar.grid(row=1,column=4,padx=(2,12))
    native_styles(root,nav._get_widget_scaling())
    build_workspace(app)
    app.build_config()
    app.tabs.select(PAGES[0])
    return app.tabs

def build_usage_badges(app,parent):
    from ui_extras import UsageTracker,refresh_usage
    t=MACOS_THEME
    app.usage=UsageTracker()
    app.usage_vars={service:tk.StringVar(parent) for service in ('gemini','pushplus')}
    app.current_usage=tk.StringVar(parent)
    app.usage_source=tk.StringVar(parent)
    app.quota_badges={}
    for service,title in [('gemini','Gemini'),('pushplus','PushPlus')]:
        value=tk.StringVar(parent)
        meter=QuotaMeter(parent)
        parent.badges[service]=(value,meter)
        parent.observe(value)
        def update(*_,key=service,name=title,display=value,track=meter):
            text=app.usage_vars[key].get()
            match=re.search(r'(\d+)/(\d+).*?（([\d.]+)%）',text)
            caption=f'{name}  {match[1]}/{match[2]}  余{match[3]}%' if match else f'{name} · 待配置/确认'
            if display.get()!=caption:
                display.set(caption)
            used, limit = (int(match[1]), int(match[2])) if match else (0, 0)
            track.set(used,limit)
        app.usage_vars[service].trace_add('write',update)
        Tooltip(parent,lambda s=service:('统计模型：'+app.cfg['model']+'\n' if s=='gemini' else '')+app.usage_vars[s].get()+'\n'+app.current_usage.get()+'\n'+app.usage_source.get(),tag=service)
        app.quota_badges[service]=value
    parent.badges['local']=(tk.StringVar(parent,value='本地 OCR/语音 · 免费'),None)
    refresh_usage(app)

def build_filters(app, page):
    from history_selectors import calendar_dialog, custom_range_dialog, participant_dialog
    t=MACOS_THEME
    controls=frame(page,card=True)
    controls.grid(row=0,column=0,sticky='ew',pady=(0,8))
    controls.grid_columnconfigure(0,weight=1)
    row=frame(controls)
    row.grid(row=0,column=0,sticky='ew',padx=12,pady=(9,6))
    label(row,'时间范围',bold=True).pack(side='left',padx=(0,10))
    app.start=tk.StringVar(app.root)
    app.end=tk.StringVar(app.root)
    app.person=tk.StringVar(app.root)
    app.schedule=tk.StringVar(app.root,value=app.cfg['schedule_times'])
    app.ocr=tk.BooleanVar(app.root,value=app.cfg.get('enable_image_ocr',True))
    app.asr=tk.BooleanVar(app.root,value=app.cfg.get('enable_voice_asr',True))
    app.range_mode='过去24小时'
    app.range_buttons={}
    for text in ('过去24小时','近7天','近1个月','近1年','近3年','近5年','近10年'):
        control=action(app,row,'quick_'+text,text,lambda key=text:app.quick(key),
                       width=round(15+len(text)*11),height=27,font=font('small_size'),border_width=0)
        control.pack(side='left',padx=(0,4))
        app.range_buttons[text]=control
    custom=action(app,row,'custom_range','自定义',lambda:custom_range_dialog(app),
                  width=58,height=27,font=font('small_size'),border_width=0)
    custom.pack(side='left')
    Tooltip(custom,'依次选择起止时间，也可以直接点击下方的日期单独修改。')
    for variable,title,name in [(app.asr,'语音转写','asr'),(app.ocr,'图片 OCR','ocr')]:
        checkbox=ctk.CTkCheckBox(row,text=title,variable=variable,font=font('small_size'),width=85,
            checkbox_width=17,checkbox_height=17,corner_radius=5,border_width=2,
            fg_color=t['primary'],hover_color=t['primary_hover'],border_color=t['checkbox_border'],text_color=t['text'])
        checkbox.pack(side='right',padx=(6,0))
        app.ui_controls[name]=checkbox
    row=frame(controls)
    row.grid(row=1,column=0,sticky='ew',padx=12,pady=(0,10))
    row.grid_columnconfigure(1,weight=1)
    row.grid_columnconfigure(3,weight=1)
    row.grid_columnconfigure(5,weight=2)
    for col,title,var,key in [(0,'起始时间',app.start,'start'),(2,'结束时间',app.end,'end')]:
        label(row,title).grid(row=0,column=col,padx=(10 if col else 0,8))
        control=action(app,row,key,'选择日期',lambda v=var,title=title:calendar_dialog(app.root,v,title),
                       textvariable=var,width=146)
        control.grid(row=0,column=col+1,sticky='ew')
        Tooltip(control,'点击自定义日期和时间，结束时间包含所选分钟。')
    label(row,'发言人').grid(row=0,column=4,padx=(12,8))
    field=app.person_entry=search_entry(row,app.person,width=108)
    field.grid(row=0,column=5,sticky='ew')
    Tooltip(field,lambda:app.person.get().strip() or '输入昵称、备注或微信标识，留空查询全部发言人。')
    # CTk placeholders disappear with a textvariable. Lay out a hint only when empty.
    hint=label(field,'全部发言人',muted=True,fg_color=t['bg_input'],height=20)
    hint.bind('<Button-1>',lambda _:field.focus_set())
    def show_hint(*_):
        if app.person.get() or field.focus_get() == field._entry:
            hint.place_forget()
        else:
            hint.place(x=9,rely=.5,anchor='w')
    field.bind('<FocusIn>',lambda _:hint.place_forget(),add='+')
    field.bind('<FocusOut>',show_hint,add='+')
    app.person.trace_add('write',show_hint)
    show_hint()
    action(app,row,'choose_person','选择',lambda:participant_dialog(app),width=48).grid(row=0,column=6,padx=(5,0))
    clear=action(app,row,'clear_person','清除',app.clear_person,width=48,state='disabled')
    clear.grid(row=0,column=7,padx=(4,0))
    app.person.trace_add('write',lambda *_:clear.configure(state='normal' if app.person.get() else 'disabled'))


def group_divider(content,panel):
    """Keep the user's preferred width in logical pixels as the window resizes."""
    theme=MACOS_THEME
    scale=content._get_widget_scaling
    default=285
    preferred=default
    grip=tk.Canvas(content,width=round(14*scale()),height=1,highlightthickness=0,
                   bg=theme['bg_card'],cursor='sb_h_double_arrow',takefocus=True)
    grip.grid(row=0,column=2,sticky='ns')
    line=grip.create_line(0,0,0,0,fill=theme['border_input'])
    handle=grip.create_line(0,0,0,0,fill=theme['hint'],capstyle='round')
    def paint(event):
        x,y=event.width//2,event.height//2
        half=min(round(16*scale()),y)
        grip.coords(line,x,0,x,event.height)
        grip.coords(handle,x,y-half,x,y+half)
        grip.itemconfigure(handle,width=round(4*scale()))
    def clamp(requested):
        limit=max(220,int(content.winfo_width()/scale())-290)
        return max(220,min(limit,round(requested)))
    def resize(requested=None):
        nonlocal preferred
        if content.winfo_width()<=1:
            return
        if requested is not None:
            preferred=clamp(requested)
        target=clamp(preferred)
        if panel.cget('width')!=target:
            panel.configure(width=target)
    # Moving a single native guide avoids a full layout and glass redraw on
    # every pointer event. Keep the pointer in screen pixels until release.
    guide=tk.Frame(content,bg=theme['primary'],borderwidth=0,highlightthickness=0,
                   cursor='sb_h_double_arrow',takefocus=False)
    origin=None
    def cancel(_=None):
        nonlocal origin
        if origin is not None:
            origin=None
            guide.place_forget()
    def start(event):
        nonlocal origin
        cancel()
        tip.hide()
        grip.focus_set()
        origin=event.x_root,panel.cget('width')
    def target_width(event):
        x,width=origin
        return clamp(width+(x-event.x_root)/scale())
    def drag(event):
        if origin is None:
            return
        center=grip.winfo_x()+grip.winfo_width()//2
        offset=round((panel.cget('width')-target_width(event))*scale())
        guide.place(x=center+offset,y=0,anchor='n',width=max(2,round(2*scale())),relheight=1)
    def finish(event):
        if origin is None:
            return
        width=target_width(event)
        cancel()
        if panel.cget('width')!=width:
            resize(width)
    def reset(event):
        cancel()
        resize(default)
    grip.bind('<Configure>',paint)
    grip.bind('<ButtonPress-1>',start)
    grip.bind('<B1-Motion>',drag)
    grip.bind('<ButtonRelease-1>',finish)
    grip.bind('<Escape>',cancel)
    grip.bind('<FocusOut>',cancel)
    grip.bind('<Unmap>',cancel)
    grip.bind('<Double-Button-1>',reset)
    grip.bind('<Left>',lambda _:resize(panel.cget('width')+16))
    grip.bind('<Right>',lambda _:resize(panel.cget('width')-16))
    grip.bind('<Enter>',lambda _:grip.itemconfigure(handle,fill=theme['primary']))
    grip.bind('<Leave>',lambda _:grip.itemconfigure(handle,fill=theme['hint']))
    content.bind('<Configure>',lambda _:resize(),add='+')
    tip=Tooltip(grip,'拖动蓝线，松开调整宽度。双击恢复默认。')
    return grip


class GroupNameTip(Tooltip):
    """Only show a tooltip when the hovered row cannot display its full name."""
    def __init__(self,view):
        super().__init__(view,'')
        view.bind('<Motion>',self.schedule,add='+')
        view.bind('<MouseWheel>',self.hide,add='+')
        view.bind('<Configure>',self.hide,add='+')
        view.bind('<Unmap>',self.hide,add='+')

    def show(self):
        view=self.widget
        x,y=view.winfo_pointerxy()
        rid=view.identify_row(y-view.winfo_rooty())
        if not rid or view.identify_column(x-view.winfo_rootx())!='#0':
            return
        self.text=view.item(rid,'text').strip()
        font=ttk.Style(view).lookup('Groups.Treeview','font')
        room=view.column('#0','width')-round(25*ctk.ScalingTracker.get_widget_scaling(view))
        if int(view.tk.call('font','measure',font,self.text))>room:
            super().show()


def build_workspace(app):
    t=MACOS_THEME
    page=app.workspace
    page.grid_columnconfigure(0,weight=1)
    page.grid_rowconfigure(1,weight=1)
    build_filters(app,page)
    card=frame(page,card=True)
    card.grid(row=1,column=0,sticky='nsew')
    card.grid_rowconfigure(1,weight=1)
    card.grid_columnconfigure(0,weight=1)
    row=frame(card)
    row.grid(row=0,column=0,sticky='ew',padx=12,pady=(9,7))
    row.grid_columnconfigure(1,weight=1)
    label(row,'搜索群聊',bold=True).grid(row=0,column=0,padx=(0,10))
    app.search=tk.StringVar()
    app.group_search_task=None
    app.search.trace_add('write',lambda *_:queue_group_search(app))
    app.search_entry=search_box(app,row,app.search,'search_daily',app.draw_groups)
    app.search_entry.master.grid(row=0,column=1,sticky='ew')
    clear=action(app,row,'clear_daily','清空',lambda:None,width=48)
    clear.grid(row=0,column=2,padx=6)
    bind_clear_undo(app.search_entry,app.search,clear)
    app.group_count=tk.StringVar(value='请刷新群列表')
    fitted_label(row,app.group_count,width=160,size='small_size',muted=True,
        transform=lambda text:text.split('；')[0]).grid(row=0,column=3,padx=4)
    action(app,row,'refresh_groups','刷新群列表',app.refresh_groups,width=88).grid(row=0,column=4,padx=(4,0))
    restore=action(app,row,'restore_daily','载入日报群',app.restore_daily_groups,width=88)
    restore.grid(row=0,column=5,padx=(6,0))
    Tooltip(restore,'用已保存的定时日报群替换本次选择，不改变时间和发言人。')
    action(app,row,'schedule_times','定时日报设置',app.edit_schedule,width=100).grid(row=0,column=6,padx=(6,0))
    content=frame(card)
    content.grid(row=1,column=0,sticky='nsew',padx=8)
    content.grid_columnconfigure(0,weight=1)
    content.grid_rowconfigure(0,weight=1)
    scale=content._get_widget_scaling()
    style=ttk.Style(app.root)
    style.configure('Groups.Treeview',font=(family(app.root),-round(t['body_size']*scale)),
        rowheight=round(21*scale),borderwidth=0,background=t['bg_card'],fieldbackground=t['bg_card'])
    style.layout('Groups.Treeview',[('Treeview.treearea',{'sticky':'nswe'})])
    # Flat lists have no disclosure arrows. Start each image at the same
    # inset as the checkbox above it, independent of the native theme's indent.
    style.layout('Groups.Treeview.Item',[('Treeitem.image',{'side':'left','sticky':''}),
                                         ('Treeitem.text',{'side':'left','sticky':'nswe'})])
    check_style=dict(font=font(),height=21,checkbox_width=18,checkbox_height=18,
                     border_width=2,border_color=t['checkbox_border'],fg_color=t['primary'])
    left=frame(content)
    left.grid(row=0,column=0,columnspan=2,sticky='nsew')
    left.grid_columnconfigure(0,weight=1)
    left.grid_rowconfigure(1,weight=1)
    app.groups_all=tk.BooleanVar(app.root,value=False)
    app.groups_all_box=ctk.CTkCheckBox(left,text='全选',variable=app.groups_all,width=125,
        command=lambda:select_all_groups(app),**check_style)
    app.groups_all_box.grid(row=0,column=0,sticky='w',padx=(4,0),pady=(0,2))
    Tooltip(app.groups_all_box,'勾选或取消当前列表里的全部群聊。搜索时只更改匹配的群聊。')
    canvas=app.group_canvas=ttk.Treeview(left,show='tree',selectmode='none',style='Groups.Treeview')
    canvas.column('#0',width=200,minwidth=100,stretch=True)
    GroupNameTip(canvas)
    canvas.grid(row=1,column=0,sticky='nsew',padx=(round(4*scale),0))
    scrollbar=app.group_scrollbar=ctk.CTkScrollbar(left,orientation='vertical',command=canvas.yview,
        fg_color=t['bg_card'],button_color=t['border_input'],button_hover_color=t['hint'],width=12)
    scrollbar.grid(row=1,column=1,sticky='ns')
    def toggle_group(event=None):
        rid=canvas.identify_row(event.y) if event is not None and event.type==tk.EventType.ButtonPress else canvas.focus()
        if rid in app.selected and rid in app.groups:
            canvas.focus_set()
            canvas.focus(rid)
            value=app.selected[rid]
            value.set(not value.get())
            canvas.item(rid,image=app.root._group_check_icons[int(value.get())])
            refresh_selection(app)
        return 'break'
    canvas.bind('<Button-1>',toggle_group)
    canvas.bind('<space>',toggle_group)
    canvas.bind('<Double-1>',lambda _: 'break')
    # Stop before the native class/root bindings: each wheel event scrolls once.
    canvas.bind('<MouseWheel>',app.scroll_groups,add='+')
    canvas.configure(yscrollcommand=scrollbar.set)
    app.scroll_targets.append((canvas,scrollbar))
    app.root.bind('<MouseWheel>',app.scroll_groups,add='+')
    selected_panel=app.selected_groups_panel=frame(content,card=True,width=285)
    selected_panel.grid(row=0,column=3,sticky='nsew',padx=(0,4))
    app.group_divider=group_divider(content,selected_panel)
    selected_panel.grid_propagate(False)
    selected_panel.grid_columnconfigure(0,weight=1)
    selected_panel.grid_rowconfigure(3,weight=1)
    app.selected_groups_title=label(selected_panel,'已选群聊 · 0',size='section_size',bold=True)
    app.selected_groups_title.grid(row=0,column=0,columnspan=2,sticky='w',padx=12,pady=(6,0))
    label(selected_panel,'仅调整本次名单，不影响定时日报',size='small_size',muted=True).grid(
        row=1,column=0,columnspan=2,sticky='w',padx=12,pady=(0,3))
    app.selected_groups_marked=set()
    app.selected_groups_all=tk.BooleanVar(app.root,value=False)
    # Share the tree's grid column so the scrollbar never shifts the header.
    remove_width=68
    selection_tools=frame(selected_panel)
    selection_tools.grid(row=2,column=0,sticky='ew',padx=(12,0),pady=(0,4))
    app.selected_groups_all_box=ctk.CTkCheckBox(selection_tools,text='全选',variable=app.selected_groups_all,
        command=lambda:select_all_group_removals(app),width=64,**check_style)
    app.selected_groups_all_box.pack(side='left')
    Tooltip(app.selected_groups_all_box,'勾选右侧全部群聊，点击“删除所选”后才会移出本次名单。')
    app.selected_groups_delete=button(selection_tools,'删除所选',lambda:remove_selected_groups(app),
                                      width=remove_width,height=26,corner_radius=6)
    app.selected_groups_delete.pack(side='right')
    # Match the left list's line height. A fixed action column keeps long names
    # from wrapping the delete target onto another row.
    chosen=app.selected_groups_view=ttk.Treeview(selected_panel,show='tree',selectmode='none',
        columns=('remove',),style='Groups.Treeview')
    chosen.column('#0',width=1,minwidth=1,stretch=True)
    chosen.column('remove',width=round(remove_width*scale),stretch=False,anchor='center',minwidth=1)
    chosen.grid(row=3,column=0,sticky='nsew',padx=(round(12*scale),0),pady=(0,round(6*scale)))
    selected_bar=ctk.CTkScrollbar(selected_panel,command=chosen.yview,width=12,
        fg_color=t['bg_card'],button_color=t['border_input'],button_hover_color=t['hint'])
    selected_bar.grid(row=3,column=1,sticky='ns',padx=(0,6),pady=(0,11))
    chosen.configure(yscrollcommand=selected_bar.set)
    def mark_or_remove(event):
        rid=chosen.identify_row(event.y) if event.type==tk.EventType.ButtonPress else chosen.focus()
        if rid in app.groups:
            chosen.focus_set()
            chosen.focus(rid)
            if event.type==tk.EventType.ButtonPress and chosen.identify_column(event.x)=='#1':
                return remove_selected_group(app,rid)
            toggle_group_removal(app,rid)
        return 'break'
    chosen.bind('<Button-1>',mark_or_remove)
    chosen.bind('<Double-1>',lambda _: 'break')
    chosen.bind('<space>',mark_or_remove)
    chosen.bind('<Motion>',lambda e:chosen.configure(cursor='hand2' if chosen.identify_row(e.y) in app.groups else 'arrow'))
    GroupNameTip(chosen)
    chosen.bind('<MouseWheel>',app.scroll_groups,add='+')
    app.scroll_targets.append((chosen,selected_bar))
    app.selected_groups_snapshot=None
    actions=frame(card)
    actions.grid(row=2,column=0,sticky='ew',padx=12,pady=8)
    app.focus_button=action(app,actions,'focus_mode','专注',lambda:toggle_focus(app),width=76)
    app.focus_button.pack(side='left',padx=(0,8))
    Tooltip(app.focus_button,'收起顶部概览，留出更多空间给群列表')
    app.selection_count=label(actions,'已勾选 0 个群',size='small_size',fg_color=t['selected_bg'],
        text_color=t['selected_text'],corner_radius=t['pill_radius'])
    app.selection_count.pack(side='left',ipadx=8)
    app.group_count.trace_add('write',lambda *_:refresh_selection(app))
    action(app,actions,'show_log','运行日志',lambda:show_log(app),width=74).pack(side='left',padx=(8,0))
    action(app,actions,'open_exports','打开导出目录',app.open_exports,width=100).pack(side='left',padx=(6,0))
    analyze=action(app,actions,'export_summary','导出记录 + 分析 + 推送手机',
                   lambda:app.custom(True),primary=True,width=202)
    analyze.pack(side='right')
    Tooltip(analyze,'确认后按群保存记录，由 Gemini 分别分析，再把分析报告推送到手机。')
    local=action(app,actions,'export_only','仅导出记录',lambda:app.custom(False),width=96)
    local.pack(side='right',padx=(6,6))
    Tooltip(local,'按群保存到本地，不分析、不推送。\n只需文字时，可先取消勾选「图片 OCR」和「语音转写」来加快导出。')
    app.quick('过去24小时')
    app.start.trace_add('write',app.date_edited)
    app.end.trace_add('write',app.date_edited)
    app.log_lines=[]
    app.log=None
    refresh_selection(app)

def update_range(app):
    t=MACOS_THEME
    for text,control in {**app.range_buttons,'自定义':app.ui_controls['custom_range']}.items():
        active=text==app.range_mode
        control.configure(fg_color=t['primary'] if active else t['bg_input'],
                          hover_color=t['primary_hover'] if active else t['secondary_hover'],
                          text_color=t['white'] if active else t['text'])


def update_log_progress(app):
    report=app.report_progress
    if report is None or app.log is None or not app.log.winfo_exists():
        return
    running=report.state=='running'
    cancelling=running and app.cancel.is_set()
    caption,records,clock=report.display(cancelling)
    snapshot=(caption,records,clock,report.state,cancelling)
    if app.log_snapshot==snapshot:
        return
    app.log_snapshot=snapshot
    app.log_summary.grid()
    app.log_stage.configure(text=caption)
    app.log_records.configure(text=records)
    app.log_clock.configure(text=clock)
    app.log_bar.set(report.percent/100)
    color={'done':'progress_done','running':'primary','error':'progress_running','idle':'progress_idle'}
    app.log_bar.configure(progress_color=MACOS_THEME[color[report.state]])
    if running:
        app.log_cancel.configure(state='disabled' if cancelling else 'normal')
        app.log_cancel.pack(side='right',padx=(0,6))
    else:
        app.log_cancel.pack_forget()


def show_log(app):
    from macos_dialogs import dialog, reveal
    if app.log is not None and app.log.winfo_exists():
        update_log_progress(app)
        reveal(app.log.winfo_toplevel())
        return
    t=MACOS_THEME
    window=dialog(app.root,'运行日志',780,480,(550,300))
    window.grid_rowconfigure(2,weight=1)
    heading=frame(window)
    heading.grid(row=0,column=0,sticky='ew',padx=14,pady=(10,4))
    label(heading,'运行日志',size='section_size',bold=True).pack(side='left')
    copy=action(app,heading,'copy_log','复制日志',lambda:copy_log(app,copy),width=92,height=26)
    copy.pack(side='right')
    app.log_cancel=button(heading,'取消任务',app.cancel_task,width=92,height=26)
    app.log_snapshot=None
    summary=app.log_summary=frame(window,card=True)
    summary.grid(row=1,column=0,sticky='ew',padx=10,pady=(3,8))
    summary.grid_columnconfigure(0,weight=1)
    summary.grid_columnconfigure(1,weight=1)
    app.log_stage=label(summary,'',bold=True)
    app.log_stage.grid(row=0,column=0,columnspan=2,sticky='w',padx=12,pady=(7,3))
    app.log_bar=ctk.CTkProgressBar(summary,height=7,fg_color=t['border_card'])
    app.log_bar.grid(row=1,column=0,columnspan=2,sticky='ew',padx=12,pady=3)
    app.log_records=label(summary,'',text_color=t['selected_text'])
    app.log_records.grid(row=2,column=0,sticky='w',padx=(12,0),pady=(3,7))
    app.log_clock=label(summary,'',muted=True)
    app.log_clock.grid(row=2,column=1,sticky='e',padx=(0,12),pady=(3,7))
    summary.grid_remove()
    content=frame(window,fg_color=t['log'],corner_radius=8)
    content.grid(row=2,column=0,sticky='nsew',padx=10,pady=(0,10))
    content.grid_columnconfigure(0,weight=1)
    content.grid_rowconfigure(0,weight=1)
    app.log=tk.Text(content,wrap='word',font=(family(app.root),-round(t['body_size']*window._get_window_scaling())),
        bg=t['log'],fg=t['text'],relief='flat',borderwidth=0,highlightthickness=0,padx=10,pady=8,height=4,width=10)
    app.log.grid(row=0,column=0,sticky='nsew',padx=(4,0),pady=4)
    scroll=ctk.CTkScrollbar(content,command=app.log.yview,fg_color=t['log'],button_color=t['border_input'],width=12)
    scroll.grid(row=0,column=1,sticky='ns',padx=(0,4),pady=4)
    app.log.configure(yscrollcommand=scroll.set)
    app.log.insert('end',''.join(app.log_lines))
    app.log.see('end')
    app.log.configure(state='disabled')
    update_log_progress(app)
    window.bind('<Escape>',lambda _:window.destroy())
    reveal(window)

def build_config(app):
    from jobs import export_directory
    from credential_ui import show_credentials,show_image_key_help,GEMINI_KEYS_URL,PUSHPLUS_KEYS_URL
    from ui_extras import show_help,show_author
    t=MACOS_THEME
    page=app.config
    page.grid_rowconfigure(0,weight=1)
    page.grid_columnconfigure(0,weight=1)
    outer=app.config_scroll=ctk.CTkScrollableFrame(page,fg_color=t['bg_window'],corner_radius=0,
        scrollbar_button_color=t['border_input'],scrollbar_button_hover_color=t['hint'])
    outer.grid(row=0,column=0,sticky='nsew')
    outer.grid_columnconfigure(0,weight=1)
    core=frame(outer,card=True)
    core.grid(row=0,column=0,sticky='ew',padx=2,pady=(10,6))
    core.grid_columnconfigure(1,weight=1)
    label(core,'接口与路径配置',size='section_size',bold=True).grid(row=0,column=0,columnspan=3,sticky='w',padx=12,pady=(8,4))
    app.fields={}
    app.field_entries={}
    specs=[('微信 4.x 账号目录','wechat_dir',False),('Gemini API Key','gemini_api_key',True),
        ('PushPlus Token','pushplus_token',True),('代理地址','proxy_url',False),('Gemini 模型名称','model',False),
        ('V2 图片密钥（必需）','image_key_hex',True),('导出文件保存目录','export_dir',False)]
    for row,(text,key,secret) in enumerate(specs,1):
        caption=frame(core)
        caption.grid(row=row,column=0,sticky='e',padx=(12,8),pady=1)
        label(caption,text,size='small_size').pack(side='left')
        if key in ('gemini_api_key','pushplus_token','image_key_hex'):
            command=(lambda:show_image_key_help(app)) if key=='image_key_hex' else (lambda url=GEMINI_KEYS_URL if key=='gemini_api_key' else PUSHPLUS_KEYS_URL:webbrowser.open(url))
            action(app,caption,'get_'+key,'说明 ↗' if key=='image_key_hex' else '获取 ↗',command,
                width=48,height=24,font=font('tiny_size'),fg_color='transparent',text_color=t['primary'],border_width=0).pack(side='left',padx=(3,0))
        value=str(export_directory(app.cfg)) if key=='export_dir' else (app.secrets if secret else app.cfg).get(key,'')
        app.fields[key]=var=tk.StringVar(value=value)
        if key=='model':
            from model_catalog import FREE_TEXT_MODELS
            widget=ctk.CTkComboBox(core,variable=var,values=list(FREE_TEXT_MODELS),height=28,width=150,
                font=font(),dropdown_font=font(),fg_color=t['bg_input'],border_color=t['border_input'],border_width=1,
                button_color=t['border_card'],button_hover_color=t['secondary_hover'],text_color=t['text'],
                dropdown_fg_color=t['bg_card'],dropdown_text_color=t['text'])
            Tooltip(widget,'官方列有免费层（2026-11-18 核实）；额度按项目/模型分别统计。限流时尝试 3.8 Flash → 3.5 Flash-Lite，跳过重复型号。')
        else:
            widget=entry(core,var,width=150,height=28,show='•' if secret else '')
        app.field_entries[key]=widget
        widget.grid(row=row,column=1,sticky='ew',padx=(0,8),pady=1)
        if key in ('gemini_api_key','pushplus_token'):
            service='gemini' if key=='gemini_api_key' else 'pushplus'
            action(app,core,'manage_'+service,'＋ 管理',lambda s=service:show_credentials(app,s),width=80,height=28).grid(row=row,column=2,padx=(0,12),pady=1)
        elif key=='export_dir':
            action(app,core,'choose_export_dir','选择目录',app.choose_export_dir,width=80,height=28).grid(row=row,column=2,padx=(0,12),pady=1)
        elif key=='wechat_dir':
            action(app,core,'choose_wechat_dir','选择目录',app.choose_wechat_dir,width=80,height=28).grid(row=row,column=2,padx=(0,12),pady=1)
    controls=frame(core)
    controls.grid(row=8,column=0,columnspan=3,sticky='ew',padx=12,pady=(6,8))
    label(controls,'凭据在本机加密保存 · 两个服务均支持备用凭据',size='tiny_size',muted=True).pack(side='left')
    action(app,controls,'save_base','保存参数',app.save_base,primary=True,width=100,height=28).pack(side='right')
    tools=frame(outer,card=True)
    tools.grid(row=1,column=0,sticky='ew',padx=2,pady=(0,8))
    from version import VERSION
    label(tools,f'初始化与维护 · v{VERSION}',size='section_size',bold=True).pack(anchor='w',padx=12,pady=(8,4))
    row=frame(tools)
    row.pack(fill='x',padx=12,pady=(0,10))
    for name,text,command,width in [
        ('open_wizard','数据库 / 图片密钥',app.open_wizard,145),
        ('check_export_sources','重新校验分库',app.check_export_sources,104),
        ('test_push','测试手机推送',app.test_push,88),
        ('help','使用说明',lambda:show_help(app),64),
        ('author','联系作者',lambda:show_author(app),64),
        ('check_updates','检查更新',app.check_updates,76),
        ('optional_components','图片/语音组件',app.optional_components,102)]:
        action(app,row,name,text,command,width=width,height=28,font=font('small_size')).pack(side='left',padx=(0,6))
    backup_row=frame(tools)
    backup_row.pack(fill='x',padx=12,pady=(0,10))
    action(app,backup_row,'import_export_keys','导入已有凭据备份',app.import_export_keys,
           width=132,height=28,font=font('small_size')).pack(side='left')


def queue_group_search(app):
    if app.group_search_task is not None:
        app.root.after_cancel(app.group_search_task)
    app.group_search_task=app.root.after(140,app.draw_groups)


def listed_groups(app):
    # Include off-screen rows and exclude the empty-results placeholder.
    return [rid for rid in app.group_canvas.get_children() if rid in app.groups]


def select_all_groups(app):
    if app.group_search_task is not None:
        # The search changed during the debounce interval. Resolve the scope
        # and checkbox state before applying the click to any rows.
        app.draw_groups()
        selected=not app.groups_all.get()
    else:
        selected=app.groups_all.get()
    icon=app.root._group_check_icons[int(selected)]
    for rid in listed_groups(app):
        if app.selected[rid].get()!=selected:
            app.selected[rid].set(selected)
            app.group_canvas.item(rid,image=icon)
    refresh_selection(app)


def refresh_selection(app):
    chosen=[(rid,app.group_label(rid,app.groups[rid])) for rid,var in app.selected.items() if rid in app.groups and var.get()]
    chosen.sort(key=lambda item:(item[1].casefold(),item[0]))
    count=len(chosen)
    listed=listed_groups(app)
    selected_ids={rid for rid,_ in chosen}
    app.groups_all.set(bool(listed) and selected_ids.issuperset(listed))
    app.groups_all_box.configure(text='全选搜索结果' if app.search.get().strip() else '全选',
                                 state='normal' if listed else 'disabled')
    app.selection_count.configure(text=f'已勾选 {count} 个群')
    for key in ('export_only','export_summary'):
        app.ui_controls[key].configure(state='normal' if count else 'disabled')
    app.selected_groups_marked.intersection_update(selected_ids)
    marked=app.selected_groups_marked
    app.selected_groups_all.set(bool(chosen) and len(marked)==count)
    app.selected_groups_all_box.configure(state='normal' if chosen else 'disabled',
        text=f'全选（{len(marked)}）' if marked else '全选')
    app.selected_groups_delete.configure(state='normal' if marked else 'disabled')
    snapshot=tuple(chosen)
    if snapshot==app.selected_groups_snapshot:
        return
    app.selected_groups_snapshot=snapshot
    app.selected_groups_title.configure(text=f'已选群聊 · {count}')
    view=app.selected_groups_view
    position=view.yview()[0]
    focused=view.focus()
    view.delete(*view.get_children())
    if not chosen:
        view.insert('','end',text='在左侧勾选群聊')
    from collections import Counter
    names=Counter(name for _,name in chosen)
    for index,(rid,name) in enumerate(chosen,1):
        caption=name if names[name]==1 else f'{name}（{rid}）'
        view.insert('','end',iid=rid,text=f'  {index}. {caption}',values=('删除',),
                    image=app.root._group_check_icons[int(rid in marked)])
    if focused and view.exists(focused):
        view.focus(focused)
    view.yview_moveto(position)


def remove_selected_group(app,rid):
    return remove_selected_groups(app,[rid])


def toggle_group_removal(app,rid):
    if rid in app.selected_groups_marked:
        app.selected_groups_marked.remove(rid)
    else:
        app.selected_groups_marked.add(rid)
    app.selected_groups_snapshot=None
    refresh_selection(app)
    return 'break'


def select_all_group_removals(app):
    app.selected_groups_marked={rid for rid,var in app.selected.items() if rid in app.groups and var.get()} if app.selected_groups_all.get() else set()
    app.selected_groups_snapshot=None
    refresh_selection(app)


def remove_selected_groups(app,group_ids=None):
    targets=list(app.selected_groups_marked if group_ids is None else group_ids)
    removed=0
    for rid in targets:
        if rid not in app.selected or rid not in app.groups or not app.selected[rid].get():
            continue
        app.selected[rid].set(False)
        removed+=1
        if app.group_canvas.exists(rid):
            app.group_canvas.item(rid,image=app.root._group_check_icons[0])
    refresh_selection(app)
    if removed:
        app.status.set(f'已从本次选择移除 {removed} 个群，定时日报未更改。')
    return 'break'

def search_box(app,parent,variable,name,callback):
    box=frame(parent,fg_color=MACOS_THEME['bg_input'],corner_radius=14,border_width=1,border_color=MACOS_THEME['border_input'])
    box.grid_columnconfigure(0,weight=1)
    field=search_entry(box,variable,width=100,border_width=0,height=26,corner_radius=8)
    field.grid(row=0,column=0,sticky='ew',padx=(6,0),pady=3)
    field.bind('<FocusIn>',lambda _:box.configure(border_color=MACOS_THEME['primary']),add='+')
    field.bind('<FocusOut>',lambda _:box.configure(border_color=MACOS_THEME['border_input']),add='+')
    action(app,box,name,'🔍',callback,width=28,height=26,border_width=0,text_color=MACOS_THEME['primary']).grid(row=0,column=1,padx=(0,7))
    field.bind('<Return>',lambda _:callback())
    Tooltip(field,'输入即筛选；也可点击放大镜或按 Enter。')
    return field
