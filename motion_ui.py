"""Native transitions and shortcuts for the desktop workspace."""
import tkinter as tk
from tkinter import font as tkfont

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageTk
from macos_theme import MACOS_THEME as T, button, entry, family, frame, label, glass_image, Tooltip, motion_enabled


class Transition:
    """A short, interruptible animation owned by a single Tk widget."""

    def __init__(self, widget):
        self.widget = widget
        self.timer = widget._root()
        self.pending = None
        tk.Misc.bind(widget, '<Destroy>', self.stop, add='+')

    def stop(self, _=None):
        if self.pending is not None:
            self.timer.after_cancel(self.pending)
            self.pending = None

    def play(self, draw):
        self.stop()
        if not motion_enabled(self.widget):
            draw(1)
            return

        def step(index):
            self.pending = None
            draw(1 - (1 - index / 8) ** 3)
            if index < 8:
                self.pending = self.timer.after(16, step, index + 1)

        step(1)


class GlassTabs(tk.Canvas):
    """The moving lens is a single cached surface, with stationary native text."""
    def __init__(self, parent, values, command, height=38):
        self.values=values
        self.command=command
        self.ui_scale=s=ctk.ScalingTracker.get_widget_scaling(parent)
        self.face=tkfont.Font(root=parent,family=family(parent),size=-round(s*T['body_size']),weight='bold')
        self.pad=round(3*s)
        self.step=max(map(self.face.measure,values))+round(23*s)
        w,h=self.step*len(values)+self.pad*2,round(height*s)
        super().__init__(parent,width=w,height=h,highlightthickness=0,bd=0,bg=T['bg_window'],
                         takefocus=True,cursor='hand2')
        self.transition=Transition(self)
        self.track=glass_image(self,w,h,'track')
        self.lens=glass_image(self,self.step,h-self.pad*2,'lens')
        self.create_image(0,0,anchor='nw',image=self.track)
        self.hover_lens=glass_image(self,self.step,h-self.pad*2,'tab_hover')
        self.hover_id=self.create_image(0,self.pad,anchor='nw',image=self.hover_lens,state='hidden')
        self.thumb=self.create_image(self.pad,self.pad,anchor='nw',image=self.lens)
        self.pos=0
        self.index_selected=0
        self.captions=[self.create_text(self.pad+round((i+.5)*self.step),h//2,
                       text=name,font=self.face,fill=T['selected_text'] if i==0 else T['text'])
                       for i,name in enumerate(values)]
        self.bind('<Motion>',self.hover)
        self.bind('<Leave>',lambda _:self.itemconfigure(self.hover_id,state='hidden'))
        self.bind('<Button-1>',self.choose)
        self.bind('<Left>',lambda _: self.command(values[(self.index_selected-1)%len(values)]))
        self.bind('<Right>',lambda _: self.command(values[(self.index_selected+1)%len(values)]))
        self.bind('<FocusIn>',lambda _:self.itemconfigure(self.captions[self.index_selected],fill=T['primary']))
        self.bind('<FocusOut>',lambda _:self.itemconfigure(self.captions[self.index_selected],fill=T['selected_text']))

    def hover(self,event):
        index=(event.x-self.pad)//self.step
        if 0<=index<len(self.values) and index!=self.index_selected:
            self.coords(self.hover_id,self.pad+index*self.step,self.pad)
            self.itemconfigure(self.hover_id,state='normal')
        else:
            self.itemconfigure(self.hover_id,state='hidden')

    def choose(self,event):
        self.focus_set()
        index=max(0,min(len(self.values)-1,(event.x-self.pad)//self.step))
        self.command(self.values[index])

    def get(self):
        return self.values[self.index_selected]

    def set(self,name):
        if name==self.get():
            return
        target=self.values.index(name)
        self.itemconfigure(self.hover_id,state='hidden')
        self.itemconfigure(self.captions[self.index_selected],fill=T['text'])
        self.index_selected=target
        self.itemconfigure(self.captions[target],fill=T['primary'] if self.focus_get()==self else T['selected_text'])
        start=self.pos
        def move(fraction):
            self.pos=start+(target-start)*fraction
            self.coords(self.thumb,self.pad+round(self.pos*self.step),self.pad)
        self.transition.play(move)


def sky():
    """Draw the static backdrop once. Only the header needs a coloured backdrop."""
    import math
    w,h=1100,108
    artwork=Image.new('RGB',(w,h),'#BAE7FF')
    paint=ImageDraw.Draw(artwork,'RGBA')
    for center,radius,color in [(15,405,(180,191,255)),(510,330,(98,196,255)),
                                (805,291,(175,144,255)),(1097,268,(255,201,235))]:
        for x in range(max(0,center-radius),min(w,center+radius)):
            power=1-((x-center)/radius)**2
            paint.line((x,0,x,h),fill=color+(round(200*power**2),))
    # Offset curves imitate light reflected through the edge of a glass sheet.
    for phase,level,amp,colour in [(45,37,54,(244,255,255,109)),(200,64,51,(107,167,255,88)),
                                   (319,66,39,(255,255,255,93)),(-38,85,40,(133,255,241,100))]:
        path=[(x,round(level+amp*math.sin((x+phase)/116))) for x in range(0,w+3,2)]
        paint.polygon(path+[(w,h),(0,h)],fill=colour)
        paint.line(path,fill=(255,255,255,160),width=2)
    artwork=artwork.filter(ImageFilter.GaussianBlur(1.4))
    fade=Image.new('L',(1,h))
    fade.putdata([int(255*(1-(y/(h-1))**2.1)) for y in range(h)])
    return Image.composite(artwork,Image.new('RGB',(w,h),T['bg_window']),fade.resize((w,h)))


class GlassHeader(tk.Canvas):
    """Live, DPI-scaled labels over a static backdrop with compact quota pills."""
    def __init__(self,parent,app,version):
        self.ui_scale=s=ctk.ScalingTracker.get_widget_scaling(parent)
        super().__init__(parent,width=1,height=round(s*T['top_height']),bg=T['bg_window'],bd=0,highlightthickness=0)
        self.app=app
        self.version='v'+version
        self.face=tkfont.Font(root=self,family=family(self),size=-round(s*T['small_size']))
        self.title_face=tkfont.Font(root=self,family=family(self),size=-round(s*T['title_size']),weight='bold')
        self.sky=sky()
        self.background=self.create_image(0,0,anchor='nw')
        self.size=None
        self.surfaces=[]
        self.badges={}
        self.pending=None
        self.bind('<Configure>',self.schedule)
        self.bind('<Destroy>',self.dispose)
        self.observers=[]
        self.observe(app.banner)
        self.observe(app.generated_model)
        Tooltip(self,app.banner.get,tag='plan')
        Tooltip(self,app.generated_model.get,tag='model')

    def observe(self,var):
        self.observers.append((var,var.trace_add('write',self.schedule)))

    def dispose(self,_):
        if self.pending:
            self.after_cancel(self.pending)
        for var,token in self.observers:
            var.trace_remove('write',token)

    def schedule(self,*_):
        if self.pending is None:
            self.pending=self.after_idle(self.paint)

    def fit(self,value,width):
        if self.face.measure(value)<=width:
            return value
        lo,hi=0,len(value)
        while lo<hi:
            mid=(lo+hi+1)//2
            if self.face.measure(value[:mid]+'…')<=width:
                lo=mid
            else:
                hi=mid-1
        return value[:lo]+'…'

    def paint(self):
        self.pending=None
        w,h=self.winfo_width(),self.winfo_height()
        if w<30 or h<10:
            return
        s=self.ui_scale
        p=lambda value:round(s*value)
        state=(w,h,self.app.banner.get(),self.app.cfg['enabled'],self.app.generated_model.get(),
               tuple(var.get() for var,_ in self.badges.values()))
        if state==getattr(self,'_last_state',None):
            return
        self._last_state=state
        if self.size!=(w,h):
            self.size=w,h
            self.art=ImageTk.PhotoImage(self.sky.resize((w,h),Image.Resampling.BILINEAR),master=self)
            self.itemconfigure(self.background,image=self.art)
        self.delete('info')
        self.surfaces.clear()
        def pill(x,y,width,height,kind,tag):
            surface=glass_image(self,width,height,kind)
            self.surfaces.append(surface)
            self.create_image(x,y,anchor='nw',image=surface,tags=('info',tag))
        title='微信聊天总结分析助手'
        self.create_text(p(18),p(23),anchor='w',font=self.title_face,text=title,fill=T['text'],tags='info')
        x=p(26)+self.title_face.measure(title)
        vw=self.face.measure(self.version)+p(18)
        pill(x,p(12),vw,p(23),'lens','version')
        self.create_text(x+vw//2,p(23),text=self.version,font=self.face,fill=T['selected_text'],tags='info')
        right=w-p(16)
        # Reserve the actual space needed by the short local badge first.
        # On a narrow display, compact spaces before dropping any quota digits.
        free=right-x-vw-p(26)
        labels={k:var.get() for k,(var,_) in self.badges.items()}
        padding=p(22)
        if sum(map(self.face.measure,labels.values()))+padding*3>free:
            padding=p(14)
            labels={k:v.replace('  ',' ').replace(' · ','·') for k,v in labels.items()}
        for remaining,service in enumerate(('local','pushplus','gemini')):
            _,meter=self.badges[service]
            limit=free//(3-remaining)
            value=self.fit(labels[service],limit-padding)
            width=self.face.measure(value)+padding
            free-=width
            right-=width
            pill(right,p(9),width,p(30),'mint' if service=='local' else 'lens',service)
            self.create_text(right+width//2,p(24 if meter is None else 22),text=value,font=self.face,
                             fill=T['success' if service=='local' else 'text'],tags=('info',service))
            if meter is not None:
                self.create_window(right+width//2,p(33),window=meter,width=max(1,width-p(32)),
                                   height=max(2,p(1.5)),tags=('info',service))
            right-=p(7)
        banner=self.app.banner.get().replace('已保存 ','').replace('  ·  ',' · ')
        mid=round(w*.44)
        self.create_oval(p(20),p(49),p(27),p(56),width=0,
                         fill=T['success' if self.app.cfg['enabled'] else 'muted'],tags=('info','plan'))
        self.create_text(p(33),p(52),anchor='w',text=self.fit(banner,mid-p(45)),
                         font=self.face,fill=T['muted'],tags=('info','plan'))
        self.create_text(w-p(20),p(52),anchor='e',text=self.fit(self.app.generated_model.get(),w-mid-p(26)),
                         font=self.face,fill=T['muted'],tags=('info','model'))


class QuotaMeter(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, bg=T['quota_track'], width=1, height=3, highlightthickness=0, bd=0)
        self.value = 0
        self.target = None
        self.transition = Transition(self)
        self.fill = self.create_rectangle(0, 0, 0, 3, width=0)
        self.bind('<Configure>', lambda _: self.paint())

    def paint(self):
        self.coords(self.fill, 0, 0, self.winfo_width()*self.value, self.winfo_height())

    def set(self, used, limit):
        target = min(1, used/limit) if limit else 0
        if self.target == target:
            return
        self.target = target
        self.itemconfigure(self.fill, fill=T['attention'] if target >= .9 else T['primary'])
        start = self.value

        def draw(fraction):
            self.value = start+(target-start)*fraction
            self.paint()

        self.transition.play(draw)


class PhaseDots(tk.Canvas):
    """Show three milestones without assigning a fake percentage to a task."""

    def __init__(self, parent, percent):
        super().__init__(parent, bg=T['footer'], width=36, height=14, highlightthickness=0)
        self.percent = percent
        self.state = 'idle'
        self.dots = [self.create_oval(2+i*12, 4, 8+i*12, 10, width=0) for i in range(3)]
        self.trace = percent.trace_add('write', self.paint)
        self.bind('<Destroy>', lambda _: percent.trace_remove('write', self.trace))
        self.paint()

    def set_state(self, state):
        self.state = state
        self.paint()

    def paint(self, *_):
        active = {'running': 2 if self.percent.get() > 0 else 1, 'done': 3, 'error': 1}.get(self.state, 0)
        color = {'running': T['progress_running'], 'done': T['progress_done'],
                 'error': T['progress_running']}.get(self.state, T['progress_idle'])
        for index, dot in enumerate(self.dots):
            self.itemconfigure(dot, fill=color if index < active else T['border_input'])


def toggle_focus(app):
    if app.top_bar.winfo_manager():
        app.top_bar.grid_remove()
        app.focus_button.configure(text='退出专注')
    else:
        app.top_bar.grid()
        app.focus_button.configure(text='专注')


def bind_clear_undo(field, variable, control):
    """Keep the last explicitly cleared query, even while the list is rebuilt."""
    last = ''

    def update(*_):
        control.configure(text='撤销' if last and not variable.get() else '清空')

    def clear_or_undo():
        nonlocal last
        value = variable.get()
        if value:
            last = value
            variable.set('')
        elif last:
            restored, last = last, ''
            variable.set(restored)
        field.focus_set()

    variable.trace_add('write', update)
    control.configure(command=clear_or_undo)


def copy_log(app, control):
    text = app.log.get('1.0', 'end-1c')
    if not text.strip():
        return
    app.root.clipboard_clear()
    app.root.clipboard_append(text)
    control.configure(text='✓ 已复制')
    if not hasattr(control, 'copy_reset'):
        control.copy_reset = None
        def cancel(_=None):
            if control.copy_reset:
                app.root.after_cancel(control.copy_reset)
                control.copy_reset = None
        tk.Misc.bind(control, '<Destroy>', cancel, add='+')
    if control.copy_reset:
        app.root.after_cancel(control.copy_reset)
    def reset():
        control.copy_reset = None
        control.configure(text='复制日志')
    control.copy_reset = app.root.after(1400, reset)


def show_commands(app, _=None):
    from macos_dialogs import dialog, reveal

    existing = getattr(app, 'command_window', None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        existing.command_search.focus_set()
        return 'break'
    window = app.command_window = dialog(app.root, '快捷指令', 530, 376, (420, 300))
    window.grid_rowconfigure(2, weight=1)
    label(window, '快捷指令', size='dialog_title_size', bold=True).grid(
        row=0, column=0, sticky='w', padx=16, pady=(14, 8))
    query = tk.StringVar(window)
    search = window.command_search = entry(window, query, placeholder_text='搜索页面、额度、更新、导出目录…')
    search.grid(row=1, column=0, sticky='ew', padx=16, pady=(0, 8))
    card = frame(window, card=True)
    card.grid(row=2, column=0, sticky='nsew', padx=16)
    commands = [(name, lambda page=name: app.tabs.select(page)) for name in app.tabs.pages]
    commands.extend((caption, app.ui_controls[key].invoke) for caption, key in (
        ('任务管理', 'tasks'), ('刷新聊天列表', 'refresh_groups'), ('打开导出目录', 'open_exports'),
        ('检查更新', 'check_updates'), ('额度管理', 'quota'),
        ('图片 / 语音组件', 'optional_components'), ('使用说明', 'help'),
        ('查看运行日志', 'show_log'), ('定时日报设置', 'schedule_times'), ('切换专注模式', 'focus_mode')))
    scale = card._get_widget_scaling()
    listing = tk.Listbox(card, exportselection=False, font=(family(window), -round(14*scale)),
                         bg=T['bg_card'], fg=T['text'], selectbackground=T['selected_bg'],
                         selectforeground=T['selected_text'], relief='flat', highlightthickness=0,
                         activestyle='none', height=6)
    bar = ctk.CTkScrollbar(card, command=listing.yview, width=12)
    bar.pack(side='right', fill='y', padx=(0, 5), pady=5)
    listing.configure(yscrollcommand=bar.set)
    listing.pack(fill='both', expand=True, padx=(8, 4), pady=6)
    matching = []

    def redraw(*_):
        criteria = query.get().strip().casefold()
        matching[:] = [item for item in commands if criteria in item[0].casefold()]
        listing.delete(0, 'end')
        for caption, _callback in matching:
            listing.insert('end', '  '+caption)
        if matching:
            listing.selection_set(0)

    def move(amount):
        if matching:
            selection = listing.curselection()
            index = max(0, min(len(matching)-1, (selection[0] if selection else 0)+amount))
            listing.selection_clear(0, 'end')
            listing.selection_set(index)
            listing.see(index)
        return 'break'

    def activate(_=None):
        selection = listing.curselection()
        if selection and matching:
            callback = matching[selection[0]][1]
            window.destroy()
            callback()
        return 'break'

    footer = frame(window)
    footer.grid(row=3, column=0, sticky='ew', padx=16, pady=10)
    label(footer, '↑ ↓ 选择   Enter 执行   Esc 关闭', size='small_size', muted=True).pack(side='left')
    button(footer, '打开', activate, primary=True, width=70).pack(side='right')
    query.trace_add('write', redraw)
    window.bind('<Escape>', lambda _: window.destroy())
    for widget in (search, listing):
        widget.bind('<Up>', lambda _: move(-1))
        widget.bind('<Down>', lambda _: move(1))
        widget.bind('<Return>', activate)
    listing.bind('<Double-Button-1>', activate)
    redraw()
    reveal(window)
    search.focus_set()
    return 'break'
