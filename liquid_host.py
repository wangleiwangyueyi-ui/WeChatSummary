"""Edge WebView2 desktop host, system tray, and single-instance wakeup for Liquid Glass UI."""

from __future__ import annotations

import ctypes
import sys
import threading
from pathlib import Path

from app_info import APP_NAME
from liquid_backend import APP_DIR, DATA_DIR, LiquidBackend, LiquidHTTPServer, safe_error
from version import VERSION


def _build_tray_image():
    from PIL import Image, ImageDraw

    for candidate in ('wechat-summary.png', 'wechat-summary.ico'):
        icon_path = APP_DIR / 'assets' / candidate
        if icon_path.is_file():
            try:
                with Image.open(icon_path) as source:
                    return source.convert('RGBA')
            except OSError:
                continue
    picture = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    draw.rounded_rectangle((4, 5, 60, 53), radius=14, fill='#0a6cff')
    draw.polygon([(15, 48), (14, 61), (30, 50)], fill='#0a6cff')
    for y in (19, 29, 39):
        draw.rounded_rectangle((17, y, 47, y + 4), radius=2, fill='white')
    return picture


def can_use_liquid_ui() -> bool:
    if '--classic-ui' in sys.argv:
        return False
    if not (APP_DIR / 'ui_dist' / 'index.html').is_file():
        return False
    try:
        import webview  # noqa: F401

        return True
    except Exception:
        return False


def _apply_win32_window_icons(window, ico_file: Path, keep_handles: list[int]) -> None:
    """Apply High-DPI transparent small (titlebar) and big (taskbar/Alt-Tab) icons via Win32 WM_SETICON."""
    if not ico_file.is_file():
        return
    try:
        native = getattr(window, 'native', None)
        if native is None:
            return
        hwnd = int(native.Handle.ToInt64())
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_void_p,
        ]
        sm_cxsm = max(16, int(user32.GetSystemMetrics(49) or 20))
        h_small = user32.LoadImageW(None, str(ico_file), 1, sm_cxsm, sm_cxsm, 0x0010)
        h_big = user32.LoadImageW(None, str(ico_file), 1, 64, 64, 0x0010)
        if h_small:
            keep_handles.append(h_small)
            user32.SendMessageW(hwnd, 0x0080, 0, h_small)
        if h_big:
            keep_handles.append(h_big)
            user32.SendMessageW(hwnd, 0x0080, 1, h_big)
    except Exception:
        pass


