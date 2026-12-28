"""Win32 原生绑定。仅 Windows 后端会导入本模块。"""
import ctypes as c
import time
from ctypes import wintypes as w

from .base import ControlError

user = c.WinDLL("user32", use_last_error=True)
ENUM = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


class Mouse(c.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD),
                ("flags", w.DWORD), ("time", w.DWORD), ("extra", w.WPARAM)]


class Keyboard(c.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", w.WPARAM)]


class Payload(c.Union):
    _fields_ = [("mouse", Mouse), ("key", Keyboard)]


class Input(c.Structure):
    _fields_ = [("type", w.DWORD), ("payload", Payload)]


def _bind(name, result, *args):
    func = getattr(user, name)
    func.restype, func.argtypes = result, args
    return func


_bind("EnumWindows", w.BOOL, ENUM, w.LPARAM)
_bind("GetWindowTextW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
_bind("GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
_bind("IsWindowVisible", w.BOOL, w.HWND)
_bind("IsWindowEnabled", w.BOOL, w.HWND)
_bind("IsIconic", w.BOOL, w.HWND)
_bind("IsWindow", w.BOOL, w.HWND)
_bind("SetForegroundWindow", w.BOOL, w.HWND)
_bind("GetForegroundWindow", w.HWND)
_bind("GetWindow", w.HWND, w.HWND, w.UINT)
_bind("GetClientRect", w.BOOL, w.HWND, c.POINTER(w.RECT))
_bind("ClientToScreen", w.BOOL, w.HWND, c.POINTER(w.POINT))
_bind("ScreenToClient", w.BOOL, w.HWND, c.POINTER(w.POINT))
_bind("WindowFromPoint", w.HWND, w.POINT)
_bind("GetAncestor", w.HWND, w.HWND, w.UINT)
_bind("GetCursorPos", w.BOOL, c.POINTER(w.POINT))
_bind("SetCursorPos", w.BOOL, c.c_int, c.c_int)
_bind("GetAsyncKeyState", w.SHORT, c.c_int)
_bind("SendInput", w.UINT, w.UINT, c.POINTER(Input), c.c_int)
_bind("PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_bind("MapVirtualKeyW", w.UINT, w.UINT, w.UINT)
_bind("SetThreadDpiAwarenessContext", w.HANDLE, w.HANDLE)
_bind("GetSystemMetrics", c.c_int, c.c_int)

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_ACTIVATE = 0x0006
WA_ACTIVE = 1
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MAPVK_VK_TO_VSC = 0
GW_HWNDNEXT = 2
GW_CHILD = 5
GA_ROOT = 2


def physical_pixels():
    # PER_MONITOR_AWARE_V2，客户区和桌面截图使用相同的物理像素。
    if not user.SetThreadDpiAwarenessContext(-4):
        raise ControlError("无法切换到物理像素坐标")


def identity(hwnd):
    text, pid = c.create_unicode_buffer(1024), w.DWORD()
    user.GetWindowTextW(hwnd, text, len(text))
    user.GetWindowThreadProcessId(hwnd, c.byref(pid))
    return text.value, pid.value


def windows():
    rows = []

    @ENUM
    def visit(hwnd, _):
        if user.IsWindowVisible(hwnd):
            title, pid = identity(hwnd)
            if title and pid:
                rows.append((hwnd, title, pid))
        return True

    if not user.EnumWindows(visit, 0):
        raise ControlError("无法枚举桌面窗口")
    return rows


def bounds(hwnd):
    rect, origin = w.RECT(), w.POINT()
    if not user.GetClientRect(hwnd, c.byref(rect)) or not user.ClientToScreen(hwnd, c.byref(origin)):
        raise ControlError("无法读取窗口客户区")
    if rect.right <= 0 or rect.bottom <= 0:
        raise ControlError("窗口客户区为空")
    return origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom


def client_to_screen(hwnd, x, y):
    """把窗口客户区坐标转换为物理屏幕坐标。"""
    x, y = _checked_int(x, "x"), _checked_int(y, "y")
    if not hwnd or not user.IsWindow(hwnd):
        raise ControlError("目标窗口已失效")
    point = w.POINT(x, y)
    if not user.ClientToScreen(hwnd, c.byref(point)):
        raise ControlError("无法把客户区坐标转换为屏幕坐标")
    return point.x, point.y


def screen_to_client(hwnd, screen_x, screen_y):
    """把物理屏幕坐标转换为窗口客户区坐标。"""
    screen_x, screen_y = _checked_int(screen_x, "screen_x"), _checked_int(screen_y, "screen_y")
    if not hwnd or not user.IsWindow(hwnd):
        raise ControlError("目标窗口已失效")
    point = w.POINT(screen_x, screen_y)
    if not user.ScreenToClient(hwnd, c.byref(point)):
        raise ControlError("无法把屏幕坐标转换为客户区坐标")
    return point.x, point.y


def _window_pid(hwnd):
    pid = w.DWORD()
    if not user.GetWindowThreadProcessId(hwnd, c.byref(pid)):
        return 0
    return pid.value


def _root_hwnd(hwnd):
    if not hwnd or not user.IsWindow(hwnd):
        return None
    root = user.GetAncestor(hwnd, GA_ROOT)
    return root if root == hwnd else None


def _direct_children(parent, root, root_pid, seen):
    child = user.GetWindow(parent, GW_CHILD)
    while child and child not in seen:
        seen.add(child)
        if (user.IsWindow(child)
                and user.GetAncestor(child, GA_ROOT) == root
                and _window_pid(child) == root_pid):
            yield child
        child = user.GetWindow(child, GW_HWNDNEXT)


def child_windows(hwnd):
    """深度优先枚举顶层窗口的可见且启用子窗口。"""
    root = _root_hwnd(hwnd)
    if root is None or not user.IsWindowVisible(root):
        return []
    root_pid = _window_pid(root)
    if not root_pid:
        return []
    seen, rows = {root}, []

    def visit(parent):
        for child in _direct_children(parent, root, root_pid, seen):
            if user.IsWindowVisible(child) and user.IsWindowEnabled(child):
                rows.append(child)
                visit(child)

    visit(root)
    return rows


def _client_contains(hwnd, screen_x, screen_y):
    rect, point = w.RECT(), w.POINT(screen_x, screen_y)
    if not user.GetClientRect(hwnd, c.byref(rect)) or rect.right <= 0 or rect.bottom <= 0:
        return False
    if not user.ScreenToClient(hwnd, c.byref(point)):
        return False
    return 0 <= point.x < rect.right and 0 <= point.y < rect.bottom


def child_at_point(hwnd, screen_x, screen_y):
    """返回屏幕点命中的最深可见且启用子窗口；无命中时返回 None。"""
    screen_x, screen_y = _checked_int(screen_x, "screen_x"), _checked_int(screen_y, "screen_y")
    root = _root_hwnd(hwnd)
    if root is None or not user.IsWindowVisible(root):
        return None
    root_pid = _window_pid(root)
    if not root_pid or not _client_contains(root, screen_x, screen_y):
        return None
    seen = {root}
    deepest = [None, 0]

    def visit(parent, depth):
        for child in _direct_children(parent, root, root_pid, seen):
            if not user.IsWindowVisible(child) or not user.IsWindowEnabled(child):
                continue
            if _client_contains(child, screen_x, screen_y):
                if depth > deepest[1]:
                    deepest[:] = [child, depth]
                visit(child, depth + 1)

    visit(root, 1)
    return deepest[0]


def post_target_valid(root, target):
    """核验窗口消息目标仍是原顶层窗口内可见且启用的窗口。"""
    root_hwnd = _root_hwnd(root)
    if root_hwnd is None or not user.IsWindowVisible(root_hwnd):
        return False
    if target == root_hwnd:
        return True
    if (not target or not user.IsWindow(target)
            or not user.IsWindowVisible(target)
            or not user.IsWindowEnabled(target)
            or user.GetAncestor(target, GA_ROOT) != root_hwnd):
        return False
    root_pid = _window_pid(root_hwnd)
    return bool(root_pid) and _window_pid(target) == root_pid


def move(hwnd, x, y):
    # 即使窗口仍在前台，目标点也可能被悬浮窗遮挡。
    hit = user.WindowFromPoint(w.POINT(x, y))
    if not hit or user.GetAncestor(hit, 2) != hwnd:  # GA_ROOT
        raise ControlError("目标点被遮挡或在屏幕外")
    pos = w.POINT()
    if not user.SetCursorPos(x, y) or not user.GetCursorPos(c.byref(pos)) or (pos.x, pos.y) != (x, y):
        raise ControlError("无法定位鼠标")


def send(*, mouse=0, vk=0, up=False):
    if mouse:
        event = Input(0, Payload(mouse=Mouse(flags=mouse)))
    else:
        flags = (2 if up else 0) | (1 if 0x25 <= vk <= 0x28 else 0)
        event = Input(1, Payload(key=Keyboard(vk=vk, flags=flags)))
    if user.SendInput(1, c.byref(event), c.sizeof(event)) != 1:
        raise ControlError("Windows 拒绝发送输入，请检查窗口权限")


def absolute_mouse_coordinates(x, y, left, top, width, height):
    """把物理屏幕坐标换算为 SendInput 的 0..65535 虚拟桌面坐标。"""
    if not all(type(value) is int for value in (x, y, left, top, width, height)):
        raise ValueError("屏幕坐标和桌面边界必须是整数")
    if width <= 1 or height <= 1:
        raise ControlError("虚拟桌面尺寸无效")
    if not (left <= x < left + width and top <= y < top + height):
        raise ControlError("目标坐标不在虚拟桌面内")
    return (
        round((x - left) * 65535 / (width - 1)),
        round((y - top) * 65535 / (height - 1)),
    )


def _checked_int(value, name):
    if type(value) is not int:
        raise ValueError(f"{name} 必须是整数")
    return value


def message_point(x, y):
    """把客户区坐标打包为鼠标消息 lParam（低 16 位 x，高 16 位 y）。"""
    x, y = _checked_int(x, "x"), _checked_int(y, "y")
    if not 0 <= x <= 0xFFFF or not 0 <= y <= 0xFFFF:
        raise ValueError("客户区坐标超出消息坐标范围")
    return (y << 16) | x


def message_point_from_lparam(lparam):
    """读取鼠标消息 lParam 的客户区坐标，保留高位符号语义。"""
    lparam = _checked_int(lparam, "lParam")
    x, y = lparam & 0xFFFF, (lparam >> 16) & 0xFFFF
    return x - 0x10000 if x & 0x8000 else x, y - 0x10000 if y & 0x8000 else y


def key_lparam(vk, *, up=False):
    """按 ok-script/Windows 键盘消息格式生成 lParam。"""
    vk = _checked_int(vk, "vk")
    if not 0 < vk <= 0xFFFF:
        raise ValueError("虚拟键码超出范围")
    scan = user.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    if not scan:
        raise ControlError(f"无法读取按键 {vk:#x} 的扫描码")
    value = (scan << 16) | 1
    if up:
        value |= (1 << 30) | (1 << 31)
    return value


def _post(hwnd, message, wparam, lparam):
    if not user.PostMessageW(hwnd, message, wparam, lparam):
        raise ControlError(f"Windows 拒绝发送窗口消息 {message:#x}")


def post_activate(hwnd):
    _post(hwnd, WM_ACTIVATE, WA_ACTIVE, 0)


def post_mouse(hwnd, message, x, y, *, wparam=0):
    _post(hwnd, message, wparam, message_point(x, y))


def post_mouse_button(hwnd, button, x, y, *, up=False):
    if button == "left":
        down, release, pressed = WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON
    elif button == "right":
        down, release, pressed = WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON
    else:
        raise ValueError("button 必须是 left 或 right")
    _post(hwnd, release if up else down, 0 if up else pressed, message_point(x, y))


def post_mouse_wheel(hwnd, screen_x, screen_y, delta):
    """WM_MOUSEWHEEL 使用屏幕坐标，wParam 高 16 位为有符号滚动量。"""
    screen_x, screen_y = _checked_int(screen_x, "screen_x"), _checked_int(screen_y, "screen_y")
    delta = _checked_int(delta, "delta")
    if not all(-0x8000 <= value <= 0x7FFF for value in (screen_x, screen_y)):
        raise ValueError("屏幕坐标超出有符号 16 位范围")
    if not -0x8000 <= delta <= 0x7FFF:
        raise ValueError("滚动量超出有符号 16 位范围")
    wparam = (delta & 0xFFFF) << 16
    lparam = ((screen_y & 0xFFFF) << 16) | (screen_x & 0xFFFF)
    _post(hwnd, WM_MOUSEWHEEL, wparam, lparam)


def post_key(hwnd, vk, *, up=False):
    _post(hwnd, WM_KEYUP if up else WM_KEYDOWN, vk, key_lparam(vk, up=up))


def click_screen(x, y):
    """用绝对坐标输入点击物理屏幕位置，不依赖 SetCursorPos。

    部分桌面环境会拒绝 SetCursorPos，但 SendInput 仍可向当前交互桌面发送
    输入。调用方必须先把已核验的目标窗口切到前台并确认坐标没有被遮挡。
    """
    physical_pixels()
    left = user.GetSystemMetrics(SM_XVIRTUALSCREEN)
    top = user.GetSystemMetrics(SM_YVIRTUALSCREEN)
    width = user.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    height = user.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    dx, dy = absolute_mouse_coordinates(x, y, left, top, width, height)
    flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    move = Input(0, Payload(mouse=Mouse(dx=dx, dy=dy, flags=flags)))
    if user.SendInput(1, c.byref(move), c.sizeof(move)) != 1:
        raise ControlError("Windows 拒绝移动鼠标，请检查窗口权限和当前桌面")
    time.sleep(.04)
    position = w.POINT()
    if not user.GetCursorPos(c.byref(position)):
        raise ControlError("无法核对鼠标位置，未发送点击")
    if abs(position.x - x) > 1 or abs(position.y - y) > 1:
        raise ControlError(
            f"鼠标未到达目标位置，期望 {(x, y)}，实际 {(position.x, position.y)}"
        )
    down = Input(0, Payload(mouse=Mouse(flags=MOUSEEVENTF_LEFTDOWN)))
    up = Input(0, Payload(mouse=Mouse(flags=MOUSEEVENTF_LEFTUP)))
    if user.SendInput(1, c.byref(down), c.sizeof(down)) != 1:
        raise ControlError("Windows 拒绝发送鼠标按下，请检查窗口权限")
    try:
        time.sleep(.05)
    finally:
        if user.SendInput(1, c.byref(up), c.sizeof(up)) != 1:
            raise ControlError("Windows 拒绝发送鼠标释放，请检查窗口权限")
