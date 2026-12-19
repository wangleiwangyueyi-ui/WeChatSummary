"""Presentation-only design tokens and widgets. No settings or data mutations."""
import sys
import ctypes
from collections import OrderedDict
from PIL import Image, ImageColor, ImageDraw, ImageTk
import tkinter as tk
from tkinter import ttk, font as tkfont
import customtkinter as ctk

MACOS_THEME = {
    'bg_window':'#E2ECFB','bg_card':'#F9FCFF','border_card':'#B4CBE7',
    'bg_input':'#EDF4FC','border_input':'#A4BEDD','primary':'#0560DC',
    'checkbox_border':'#526884',
    'primary_hover':'#0456CC','secondary_hover':'#DCF0FF','text':'#102641',
    'muted':'#405B7B','hint':'#526C8B','success_bg':'#D6FAF0','success':'#006E52',
    'footer':'#EFF6FF','log':'#F8FBFF','white':'#FFFFFF',
    'nav_surface':'#C4D8F4','selected_bg':'#D8EAFF','selected_text':'#074A99',
    'quota_track':'#C6DBF4','focus_surface':'#FAFDFF','disabled':'#637792',
    'fonts':('PingFang SC','Microsoft YaHei UI','SF Pro Text'),
    # CustomTkinter sizes are logical pixels: 20/15/13/12 correspond to about 15/11/10/9 pt.
    'title_size':20,'section_size':15,'body_size':13,'small_size':12,'tiny_size':11,
    'search_size':15,
    'card_radius':17,'button_radius':10,'pill_radius':12,'border_width':1,
    'control_height':30,'top_height':72,'nav_height':42,'footer_height':32,
    'dialog_body_size':14,'dialog_label_size':13,'dialog_title_size':20,
    'dialog_row_height':36,'dialog_control_height':34,
    'progress_running':'#E5484D','progress_done':'#248A3D','progress_idle':'#A1A1AA',
    'attention':'#D70015','attention_soft':'#FF6961',
    'help_wheel_step':72,
}

def apply_window_icon(window):
    if sys.platform != 'win32':
        return
    from app_paths import APP_DIR

    icon = APP_DIR / 'assets' / 'wechat-summary.ico'
    if icon.is_file():
        try:
            window.iconbitmap(str(icon))
        except tk.TclError:
            # The window should still open if a portable copy has a damaged icon.
            pass


def family(root):
    owner=root._root()
    if not hasattr(owner,'_ui_font_family'):
        installed=set(tkfont.families(owner))
        owner._ui_font_family=next((name for name in MACOS_THEME['fonts'] if name in installed),'TkDefaultFont')
    return owner._ui_font_family

def font(size='body_size',bold=False):
    return ctk.CTkFont(family=family(tk._default_root),size=MACOS_THEME[size],weight='bold' if bold else 'normal')

def motion_enabled(widget):
    root = widget._root()
    if not hasattr(root, '_motion_enabled'):
        permitted = ctypes.c_int(1)
        if sys.platform == 'win32':
            ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(permitted), 0)
        root._motion_enabled = bool(permitted.value)
    return root._motion_enabled


def _ramp(width,height,stops):
    """Stretch a short linear colour ramp with native Pillow operations."""
    bar=Image.new('RGB',(1,len(stops)))
    bar.putdata([ImageColor.getrgb(c) for c in stops])
    return bar.resize((width,height),Image.Resampling.BILINEAR)