def run_desktop(show_event=None) -> None:
    import webview

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            'Boyce.WeChatSummary.LiquidGlass.1.3.2'
        )
    except Exception:
        pass

    start_hidden = '--background' in sys.argv
    backend = LiquidBackend()
    backend.window_visible = not start_hidden

    server = LiquidHTTPServer(backend)
    base_url = server.start()

    window = webview.create_window(
        title=APP_NAME,
        url=base_url,
        width=1140,
        height=760,
        min_size=(880, 580),
        hidden=start_hidden,
        background_color='#F3F4F7',
        text_select=True,
    )

    tray_ref: dict[str, object | None] = {'icon': None}

    def safe_show():
        try:
            window.show()
            window.restore()
        except Exception:
            pass

    def safe_hide():
        try:
            window.hide()
        except Exception:
            pass

    def safe_destroy():
        icon = tray_ref.get('icon')
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass
            tray_ref['icon'] = None
        server.stop()
        try:
            window.destroy()
        except Exception:
            pass

    folder_mode = getattr(getattr(webview, 'FileDialog', None), 'FOLDER', None)
    if folder_mode is None:
        folder_mode = getattr(webview, 'FOLDER_DIALOG', 20)
    open_mode = getattr(getattr(webview, 'FileDialog', None), 'OPEN', None)
    if open_mode is None:
        open_mode = getattr(webview, 'OPEN_DIALOG', 10)

    def pick_folder(title: str, initial: str = '') -> str:
        start_dir = initial if initial and Path(initial).is_dir() else str(APP_DIR)
        result = window.create_file_dialog(folder_mode, directory=start_dir)
        if not result:
            return ''
        if isinstance(result, (list, tuple)):
            return str(result[0]) if result else ''
        return str(result)

    def pick_file(title: str, filetypes: list[tuple[str, str]]) -> str:
        ft = tuple(f'{desc} ({pat})' for desc, pat in filetypes) if filetypes else ()
        result = window.create_file_dialog(
            open_mode,
            directory=str(APP_DIR),
            allow_multiple=False,
            file_types=ft,
        )
        if not result:
            return ''
        if isinstance(result, (list, tuple)):
            return str(result[0]) if result else ''
        return str(result)

    backend.hooks.update(
        show_window=safe_show,
        hide_window=safe_hide,
        request_exit=safe_destroy,
        pick_folder=pick_folder,
        pick_file=pick_file,
    )

    def on_closing():
        if backend.closing:
            return True
        if tray_ref.get('icon') is not None:
            backend.window_visible = False
            threading.Timer(0.02, safe_hide).start()
            return False
        res = backend.request_exit()
        if not res.get('ok'):
            backend.toast('正在取消任务', res.get('message', ''), 'info')
            return False
        return True

    window.events.closing += on_closing
    icon_handles: list[int] = []
    ico_file = APP_DIR / 'assets' / 'wechat-summary.ico'
    window.events.shown += lambda: _apply_win32_window_icons(window, ico_file, icon_handles)

    # Start system tray icon
    try:
        import pystray

        picture = _build_tray_image()

        def on_tray_show(icon, item):
            backend.show_window()

        def on_tray_tasks(icon, item):
            backend.show_window()
            backend.emit('open_tasks', {})

        def on_tray_toggle(icon, item):
            res = backend.toggle_schedule()
            if not res.get('ok'):
                backend.show_window()
                backend.toast('无法切换自动运行', res.get('message', ''), 'error')

        def on_tray_exit(icon, item):
            res = backend.request_exit()
            if not res.get('ok'):
                backend.show_window()
                backend.toast('正在取消任务', res.get('message', ''), 'info')

        menu = pystray.Menu(
            pystray.MenuItem('打开主界面', on_tray_show, default=True),
            pystray.MenuItem('任务管理', on_tray_tasks),
            pystray.MenuItem(
                lambda item: '暂停自动运行' if backend.cfg.get('enabled') else '恢复自动运行',
                on_tray_toggle,
            ),
            pystray.MenuItem('退出软件', on_tray_exit),
        )
        tray = pystray.Icon('WeChatSummary', picture, APP_NAME, menu)
        tray.run_detached()
        tray_ref['icon'] = tray
    except Exception as exc:
        tray_ref['icon'] = None
        backend.write_log('系统托盘初始化失败：' + safe_error(exc, backend.secrets))
        if start_hidden:
            backend.window_visible = True

    # Watch Win32 single-instance wakeup event
    if show_event:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.WaitForSingleObject.restype = ctypes.c_ulong

        def watch_show_event():
            while not backend.closing:
                rc = kernel.WaitForSingleObject(show_event, 300)
                if rc == 0 and not backend.closing:
                    backend.show_window()

        threading.Thread(target=watch_show_event, daemon=True).start()

    def on_started():
        if start_hidden and tray_ref.get('icon') is None:
            safe_show()
        if backend.secrets.get('db_keys'):
            backend.refresh_chats_async()

    storage_dir = DATA_DIR / 'webview_cache'
    storage_dir.mkdir(parents=True, exist_ok=True)

    try:
        webview.start(
            func=on_started,
            gui='edgechromium',
            private_mode=False,
            storage_path=str(storage_dir),
            icon=str(ico_file) if ico_file.is_file() else None,
        )
    finally:
        backend.closing = True
        safe_destroy()
