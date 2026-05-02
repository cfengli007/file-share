import os
import sys
import json
import socket
import urllib.request
import ctypes
import pyperclip


def _get_app_dir():
    """获取应用运行目录（兼容 PyInstaller 打包和直接运行）"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_default_cache_dir():
    """获取默认缓存目录（%%LOCALAPPDATA%%\\FileSharer\\cache）FIX #12"""
    local_app_data = os.environ.get('LOCALAPPDATA', os.path.expanduser('~'))
    return os.path.join(local_app_data, 'FileSharer', 'cache')


# FIX #11: 绝对路径，避免 cwd 不定导致找不到配置文件
CONFIG_FILE = os.path.join(_get_app_dir(), "config_pro.json")

DEFAULT_CONFIG = {
    "mode": "lan",
    "local":  {"port": 8888, "cache_dir": get_default_cache_dir()},
    "lan":    {"port": 8888, "domain": "", "cache_dir": get_default_cache_dir()},
    "public": {"port": 443,  "domain": "", "cert_file": "", "key_file": "",
               "cache_dir": get_default_cache_dir()},
}


def load_config():
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)
        return dict(DEFAULT_CONFIG)
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        conf = json.load(f)
    # 旧版配置迁移
    if "local" not in conf:
        old_port  = conf.get("port", 8888)
        old_cache = conf.get("cache_dir", get_default_cache_dir())
        conf = {
            "mode":   conf.get("mode", "lan"),
            "local":  {"port": old_port, "cache_dir": old_cache},
            "lan":    {"port": old_port, "domain": "", "cache_dir": old_cache},
            "public": {
                "port": old_port,
                "domain":    conf.get("domain", ""),
                "cert_file": conf.get("cert_file", ""),
                "key_file":  conf.get("key_file", ""),
                "cache_dir": old_cache,
            },
        }
        save_config(conf)
    return conf


def save_config(config_data):
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(config_data, f, indent=4, ensure_ascii=False)


def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def request_share_link(filepath):
    import time
    config = load_config()
    mode = config.get("mode", "lan")
    port = config.get(mode, {}).get("port", 8888)
    url  = f"http://127.0.0.1:{port}/api/add_file"
    data = json.dumps({"filepath": filepath}).encode('utf-8')
    req  = urllib.request.Request(url, data=data,
                                  headers={'Content-Type': 'application/json'})
    # 尝试几次，若是刚起步的主实例可能还在建 TCP
    for _ in range(10):
        try:
            with urllib.request.urlopen(req, timeout=1) as _:
                return True
        except Exception:
            time.sleep(0.5)
    return False

def bring_main_to_front():
    import time
    config = load_config()
    mode = config.get("mode", "lan")
    port = config.get(mode, {}).get("port", 8888)
    url  = f"http://127.0.0.1:{port}/api/bring_to_front"
    req  = urllib.request.Request(url, method='POST')
    for _ in range(5):
        try:
            with urllib.request.urlopen(req, timeout=1) as _:
                return True
        except Exception:
            time.sleep(0.5)
    return False