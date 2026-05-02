import os
import sys
import uuid
import time
import socket
import zipfile
import webbrowser
import threading
import subprocess
import ctypes

import ttkbootstrap as ttk
from ttkbootstrap.constants import *
from tkinter import messagebox, filedialog, Menu
import pystray
from PIL import Image

import utils
import system_ops
import pyperclip
from server import ServerThread, task_queue, db_add_share, db_get_all_shares, db_delete_share

APP_VERSION = "1.1.0"
DISPLAY_NAME = "内网文件分享 (file sharer)"


# ── 工具函数 ────────────────────────────────────────────────────────────────

def fmt_size(n):
    """格式化文件大小为人类可读字符串"""
    for unit in ['B', 'KB', 'MB', 'GB']:
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def is_port_in_use(port):
    """检测端口是否已被占用"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(('127.0.0.1', port)) == 0


def check_single_instance():
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False,
                                                "Global\\FileSharer_Single_Mutex")
    if ctypes.windll.kernel32.GetLastError() == 183:
        return False
    return mutex


# ── 主界面 ───────────────────────────────────────────────────────────────────

class FileShareAppUI:
    def __init__(self, root):
        self.root = root
        self.root.title(f"{DISPLAY_NAME} v{APP_VERSION}")
        self.root.geometry("960x740")
        self.config = utils.load_config()
        self.current_mode = self.config.get("mode", "lan")
        self.lan_ip = utils.get_lan_ip()
        self.server_thread = None
        self.tray_icon = None
        self.base_url = None  # FIX #6: 显式初始化，避免 AttributeError
        self.pending_files = set()
        self.batch_timer = None

        self.setup_ui()
        self.load_config_to_ui(self.current_mode)
        self.sync_treeview()
        self.poll_task_queue()
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    # ── UI 构建 ──────────────────────────────────────────────────────────────

    def setup_ui(self):
        nb = ttk.Notebook(self.root, bootstyle=PRIMARY)
        nb.pack(fill=BOTH, expand=YES, padx=10, pady=10)

        self._build_tab_home(nb)
        self._build_tab_config(nb)
        self._build_tab_tools(nb)

    def _build_tab_home(self, nb):
        t1 = ttk.Frame(nb)
        nb.add(t1, text="✨ 主页 / Home")

        # 服务状态栏
        ctrl = ttk.Labelframe(t1, text="服务状态", padding=10)
        ctrl.pack(fill=X, padx=10, pady=5)
        self.lbl_status = ttk.Label(ctrl, text="已停止",
                                    bootstyle=DANGER, font=("", 10, "bold"))
        self.lbl_status.pack(side=LEFT)
        self.lbl_url = ttk.Label(ctrl, text="", foreground="gray")
        self.lbl_url.pack(side=LEFT, padx=15)
        self.btn_toggle = ttk.Button(ctrl, text="启动服务", bootstyle=SUCCESS,
                                     command=self.toggle_server, width=12)
        self.btn_toggle.pack(side=RIGHT)

        # 快捷分享区
        action = ttk.Labelframe(t1, text="快捷分享", padding=10)
        action.pack(fill=X, padx=10, pady=5)
        
        l_f = ttk.Frame(action)
        l_f.pack(side=LEFT)
        ttk.Label(l_f, text="有效期:").pack(side=LEFT, padx=5)
        self.expiry_var = ttk.StringVar(value="24小时")
        ttk.Combobox(l_f, textvariable=self.expiry_var,
                     values=["5分钟", "1小时", "24小时", "永久"],
                     width=6, state="readonly").pack(side=LEFT, padx=5)
        self.btn_share_f = ttk.Button(l_f, text="📄 分享文件",
                                      bootstyle="primary-outline",
                                      command=self.share_file, state=DISABLED)
        self.btn_share_f.pack(side=LEFT, padx=5)
        self.btn_share_d = ttk.Button(l_f, text="📁 分享文件夹",
                                      bootstyle="info-outline",
                                      command=self.share_folder, state=DISABLED)
        self.btn_share_d.pack(side=LEFT, padx=5)
        
        r_f = ttk.Frame(action)
        r_f.pack(side=RIGHT)
        self.btn_web_up = ttk.Button(r_f, text="🌐 打开 Web 上传页", bootstyle="outline", command=self.open_upload_link, state=DISABLED)
        self.btn_web_up.pack(side=LEFT, padx=10)
        ttk.Button(r_f, text="📋 复制全部链接",
                   bootstyle="secondary",
                   command=self.copy_all_links).pack(side=LEFT, padx=5)

        # 分享记录表
        hist = ttk.Labelframe(t1, text="分享记录 (右键操作)", padding=10)
        hist.pack(fill=BOTH, expand=YES, padx=10, pady=5)

        cols = ("n", "sz", "u", "r", "dl", "s")
        self.tree = ttk.Treeview(hist, columns=cols, show="headings",
                                 bootstyle=INFO)
        self.tree.heading("n",  text="名称");      self.tree.column("n",  width=160)
        self.tree.heading("sz", text="大小");      self.tree.column("sz", width=70, anchor=CENTER)
        self.tree.heading("u",  text="链接");      self.tree.column("u",  width=280)
        self.tree.heading("r",  text="剩余时间");  self.tree.column("r",  width=80, anchor=CENTER)
        self.tree.heading("dl", text="下载次数");  self.tree.column("dl", width=70, anchor=CENTER)
        self.tree.heading("s",  text="状态");      self.tree.column("s",  width=65, anchor=CENTER)
        self.tree.pack(fill=BOTH, expand=YES, side=LEFT)

        sb = ttk.Scrollbar(hist, command=self.tree.yview)
        sb.pack(side=RIGHT, fill=Y)
        self.tree.configure(yscrollcommand=sb.set)

        # 右键菜单
        self.ctx_menu = Menu(self.tree, tearoff=0)
        self.ctx_menu.add_command(label="📋 复制链接",     command=self._menu_copy_link)
        self.ctx_menu.add_command(label="🌐 浏览器打开",   command=self._menu_open_browser)
        self.ctx_menu.add_command(label="📂 打开文件位置", command=self._menu_open_location)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="🛑 关闭分享",     command=self._menu_revoke)
        self.tree.bind("<Button-3>", self._on_tree_right_click)

    def _build_tab_config(self, nb):
        t2 = ttk.Frame(nb)
        nb.add(t2, text="⚙️ 网络配置")

        mf = ttk.Labelframe(t2, text="网络模式", padding=10)
        mf.pack(fill=X, padx=10, pady=5)
        self.mode_var = ttk.StringVar(value=self.current_mode)
        ttk.Radiobutton(mf, text="仅本机 (127.0.0.1)",
                        variable=self.mode_var, value="local",
                        command=self.on_mode_change).pack(anchor=W)
        ttk.Radiobutton(mf, text=f"局域网 ({self.lan_ip})",
                        variable=self.mode_var, value="lan",
                        command=self.on_mode_change).pack(anchor=W)
        ttk.Radiobutton(mf, text="公网反代 (Nginx 适配)",
                        variable=self.mode_var, value="public",
                        command=self.on_mode_change).pack(anchor=W)

        ent_f = ttk.Frame(t2, padding=10)
        ent_f.pack(fill=X)
        self.ents = {}
        fields = [
            ("port",      "监听端口:",  False),
            ("cache_dir", "缓存目录:",  True),
            ("domain",    "绑定域名:",  False),
            ("cert_file", "SSL 证书:",  True),
            ("key_file",  "SSL 私钥:",  True),
        ]
        for i, (k, label, browsable) in enumerate(fields):
            ttk.Label(ent_f, text=label).grid(row=i, column=0, sticky=E, pady=4)
            e = ttk.Entry(ent_f, width=48)
            e.grid(row=i, column=1, padx=5, pady=4)
            self.ents[k] = e
            if browsable:
                ttk.Button(ent_f, text="浏览", width=5,
                           command=lambda key=k: self._browse_path(key)
                           ).grid(row=i, column=2, padx=4)

        btn_frame = ttk.Frame(t2)
        btn_frame.pack(pady=10)
        ttk.Button(btn_frame, text="💾 保存配置",    bootstyle=SUCCESS,
                   command=self.save_cfg).pack(side=LEFT, padx=5)
        ttk.Button(btn_frame, text="📂 打开缓存目录", bootstyle="secondary-outline",
                   command=self.open_cache_dir).pack(side=LEFT, padx=5)

    def _build_tab_tools(self, nb):
        t3 = ttk.Frame(nb)
        nb.add(t3, text="🛠️ 系统工具")

        f1 = ttk.Labelframe(t3, text="自动运行", padding=15)
        f1.pack(fill=X, padx=10, pady=5)
        ttk.Button(f1, text="开启开机自启",
                   command=lambda: system_ops.run_elevated("enable_autostart")
                   ).pack(side=LEFT, padx=5)
        ttk.Button(f1, text="关闭开机自启",
                   command=lambda: system_ops.run_elevated("disable_autostart")
                   ).pack(side=LEFT)

        f2 = ttk.Labelframe(t3, text="右键集成", padding=15)
        f2.pack(fill=X, padx=10, pady=5)
        ttk.Button(f2, text="添加右键菜单",
                   command=lambda: system_ops.run_elevated(
                       "add_menu", os.path.abspath(sys.argv[0]))
                   ).pack(side=LEFT, padx=5)
        ttk.Button(f2, text="移除右键菜单",
                   command=lambda: system_ops.run_elevated("remove_menu")
                   ).pack(side=LEFT)

        f2b = ttk.Labelframe(t3, text="防火墙", padding=15)
        f2b.pack(fill=X, padx=10, pady=5)
        ttk.Button(f2b, text="🔓 放行当前端口", bootstyle="warning-outline",
                   command=self._open_current_port).pack(side=LEFT, padx=5)

        f3 = ttk.Labelframe(t3, text="危险操作", bootstyle=DANGER, padding=15)
        f3.pack(fill=X, padx=10, pady=5)
        ttk.Button(f3, text="一键清理所有系统残留", bootstyle=DANGER,
                   command=lambda: system_ops.run_elevated(
                       "full_cleanup", self.ents["port"].get())
                   ).pack()

    # ── 右键菜单处理 ─────────────────────────────────────────────────────────

    def _on_tree_right_click(self, e):
        if self.tree.identify_row(e.y):
            self.tree.selection_set(self.tree.identify_row(e.y))
            self.ctx_menu.tk_popup(e.x_root, e.y_root)

    def _get_sel(self):
        sel = self.tree.selection()
        if not sel:
            return None, None
        iid = sel[0]
        return self.tree.item(iid, "tags")[0], iid

    def _menu_copy_link(self):
        _, iid = self._get_sel()
        if iid:
            url = self.tree.set(iid, "u")
            self.root.clipboard_clear()
            self.root.clipboard_append(url)

    def _menu_open_browser(self):
        _, iid = self._get_sel()
        if iid:
            webbrowser.open(self.tree.set(iid, "u"))

    def _menu_open_location(self):
        sid, _ = self._get_sel()
        if not sid:
            return
        rec = db_get_all_shares().get(sid)
        if rec and os.path.exists(rec['path']):
            path = rec['path']
            if os.path.isfile(path):
                subprocess.Popen(f'explorer /select,"{path}"')
            else:
                subprocess.Popen(f'explorer "{path}"')

    def _menu_revoke(self):
        sid, iid = self._get_sel()
        if sid:
            self.revoke_share(sid, iid, "已关闭")

    # ── 配置辅助 ─────────────────────────────────────────────────────────────

    def _browse_path(self, key):
        if key == "cache_dir":
            path = filedialog.askdirectory()
        else:
            path = filedialog.askopenfilename(
                filetypes=[("证书/密钥", "*.pem *.crt *.key"), ("所有文件", "*.*")])
        if path:
            self.ents[key].delete(0, END)
            self.ents[key].insert(0, path)

    def open_cache_dir(self):
        cache_dir = self.ents["cache_dir"].get()
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)
            os.startfile(cache_dir)

    def _open_current_port(self):
        port = self.ents["port"].get()
        if port:
            system_ops.run_elevated("open_port", port)

    # ── 配置加载/保存 ────────────────────────────────────────────────────────

    def load_config_to_ui(self, m):
        c = self.config.get(m, {})
        for k in self.ents:
            self.ents[k].config(state=NORMAL)
            self.ents[k].delete(0, END)
        self.ents["port"].insert(0, str(c.get("port", 8888)))
        self.ents["cache_dir"].insert(0, c.get("cache_dir",
                                                utils.get_default_cache_dir()))
        for k in ["domain", "cert_file", "key_file"]:
            self.ents[k].insert(0, c.get(k, ""))
        self.update_ui_lock(m)

    def save_ui_to_dict(self, m):
        if m not in self.config:
            self.config[m] = {}
        try:
            self.config[m]["port"] = int(self.ents["port"].get())
        except ValueError:
            messagebox.showerror("输入错误", "端口号必须是整数！")
            return False
        for k in ["cache_dir", "domain", "cert_file", "key_file"]:
            self.config[m][k] = self.ents[k].get()
        return True

    def save_cfg(self):
        if self.save_ui_to_dict(self.current_mode):
            utils.save_config(self.config)
            messagebox.showinfo("成功", "配置已保存")

    def on_mode_change(self):
        nm = self.mode_var.get()
        if nm == self.current_mode:
            return
        self.save_ui_to_dict(self.current_mode)
        self.current_mode = nm
        self.config["mode"] = nm
        utils.save_config(self.config)
        self.load_config_to_ui(nm)

    def update_ui_lock(self, m):
        states = {
            "public": (NORMAL,    NORMAL,    NORMAL),
            "lan":    (NORMAL,    DISABLED,  DISABLED),
            "local":  (DISABLED,  DISABLED,  DISABLED),
        }[m]
        for k, v in zip(["domain", "cert_file", "key_file"], states):
            self.ents[k].config(state=v)

    # ── 服务管理 ─────────────────────────────────────────────────────────────

    def toggle_server(self):
        if self.server_thread:
            self.server_thread.shutdown()
            self.server_thread = None
            self.base_url = None
            self.lbl_status.config(text="已停止", bootstyle=DANGER)
            self.lbl_url.config(text="")
            self.btn_toggle.config(text="启动服务", bootstyle=SUCCESS)
            self.btn_share_f.config(state=DISABLED)
            self.btn_share_d.config(state=DISABLED)
            self.btn_web_up.config(state=DISABLED)
        else:
            self.start_server()

    def start_server(self):
        if not self.save_ui_to_dict(self.current_mode):
            return
        utils.save_config(self.config)

        m, c = self.current_mode, self.config[self.current_mode]
        p = int(c.get("port", 8888))

        # 端口占用检测
        if is_port_in_use(p):
            messagebox.showerror("端口冲突", f"端口 {p} 已被占用，请更换端口后再试！")
            return

        ssl_ctx = None
        if m == "public":
            dom = c.get("domain", "").strip().rstrip('/')
            if not dom:
                messagebox.showwarning("配置不完整", "公网模式必须填写绑定域名！")
                return
            url = f"https://{dom}"
            cert, key = c.get("cert_file", ""), c.get("key_file", "")
            if os.path.exists(cert) and os.path.exists(key):
                ssl_ctx = (cert, key)
            elif cert or key:
                messagebox.showwarning("SSL 警告", "证书或私钥文件路径不存在，将以无 SSL 方式运行（不安全）")
        elif m == "lan":
            dom = c.get("domain", "").strip().rstrip('/')
            url = f"http://{dom}" if dom else f"http://{self.lan_ip}:{p}"
        else:
            url = f"http://127.0.0.1:{p}"

        cache = c.get("cache_dir", "")
        try:
            if cache:
                os.makedirs(cache, exist_ok=True)
            self.base_url = url
            host = '0.0.0.0' if m != "local" else '127.0.0.1'
            self.server_thread = ServerThread(host, p, ssl_ctx, url, cache)
            self.server_thread.start()
        except Exception as e:
            self.server_thread = None
            self.base_url = None
            messagebox.showerror("系统致命故障拦截", f"开启底层服务时遭遇异常，已自动阻止全面崩溃：\n{e}")
            return

        self.lbl_status.config(text=f"运行中 (:{p})", bootstyle=SUCCESS)
        self.lbl_url.config(text=url, foreground="#28a745")
        self.btn_toggle.config(text="停止服务", bootstyle=DANGER)
        self.btn_share_f.config(state=NORMAL)
        self.btn_share_d.config(state=NORMAL)
        self.btn_web_up.config(state=NORMAL)

    # ── 分享逻辑 ─────────────────────────────────────────────────────────────

    def open_upload_link(self):
        if self.base_url:
            import webbrowser
            webbrowser.open(self.base_url)

    def share_file(self):
        path = filedialog.askopenfilename()
        if path:
            task_queue.put(path)

    def share_folder(self):
        path = filedialog.askdirectory()
        if path:
            task_queue.put(path)

    def _show_toast(self, title, msg):
        top = ttk.Toplevel(self.root)
        top.overrideredirect(True)
        top.attributes('-topmost', True)
        f = ttk.Frame(top, bootstyle="success", padding=10)
        f.pack(fill=BOTH, expand=YES)
        ttk.Label(f, text=f"【{title}】\n{msg}", bootstyle="inverse-success").pack()
        top.update_idletasks()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        rx, ry = self.root.winfo_x(), self.root.winfo_y()
        tw, th = top.winfo_width(), top.winfo_height()
        top.geometry(f"+{rx + (rw-tw)//2}+{ry + rh - th - 30}")
        self.root.after(2000, top.destroy)

    # ── 任务队列机制 (处理右键与内部按钮事件) ──────────────────────────────────────────────────────────

    def poll_task_queue(self):
        has_new = False
        while not task_queue.empty():
            item = task_queue.get()
            if item == "<FRONT>":
                self._do_show_main_window()
            else:
                self.pending_files.add(item)
                has_new = True
            
        if has_new:
            if self.batch_timer:
                self.root.after_cancel(self.batch_timer)
            # 500ms 防抖
            self.batch_timer = self.root.after(500, self._process_pending_batch)
            
        self.root.after(200, self.poll_task_queue)

    def _process_pending_batch(self):
        files = list(self.pending_files)
        self.pending_files.clear()
        self.batch_timer = None
        if not files: return
        if not self.base_url:
            messagebox.showwarning("服务未启动", "请先启动内网文件分享服务！")
            return

        sid = uuid.uuid4().hex
        exp_map = {"5分钟": 300, "1小时": 3600, "24小时": 86400, "永久": 0}
        exp = exp_map[self.expiry_var.get()]
        expire_at = time.time() + exp if exp else 0

        if len(files) == 1:
            p = files[0]
            if os.path.isfile(p):
                # 单个文件
                name = os.path.basename(p)
                size = os.path.getsize(p)
                db_add_share(sid, p, name, expire_at, False, size, "💻本机", None)
                self._notify_link_generated(sid)
                return
            else:
                is_single_folder = True
                path_or_list = p
        else:
            is_single_folder = False
            path_or_list = files
            
        # UI 安全门槛：若是合集计算尺寸如果大于预警体积进行用户问询
        total_size = 0
        try:
            if is_single_folder:
                for r, _, fs in os.walk(path_or_list):
                    for f in fs:
                        total_size += os.path.getsize(os.path.join(r, f))
            else:
                for p in path_or_list:
                    if os.path.isfile(p):
                        total_size += os.path.getsize(p)
                    else:
                        for r, _, fs in os.walk(p):
                            for f in fs:
                                total_size += os.path.getsize(os.path.join(r, f))
        except Exception:
            pass
            
        if total_size > 4 * 1024 * 1024 * 1024:
            from tkinter import messagebox
            sz = total_size / (1024**3)
            if not messagebox.askyesno("大体量合并作业提醒", f"引擎测得当前正试图发配并合并高达 {sz:.2f} GB 的多节点文件集。\n虽然程序已配置最高速的无损 IO 封装池，但针对超 4G 的量级仍需消耗一定的装箱时间与等量缓存体积。\n\n您确定要进行压缩统战工作吗？", parent=self.root):
                self.lbl_status.config(text="系统放弃耗时合并动作", bootstyle=SECONDARY)
                return

        self._async_zip_and_share(path_or_list, is_single_folder, sid, expire_at)

    def _async_zip_and_share(self, path_or_list, is_single_folder, sid, expire_at):
        self.lbl_status.config(text="正在归集压缩...", bootstyle=WARNING)
        cache_dir = self.config[self.current_mode]["cache_dir"]
        base_name = os.path.basename(path_or_list) if is_single_folder else "Batch_Share"
        zpath = os.path.join(cache_dir, f"{base_name}_{sid[:8]}.zip")
        name = f"{base_name}.zip"

        def _do():
            try:
                os.makedirs(cache_dir, exist_ok=True)
                
                # Pre-calculate totals for progress tracking
                total_size = 0
                file_list = []
                if is_single_folder:
                    for r, _, fs in os.walk(path_or_list):
                        for f in fs:
                            fp = os.path.join(r, f)
                            file_list.append((fp, os.path.relpath(fp, path_or_list)))
                            total_size += os.path.getsize(fp)
                else:
                    for p in path_or_list:
                        if os.path.isfile(p):
                            file_list.append((p, os.path.basename(p)))
                            total_size += os.path.getsize(p)
                        else:
                            for r, _, fs in os.walk(p):
                                for f in fs:
                                    fp = os.path.join(r, f)
                                    file_list.append((fp, os.path.join(os.path.basename(p), os.path.relpath(fp, p))))
                                    total_size += os.path.getsize(fp)
                                    
                with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_STORED) as zf:
                    copied = 0
                    for fp, arcname in file_list:
                        zf.write(fp, arcname)
                        copied += os.path.getsize(fp)
                        pct = int((copied / total_size) * 100) if total_size else 100
                        self.root.after(0, lambda p=pct: self.lbl_status.config(text=f"打包进度... {p}%", bootstyle=WARNING))
                        
                size = os.path.getsize(zpath)
                db_add_share(sid, zpath, name, expire_at, True, size, "💻本机", None)
                self.root.after(0, lambda: self._notify_link_generated(sid))
            except Exception as e:
                self.root.after(0, lambda: messagebox.showerror("压缩失败", str(e)))
            finally:
                port = self.config[self.current_mode].get('port', 8888)
                self.root.after(0, lambda: self.lbl_status.config(text=f"运行中 (:{port})", bootstyle=SUCCESS))
        threading.Thread(target=_do, daemon=True).start()

    def _notify_link_generated(self, sid):
        if not self.base_url: return
        url = f"{self.base_url}/download/{sid}"
        pyperclip.copy(url)
        self._show_toast("分享创建成功", f"URL已存入剪贴板:\n{url}")

    def copy_all_links(self):
        links = [self.tree.set(i, "u") for i in self.tree.get_children() if self.tree.set(i, "s") not in ("已失效", "已关闭")]
        if links:
            self.root.clipboard_clear()
            self.root.clipboard_append("\\n".join(links))
            self._show_toast("复制成功", f"已复制 {len(links)} 个有效链接！")
        else:
            self._show_toast("无链接", "当前没有有效记录")

    # ── 状态双向绑定刷新 ─────────────────────────────────────────────────────────

    def sync_treeview(self):
        now = time.time()
        # 缓存当前树内所有 sid 及它们所在的索引点
        tree_sids = {self.tree.item(i, "tags")[0]: i for i in self.tree.get_children()}
        
        records_copy = db_get_all_shares()
            
        # 1. 扫描内存并映射更新/插入到树上
        for sid, rec in records_copy.items():
            rem = int(rec['expire_at'] - now) if rec['expire_at'] != 0 else -1
            rem_str = "永久" if rem < 0 else (f"{rem}秒" if rem < 60 else f"{rem // 60}分")
            dl = rec.get("download_count", 0)
            
            if sid not in tree_sids:
                # 全新插入 (包括网页上传等)
                url = f"{self.base_url}/download/{sid}" if self.base_url else ""
                status_icon = "🔰 网页" if rec.get("source") == "web" else "✅ 生效"
                self.tree.insert("", END, values=(rec['name'], fmt_size(rec.get('size', 0)), url, rem_str, dl, status_icon), tags=(sid,))
            else:
                # 状态更替
                iid = tree_sids[sid]
                self.tree.set(iid, "r", rem_str)
                self.tree.set(iid, "dl", dl)

        # 2. 扫除 / 冻结已经失效移除的
        for sid, iid in list(tree_sids.items()):
            if sid not in records_copy:
                curr_status = self.tree.set(iid, "s")
                if "失效" not in curr_status and "过期" not in curr_status and "关闭" not in curr_status:
                    self.tree.set(iid, "s", "❌ 已失效")
                    self.tree.set(iid, "r", "-")
        
        self.root.after(1000, self.sync_treeview)

    def revoke_share(self, sid, iid, reason="⭕ 手动关闭"):
        r = db_delete_share(sid)
        if r:
                path = r['path']
                cache_dir = self.config[self.current_mode].get('cache_dir', '')
                if path.startswith(os.path.abspath(cache_dir)):
                    try:
                        if os.path.isfile(path):
                            os.remove(path)
                        elif os.path.isdir(path):
                            import shutil
                            shutil.rmtree(path)
                    except OSError:
                        pass
        if iid:
            self.tree.set(iid, "s", reason)
            self.tree.set(iid, "r", "-")

    # ── 系统托盘 ─────────────────────────────────────────────────────────────

    def _do_show_main_window(self):
        if self.tray_icon: 
            pass # can keep running
        self.root.deiconify()
        self.root.attributes('-topmost', True)
        self.root.attributes('-topmost', False)
        self.root.lift()
        self.root.focus_force()

    def on_closing(self):
        self.save_ui_to_dict(self.current_mode)
        utils.save_config(self.config)
        self.root.withdraw()

        ipath = (os.path.join(sys._MEIPASS, "ico.png")
                 if getattr(sys, 'frozen', False) else os.path.join(os.path.dirname(__file__), "ico.png"))
        img = (Image.open(ipath) if os.path.exists(ipath)
               else Image.new('RGB', (64, 64), (70, 130, 180)))

        def show_window():
            ti = self.tray_icon
            self.tray_icon = None   # 清空引用，再次关闭窗口时可重新创建
            ti.stop()
            self.root.after(0, self.root.deiconify)

        m = pystray.Menu(
            pystray.MenuItem('显示界面', show_window),
            pystray.MenuItem('退出程序', self.real_quit),
        )
        self.tray_icon = pystray.Icon("FileShare", img, DISPLAY_NAME, m)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def real_quit(self, icon=None, item=None):
        if self.tray_icon:
            self.tray_icon.stop()
        if self.server_thread:
            self.server_thread.shutdown()
        self.root.after(0, self.root.destroy)


# ── 入口 ──
if __name__ == '__main__':
    # 参数分流：系统命令优先，它们不涉足应用排他锁
    sys_cmds = {
        "add_menu":        lambda v: system_ops.add_menu(v),
        "remove_menu":     lambda _: system_ops.remove_menu(),
        "enable_autostart":  lambda _: system_ops.enable_autostart(),
        "disable_autostart": lambda _: system_ops.disable_autostart(),
        "full_cleanup":    lambda v: system_ops.full_cleanup(v),
        "open_port":       lambda v: system_ops.open_port(v),
    }

    if len(sys.argv) > 1 and sys.argv[1] in sys_cmds:
        sys_cmds[sys.argv[1]](sys.argv[2] if len(sys.argv) > 2 else "")
        sys.exit()

    # 单实例抢占
    mutex = check_single_instance()
    if not mutex:
        # 已有实例正在运行，本进程转为传递信息并退出
        if len(sys.argv) > 1:
            utils.request_share_link(sys.argv[1])
        utils.bring_main_to_front()
        sys.exit()

    # 抢占成功，作为主尊启动
    root = ttk.Window(themename="cosmo")
    
    # Set Window Icon
    try:
        ipath = (os.path.join(sys._MEIPASS, "ico.png")
                 if getattr(sys, 'frozen', False) else os.path.join(os.path.dirname(__file__), "ico.png"))
        if os.path.exists(ipath):
            icon_img = ttk.PhotoImage(file=ipath)
            root.iconphoto(False, icon_img)
    except Exception:
        pass
    
    # 获取初始参数（如通过右键发起的未解文件）
    initial_files = [sys.argv[1]] if len(sys.argv) > 1 else None
    
    app_ui = FileShareAppUI(root)
    # 如果系统刚开启还没发车，但我们要压包，那么紧急打火
    if initial_files:
        if not app_ui.server_thread:
            app_ui.start_server()
        for f in initial_files:
            task_queue.put(f)

    root.mainloop()