def _lens(width,height,material,scale):
    """Antialiased optical rim and reflected light. All units below are physical pixels."""
    if material=='tab_hover':
        image=_lens(width,height,'lens',scale)
        image.putalpha(image.getchannel('A').point(lambda i:i//2))
        return image
    if material=='glint':
        # A small radial reflection moves independently of the text and material.
        image=Image.new('RGBA',(width,height),'white')
        alpha=Image.radial_gradient('L').point(lambda i:round(75*(1-i/255)**2))
        image.putalpha(alpha.resize((width,height),Image.Resampling.BILINEAR))
        return image
    n=3 if height<50 else 2
    w,h=width*n,height*n
    u=max(1,round(scale*n))
    h-=u
    radius=min(w,h)//2
    palette={
        'blue':('#328CFF','#0C74F3','#0564E8','#055CDD','#0761E2','#218CFF'),
        'hover_blue':('#6ACBFF','#238FFF','#0069EE','#055CCC','#076CE9','#48BFFF'),
        'press_blue':('#004CBC','#0250CF','#005DD3','#186CEA'),
        'clear':('#FFFFFF','#F9FDFF','#F2F8FF','#E9F1FF','#F9FAFF'),
        'hover':('#FFFFFF','#EBFAFF','#D0E9FF','#C1DAFF','#E9F8FF'),
        'press':('#B5CFEF','#D5EAFF','#E7F4FF'),
        'disabled':('#EFF4FA','#E8EFF8','#EFF5FC'),
        'lens':('#FFFFFF','#FEFFFF','#F0FAFF','#E0F4FF','#FEFFFF'),
        'track':('#B5CAEA','#C6DBF7','#CDE0FA','#DCEAFF'),
        'mint':('#FFFFFF','#E6FFF8','#CBF5EB','#EBFFFA'),
    }
    active=material.endswith('blue')
    edge=('#3679D0' if active else '#78A9E6' if material in ('hover','press') else
          '#CEDCEA' if material=='disabled' else '#B0CAE9')
    # Transparency is confined to the material. Text is rendered separately by Tk.
    layer=Image.new('RGBA',(w,height*n))
    pen=ImageDraw.Draw(layer)
    pen.rounded_rectangle((0,u,w-1,h+u-1),radius,fill=(37,80,142,65 if active else 34))
    pen.rounded_rectangle((0,0,w-1,h-1),radius,fill=edge)
    inset=max(1,round(u*.75))
    mask=Image.new('L',(w,h))
    ImageDraw.Draw(mask).rounded_rectangle((inset,inset,w-1-inset,h-1-inset),max(1,radius-inset),fill=255)
    face=_ramp(w,h,palette[material])
    if material in ('blue','hover_blue','clear','lens','mint','hover'):
        light=ImageDraw.Draw(face,'RGBA')
        # The rim catches a cool reflection on the left, a warmer one on the right.
        if material not in ('mint','blue','hover_blue'):
            depth=min(w//3,h)
            for idx in range(5):
                inset_glow=round(depth*idx/5)
                light.ellipse((-depth,-h,depth-inset_glow,h*2),fill=(128,224,255,9))
                light.ellipse((w-depth+inset_glow,-h,w+depth,h*2),fill=(184,164,255,9))
        for idx in range(4):
            a=inset+idx*u
            if w<=a*2 or h<=a*2:
                break
            light.rounded_rectangle((a,a,w-1-a,h-1-a),max(1,radius-a),
                                    outline=(126,222,255,round(105/(idx+1)**2)),width=u)
        if material in ('lens','mint'):
            face.putalpha(190)
    layer.paste(face,(0,0),mask)
    if material not in ('track','disabled','press','press_blue') and radius>=2*inset:
        highlight='#ACE4FF' if active else '#FFFFFF'
        pen.rounded_rectangle((inset,inset,w-1-inset,h-1-inset),max(1,radius-inset),
                              outline=highlight,width=max(1,round(.65*u)))
        pen.line((radius,inset,w-radius,inset),fill='#F3FCFF',width=u)
        for left,start in ((0,135),(w-2*radius,270)):
            pen.arc((left+2*inset,2*inset,left+2*radius-2*inset,h-2*inset),
                    start,start+45,fill=highlight,width=u)
    return layer.resize((width,height),Image.Resampling.LANCZOS)


def glass_image(widget,w,h,material):
    # Per interpreter: PhotoImages cannot be reused across independent Tk roots.
    # Bound the cache by area as well as count, including after a DPI change.
    root=widget._root()
    scale=round(ctk.ScalingTracker.get_widget_scaling(widget),2)
    key=(w,h,material,scale)
    if not hasattr(root,'_lens_cache'):
        root._lens_cache=OrderedDict()
        root._lens_pixels=0
    cache=root._lens_cache
    if key not in cache:
        image=ImageTk.PhotoImage(_lens(w,h,material,scale),master=root)
        cache[key]=image
        root._lens_pixels+=w*h
        while len(cache)>1 and (len(cache)>96 or root._lens_pixels>2400000):
            (a,b,_,_),_=cache.popitem(last=False)
            root._lens_pixels-=a*b
    cache.move_to_end(key)
    return cache[key]


class GlassButton(ctk.CTkButton):
    """Keep CTk sizing, invocation and bindings, paint the face on its existing canvas."""
    def __init__(self,parent,**options):
        self._pressed=False
        self._caption_trace=None
        self._face_id=None
        super().__init__(parent,**options)
        self._canvas.bind('<ButtonPress-1>',self._press,add='+')
        if motion_enabled(self):
            self._canvas.bind('<Motion>',self._reflect,add='+')
        if self._textvariable is not None:
            self._caption_trace=self._textvariable.trace_add('write',self._paint)

    def destroy(self):
        if self._caption_trace:
            self._textvariable.trace_remove('write',self._caption_trace)
            self._caption_trace=None
        super().destroy()

    def _draw(self,no_color_updates=False):
        super()._draw(no_color_updates)
        self._paint()

    def configure(self,require_redraw=False,**kwargs):
        if 'textvariable' in kwargs and self._caption_trace:
            self._textvariable.trace_remove('write',self._caption_trace)
            self._caption_trace=None
        super().configure(require_redraw=require_redraw,**kwargs)
        if 'textvariable' in kwargs and self._textvariable is not None:
            self._caption_trace=self._textvariable.trace_add('write',self._paint)
        if {'text','font','textvariable'} & kwargs.keys():
            self._paint()

    def _paint(self,*_):
        if self._text_label is None:
            return
        w=round(self._apply_widget_scaling(self._current_width))
        h=round(self._apply_widget_scaling(self._current_height))
        if min(w,h)<max(10,6*self._get_widget_scaling()):
            return
        blue=self._fg_color==MACOS_THEME['primary']
        if self._state=='disabled':
            style='disabled'
        elif self._pressed:
            style='press_blue' if blue else 'press'
        elif self._mouse_inside and self._hover:
            style='hover_blue' if blue else 'hover'
        else:
            style='blue' if blue else 'clear'
        surface=self._canvas
        if self._face_id is None:
            # Native label still measures the caption and tracks the text variable.
            # The visible glyphs share one surface with the gradient, without a solid patch.
            self._face_id=surface.create_image(0,0,anchor='nw')
            self._glint_id=surface.create_image(0,0,state='hidden')
            self._caption_id=surface.create_text(0,0,anchor='center')
            tk.Misc.tkraise(surface)
        surface.itemconfigure('inner_parts',state='hidden')
        surface.itemconfigure('border_parts',state='hidden')
        face=glass_image(self,w,h,style)
        if getattr(self,'_face',None) is not face:
            surface.itemconfigure(self._face_id,image=face)
            self._face=face
        if getattr(self,'_glint',None) is not None:
            surface.itemconfigure(self._glint_id,state='hidden')
            self._glint=None
        self._glint_size=(w,h)
        text=self._textvariable.get() if self._textvariable is not None else self._text
        surface.itemconfigure(self._caption_id,text=text,font=self._text_label.cget('font'),
                              fill=self._text_label.cget('fg'))
        surface.coords(self._caption_id,w//2,h//2+int(self._pressed))

    def _reflect(self,event):
        if not self._hover or not self._mouse_inside or self._state=='disabled' or self._pressed:
            return
        if self._face_id is None:
            return
        w,h=self._glint_size
        span=min(w,h)
        if getattr(self,'_glint',None) is None:
            self._glint=glass_image(self,span,span,'glint')
            self._canvas.itemconfigure(self._glint_id,state='normal',image=self._glint)
        # Tk moves a cached sprite. No image processing, timers or list redraws.
        x=max(span//2,min(event.x,w-span//2))
        self._canvas.coords(self._glint_id,x,h//2)

    def _press(self,event):
        if self._state!='disabled':
            self._pressed=True
            self._paint()

    def _on_enter(self,event=None):
        super()._on_enter(event)
        self._paint()

    def _on_leave(self,event=None):
        self._pressed=False
        super()._on_leave(event)
        self._paint()

    def _on_release(self,event=None):
        self._pressed=False
        super()._on_release(event)


class GlassPanel(ctk.CTkFrame):
    """A thin reflected edge. No large bitmaps, shadow filters or per-frame redraws."""
    def _draw(self,no_color_updates=False):
        super()._draw(no_color_updates)
        surface=self._canvas
        w,h=round(self._apply_widget_scaling(self._current_width)),round(self._apply_widget_scaling(self._current_height))
        if getattr(self,'_rim_size',None)==(w,h):
            return
        self._rim_size=w,h
        surface.delete('rim')
        unit=max(1,round(self._get_widget_scaling()))
        r=min(round(self._apply_widget_scaling(self._corner_radius)),w//2,h//2)
        if r<4*unit:
            return
        # Keep the tint within the margin, away from text and list rows.
        # Constant drawing cost whatever the size of the panel.
        for i,(lit,shaded) in enumerate((
                ('#FFFFFF','#D4E3F7'),('#E4F6FF','#E6EFFD'),('#EBF7FF','#EDF4FF'),
                ('#F1F9FF','#F2F7FF'),('#F6FBFF','#F6FAFF')),1):
            d=round((i+.5)*self._get_widget_scaling())
            if 2*d>=min(w,h):
                break
            # Cubic control points track the quarter-circle of the native corner.
            c=r-.552285*(r-d)
            path=[(d,h-r),(d,h-r),(d,r),(d,r),(d,c),(c,d),(r,d),(r,d),(w-r,d),(w-r,d)]
            surface.create_line(*path,smooth='raw',width=unit,fill=lit,tags='rim')
            surface.create_line(*[(w-x,h-y) for x,y in path],smooth='raw',
                                width=unit,fill=shaded,tags='rim')


def frame(parent,card=False,**kwargs):
    opts=dict(fg_color=MACOS_THEME['bg_card'] if card else 'transparent',
              corner_radius=MACOS_THEME['card_radius'] if card else 0,
              border_width=MACOS_THEME['border_width'] if card else 0,
              border_color=MACOS_THEME['border_card'])
    opts.update(kwargs)
    return (GlassPanel if card else ctk.CTkFrame)(parent,**opts)

def label(parent,text='',size='body_size',muted=False,bold=False,**kwargs):
    opts=dict(text=text,font=font(size,bold),text_color=MACOS_THEME['muted'] if muted else MACOS_THEME['text'],height=20,anchor='w')
    opts.update(kwargs)
    return ctk.CTkLabel(parent,**opts)

def button(parent,text,command,primary=False,width=90,**kwargs):
    opts=dict(text=text,command=command,width=width,height=MACOS_THEME['control_height'],
        font=font(),corner_radius=MACOS_THEME['button_radius'],
        fg_color=MACOS_THEME['primary'] if primary else MACOS_THEME['bg_input'],
        hover_color=MACOS_THEME['primary_hover'] if primary else MACOS_THEME['secondary_hover'],
        text_color=MACOS_THEME['white'] if primary else MACOS_THEME['text'],
        text_color_disabled=MACOS_THEME['disabled'],
        border_width=0 if primary else MACOS_THEME['border_width'],border_color=MACOS_THEME['border_input'])
    opts.update(kwargs)
    constructor=ctk.CTkButton if opts['fg_color']=='transparent' or opts.get('image') else GlassButton
    return constructor(parent,**opts)

def entry(parent,var,width=140,**kwargs):
    opts=dict(textvariable=var,width=width,height=MACOS_THEME['control_height'],font=font(),
        fg_color=MACOS_THEME['bg_input'],text_color=MACOS_THEME['text'],
        placeholder_text_color=MACOS_THEME['hint'],border_color=MACOS_THEME['border_input'],
        border_width=MACOS_THEME['border_width'],corner_radius=MACOS_THEME['button_radius'])
    opts.update(kwargs)
    widget=ctk.CTkEntry(parent,**opts)
    widget.bind('<FocusIn>',lambda _:widget.configure(border_color=MACOS_THEME['primary'],
        fg_color=MACOS_THEME['focus_surface']),add='+')
    widget.bind('<FocusOut>',lambda _:widget.configure(border_color=opts['border_color'],
        fg_color=opts['fg_color']),add='+')
    return widget


def search_entry(parent, var, **kwargs):
    from ime_font import set_chinese_composition_font

    face = font('search_size')
    field = entry(parent, var, font=face, **kwargs)
    set_chinese_composition_font(field._entry, face.cget('family'),
                                 lambda: face.cget('size') * field._get_widget_scaling())
    return field

def native_styles(root,scale=1):
    """Match the high-volume native list and combobox to the CTk shell."""
    t=MACOS_THEME
    style=ttk.Style(root)
    style.theme_use('clam')
    face=(family(root),-round(t['body_size']*scale))
    style.configure('.',font=face,background=t['bg_window'],foreground=t['text'])
    style.configure('Card.TFrame',background=t['bg_card'])
    style.configure('Group.TCheckbutton',background=t['bg_card'],foreground=t['text'],padding=(8,4),font=face)
    style.configure('Group.TCheckbutton',indicatorsize=round(15*scale),
                    upperbordercolor=t['checkbox_border'],lowerbordercolor=t['checkbox_border'],
                    indicatorforeground=t['white'],indicatormargin=round(5*scale))
    style.map('Group.TCheckbutton',background=[('active',t['bg_window'])],indicatorbackground=[('selected',t['primary']),('!selected',t['white'])])
    # The clam theme draws a cross. Supply a crisp tick while keeping native rows fast.
    size=max(16,round(18*scale))
    icons=[]
    for selected in (False,True):
        bitmap=Image.new('RGBA',(size*3,size*3),(0,0,0,0))
        pen=ImageDraw.Draw(bitmap)
        pen.rounded_rectangle((1,1,size*3-2,size*3-2),radius=round(size*.65),
            fill=t['primary'] if selected else t['white'],
            outline=t['primary'] if selected else t['checkbox_border'],width=max(6,round(6*scale)))
        if selected:
            side=3*size
            mask=bitmap.getchannel('A')
            bitmap=_ramp(side,side,('#4CADFF','#0D70F3','#0459D2','#1885FA')).convert('RGBA')
            bitmap.putalpha(mask)
            pen=ImageDraw.Draw(bitmap)
            pen.rounded_rectangle((3,3,side-4,side-4),radius=round(size*.55),outline='#74C7FF',width=max(2,round(scale*1.5)))
            pen.line([(size*.62,size*1.5),(size*1.25,size*2.1),(size*2.35,size*.8)],
                     fill=t['white'],width=max(5,round(size*.30)),joint='curve')
        icons.append(ImageTk.PhotoImage(bitmap.resize((size,size),Image.Resampling.LANCZOS),master=root))
    if not hasattr(root,'_group_check_icons'):
        root._group_check_icons=icons
    else:
        icons=root._group_check_icons
    if 'Group.indicator' not in style.element_names():
        style.element_create('Group.indicator','image',icons[0],('selected',icons[1]),border=0,sticky='')
    style.layout('Group.TCheckbutton',[('Checkbutton.padding',{'sticky':'nswe','children':[
        ('Group.indicator',{'side':'left','sticky':''}),('Checkbutton.focus',{'side':'left','sticky':'w','children':[
            ('Checkbutton.label',{'sticky':'nswe'})]})]})])
    style.configure('Card.TLabel',background=t['bg_card'],foreground=t['muted'],font=face)
    style.configure('TCombobox',fieldbackground=t['bg_input'],background=t['bg_card'],
                    bordercolor=t['border_input'],lightcolor=t['white'],darkcolor=t['border_input'],
                    arrowcolor=t['selected_text'],arrowsize=round(12*scale),padding=round(4*scale))
    style.map('TCombobox',fieldbackground=[('readonly',t['bg_input'])],
              foreground=[('readonly',t['text'])],selectforeground=[('readonly',t['text'])],
              selectbackground=[('readonly',t['bg_input'])])
    style.configure('Mac.TCombobox',fieldbackground=t['bg_input'],background=t['bg_input'],
                    bordercolor=t['border_input'],arrowcolor=t['muted'],padding=round(5*scale),font=face)
    style.map('Mac.TCombobox',fieldbackground=[('readonly',t['bg_input'])],foreground=[('readonly',t['text'])],selectbackground=[('readonly',t['bg_input'])],selectforeground=[('readonly',t['text'])])
    root.option_add('*TCombobox*Listbox.font',face)
    root.option_add('*TCombobox*Listbox.background',t['white'])
    root.option_add('*TCombobox*Listbox.selectBackground',t['primary'])
    style.configure('Treeview.Heading',font=(family(root),-round(t['body_size']*scale),'bold'),
                    foreground=t['selected_text'],background=t['selected_bg'],relief='flat',padding=round(4*scale))
    style.configure('Vertical.TScrollbar',background=t['border_input'],troughcolor=t['bg_window'],
                    bordercolor=t['bg_window'],lightcolor=t['border_input'],darkcolor=t['border_input'],
                    arrowcolor=t['text'],gripcount=0,arrowsize=max(10,round(11*scale)))
    style.map('Vertical.TScrollbar',background=[('active',t['hint'])])
    style.configure('Treeview',foreground=t['text'],background=t['bg_card'],fieldbackground=t['bg_card'],
                    bordercolor=t['border_input'],lightcolor=t['bg_card'],darkcolor=t['bg_card'],rowheight=round(29*scale))
    style.map('Treeview',background=[('selected',t['primary'])],foreground=[('selected',t['white'])])

class PercentProgress(ctk.CTkProgressBar):
    """Keep the existing 0..100 DoubleVar and start(interval)/stop contract."""
    def __init__(self,parent,variable,**kwargs):
        self.percent_variable=variable
        self.fraction=tk.DoubleVar(parent,value=variable.get()/100)
        super().__init__(parent,variable=self.fraction,**kwargs)
        self.trace=variable.trace_add('write',lambda *_:self.fraction.set(variable.get()/100))

    def start(self,interval=None):
        super().start()

    def set_state(self,state):
        self.configure(progress_color=MACOS_THEME['progress_done' if state=='done' else 'progress_running' if state in ('running','error') else 'progress_idle'])
        if hasattr(self,'milestones'):
            self.milestones.set_state(state)

    def destroy(self):
        self.percent_variable.trace_remove('write',self.trace)
        super().destroy()

class Tooltip:
    def __init__(self,widget,text,tag=None):
        self.widget,self.text,self.window,self.job=widget,text,None,None
        if tag is None:
            widget.bind('<Enter>',self.schedule,add='+')
            widget.bind('<Leave>',self.hide,add='+')
        else:
            widget.tag_bind(tag,'<Enter>',self.schedule,add='+')
            widget.tag_bind(tag,'<Leave>',self.hide,add='+')
        widget.bind('<ButtonPress>',self.hide,add='+')
        widget.bind('<Destroy>',self.hide,add='+')

    def schedule(self,_=None):
        self.hide()
        self.job=self.widget.after(600,self.show)

    def show(self):
        self.job=None
        if not self.widget.winfo_exists(): return
        self.window=tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        self.window.attributes('-topmost',True)
        self.window.geometry(f'+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty()+self.widget.winfo_height()+4}')
        text=self.text() if callable(self.text) else self.text
        scale = self.widget.winfo_toplevel()._get_window_scaling()
        tk.Label(self.window,text=text,background=MACOS_THEME['bg_card'],foreground=MACOS_THEME['text'],
            font=(family(self.widget),-round(14*scale)),padx=round(12*scale),pady=round(8*scale),
            justify='left',wraplength=round(420*scale),relief='solid',borderwidth=1).pack()
        self.window.update_idletasks()
        from macos_dialogs import work_area
        left, top, right, bottom = work_area(self.widget.winfo_toplevel())
        x = max(left, min(self.widget.winfo_rootx(), right-self.window.winfo_width()))
        y = self.widget.winfo_rooty()+self.widget.winfo_height()+4
        if y+self.window.winfo_height() > bottom:
            y = max(top, self.widget.winfo_rooty()-self.window.winfo_height()-4)
        self.window.geometry(f'{x:+d}{y:+d}')

    def hide(self,_=None):
        if self.job is not None:
            self.widget.after_cancel(self.job)
            self.job=None
        if self.window is not None:
            self.window.destroy()
            self.window=None

def fitted_label(parent,var,width=100,transform=None,**kwargs):
    """Ellipsize display only; the source StringVar remains complete."""
    display=tk.StringVar(parent)
    widget=label(parent,textvariable=display,width=width,**kwargs)
    def refresh(_=None,*args):
        value=var.get()
        if transform: value=transform(value)
        room=max(10,widget.winfo_width()-8)
        measure=tkfont.Font(font=widget._label.cget('font')).measure
        if measure(value)>room:
            while value and measure(value+'…')>room: value=value[:-1]
            value+='…'
        display.set(value)
    token=var.trace_add('write',refresh)
    widget.bind('<Configure>',refresh,add='+')
    removed=False
    def cleanup(_=None):
        nonlocal removed
        if not removed:
            removed=True
            var.trace_remove('write',token)
    widget.bind('<Destroy>',cleanup,add='+')
    Tooltip(widget,var.get)
    refresh()
    return widget
