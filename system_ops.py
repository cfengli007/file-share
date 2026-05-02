import sys
import os
import ctypes
import winreg
import subprocess


def msg_box(msg, title, is_error=False):
    icon = 16 if is_error else 64
    ctypes.windll.user32.MessageBoxW(0, msg, title, icon)


def _get_run_command(use_pythonw=False):
    if getattr(sys, 'frozen', False):
        return f'"{sys.executable}"'
    else:
        exe = sys.executable
        if use_pythonw and exe.lower().endswith("python.exe"):
            pw = exe[:-10] + "pythonw.exe"
            if os.path.exists(pw):
                exe = pw
        return f'"{exe}" "{os.path.abspath(sys.argv[0])}"'

def run_elevated(action, *args):
    """以管理员权限重新启动自身并传入指令"""
    if getattr(sys, 'frozen', False):
        exe_path = sys.executable
        params = f'{action} ' + ' '.join(f'"{str(a)}"' for a in args)
    else:
        exe_path = sys.executable
        params = f'"{os.path.abspath(sys.argv[0])}" {action} ' + ' '.join(f'"{str(a)}"' for a in args)
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", exe_path, params, None, 0) > 32


def add_menu(exe_path_arg):
    """在注册表写入右键菜单项（文件 + 文件夹）"""
    cmd_prefix = _get_run_command(use_pythonw=True)
    cmd = f'{cmd_prefix} "%1"'
    try:
        for key_path in [r"*\shell\FileSharer", r"Directory\shell\FileSharer"]:
            # FIX #7: 使用 with 语句确保 handle 正确关闭
            with winreg.CreateKey(winreg.HKEY_CLASSES_ROOT, key_path) as key:
                winreg.SetValue(key, "", winreg.REG_SZ, "生成分享链接 / Share(S)")
                winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, exe_path_arg)
                with winreg.CreateKey(key, "command") as cmd_key:
                    winreg.SetValue(cmd_key, "", winreg.REG_SZ, cmd)
        msg_box("右键菜单已集成到系统", "成功")
    except Exception as e:
        msg_box(str(e), "注册表错误", True)


def remove_menu(silent=False):
    try:
        for k in [r"*\shell\FileSharer", r"Directory\shell\FileSharer"]:
            winreg.DeleteKey(winreg.HKEY_CLASSES_ROOT, k + r"\command")
            winreg.DeleteKey(winreg.HKEY_CLASSES_ROOT, k)
        if not silent:
            msg_box("右键菜单已移除", "成功")
    except Exception:
        pass


def open_port(port):
    subprocess.run(
        f'netsh advfirewall firewall add rule name="FileSharer_{port}" '
        f'dir=in action=allow protocol=TCP localport={port}',
        shell=True, capture_output=True
    )
    msg_box(f"防火墙端口 {port} 已放行", "成功")


def close_port(port, silent=False):
    subprocess.run(
        f'netsh advfirewall firewall delete rule name="FileSharer_{port}"',
        shell=True, capture_output=True
    )
    if not silent:
        msg_box(f"防火墙规则 {port} 已移除", "成功")


def enable_autostart():
    try:  # FIX #13: 加 try/except 避免权限报错崩溃
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_ALL_ACCESS
        ) as key:
            exe_path = _get_run_command(use_pythonw=True)
            winreg.SetValueEx(key, "FileSharerAutoRun", 0, winreg.REG_SZ, exe_path)
        msg_box("开机自启已设置", "成功")
    except Exception as e:
        msg_box(f"设置开机自启失败：{e}", "错误", True)


def disable_autostart(silent=False):
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_ALL_ACCESS
        ) as key:
            winreg.DeleteValue(key, "FileSharerAutoRun")
        if not silent:
            msg_box("已取消开机自启", "成功")
    except Exception:
        pass


def full_cleanup(port):
    remove_menu(True)
    disable_autostart(True)
    close_port(port, True)
    msg_box("所有系统残留（菜单、自启、防火墙）已清理完毕", "清理成功")