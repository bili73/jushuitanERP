# -*- coding: utf-8 -*-
"""
File: 转换工具.pyw
=========================================================================
Purpose:
    聚水潭ERP新版适配 —— 拖拽式 GUI 工具。
    把 影刀导出的 XML 文件或文件夹 拖进窗口(或点击按钮选择)，
    自动调用引擎(transform_jst_erp)删除被新版移除的"欢迎页iframe外壳层"。
    只改聚水潭元素，输出到指定目录，并生成"需手动重捕获清单.md"。

运行方式:
    双击本文件即可打开窗口(用 pythonw.exe，无控制台黑框)。
    需与 transform_jst_erp.py 放在同一目录。

依赖:
    - Python 3.8+ (含 tkinter，标准库自带)
    - 拖拽功能可选: pip install tkinterdnd2
      (未安装时仍可用"选择文件/文件夹"按钮，仅拖拽不可用)
=========================================================================
"""

import os
import re
import sys
import queue
import threading
import traceback

# 确保能 import 同目录的引擎(transform_jst_erp.py)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import transform_jst_erp as eng  # noqa: E402

import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext, messagebox

# 可选：拖拽支持。tkinterdnd2 装了就用，没装就降级为仅按钮选择。
try:
    import tkinterdnd2 as dnd
    HAVE_DND = True
    BaseTk = dnd.Tk
except Exception:
    HAVE_DND = False
    BaseTk = tk.Tk

WIN_TITLE = "聚水潭 ERP 元素转换工具（新版适配）（只支持影刀5.21）"
CJK_FONT = ("Microsoft YaHei", 10)
CJK_FONT_BOLD = ("Microsoft YaHei", 11, "bold")
DROP_COLOR_NORMAL = "#EAF4FF"   # 浅蓝：待拖入
DROP_COLOR_HOVER = "#D4F1D4"    # 浅绿：拖入悬停


def default_out_dir():
    """默认输出目录：桌面\\聚水潭转换结果。"""
    desktop = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Desktop")
    return os.path.join(desktop, "聚水潭转换结果")


def parse_drop_paths(data):
    """
    解析 tkinterdnd2 的拖入数据为路径列表。
    Windows 下含空格的路径会被 {} 包裹，需正则同时处理 {} 包裹与裸 token。
    """
    matches = re.findall(r'\{([^}]*)\}|([^\s{}]+)', data)
    return [a or b for a, b in matches if (a or b)]


class ConverterApp(BaseTk):
    """主窗口：拖拽/选择输入 -> 开始转换 -> 查看输出。"""

    def __init__(self):
        super().__init__()
        self.title(WIN_TITLE)
        self.geometry("760x680")
        self.minsize(680, 600)

        self.inputs = []                 # 待处理的 xml 路径列表
        self.out_dir = default_out_dir()
        self._q = queue.Queue()          # 工作线程 -> 主线程的消息队列

        self._build_ui()
        self._set_status("就绪。把 XML 文件或文件夹拖进上面的蓝框，或点按钮选择。")

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        pad = {"padx": 10, "pady": 6}

        # 标题
        ttk.Label(self, text="聚水潭 ERP 元素转换工具（只支持影刀5.21）",
                  font=CJK_FONT_BOLD).pack(anchor="w", **pad)
        ttk.Label(self,
                  text="只处理聚水潭元素（自动跳过拼多多/天猫/浏览器控件）；"
                       "转换后请在影刀中导入，并按清单手动重捕获弹窗类元素。",
                  wraplength=720, foreground="#666").pack(anchor="w", **pad)

        # 拖拽区
        self.drop_var = tk.StringVar(
            value="把 .xml 文件 或 文件夹 拖到这里\n\n（或用下方按钮选择）")
        self.drop_lbl = tk.Label(self, textvariable=self.drop_var,
                                 font=CJK_FONT, fg="#2A6FB0", bg=DROP_COLOR_NORMAL,
                                 relief="ridge", bd=2, height=6, cursor="hand2")
        self.drop_lbl.pack(fill="x", **pad)
        if HAVE_DND:
            self.drop_lbl.drop_target_register(dnd.DND_FILES)
            self.drop_lbl.dnd_bind("<<Drop>>", self._on_drop)
            self.drop_lbl.dnd_bind("<<DragEnter>>", self._on_drag_enter)
            self.drop_lbl.dnd_bind("<<DragLeave>>", self._on_drag_leave)
        # 点击拖拽区也能弹选择框
        self.drop_lbl.bind("<Button-1>", lambda e: self._pick_files())

        # 文件列表
        list_frame = ttk.LabelFrame(self, text="已选输入（仅 .xml）")
        list_frame.pack(fill="both", expand=False, **pad)
        self.listbox = tk.Listbox(list_frame, height=6, font=CJK_FONT,
                                  selectmode="extended")
        self.listbox.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=6)
        lb_scroll = ttk.Scrollbar(list_frame, orient="vertical",
                                  command=self.listbox.yview)
        lb_scroll.pack(side="right", fill="y", pady=6)
        self.listbox.config(yscrollcommand=lb_scroll.set)
        # 选中条目后按 Delete 键即可删除
        self.listbox.bind("<Delete>", lambda e: self._remove_selected())

        btn_row1 = ttk.Frame(self)
        btn_row1.pack(fill="x", **pad)
        ttk.Button(btn_row1, text="选择文件", command=self._pick_files).pack(side="left")
        ttk.Button(btn_row1, text="选择文件夹",
                   command=self._pick_folder).pack(side="left", padx=6)
        ttk.Button(btn_row1, text="删除选中",
                   command=self._remove_selected).pack(side="left")
        ttk.Button(btn_row1, text="清空列表",
                   command=self._clear_inputs).pack(side="left", padx=6)

        # 输出目录
        out_frame = ttk.Frame(self)
        out_frame.pack(fill="x", **pad)
        ttk.Label(out_frame, text="输出到：").pack(side="left")
        self.out_var = tk.StringVar(value=self.out_dir)
        ttk.Label(out_frame, textvariable=self.out_var, foreground="#2A6FB0",
                  width=70).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(out_frame, text="更改…", command=self._pick_out_dir).pack(side="left")

        # 标记选项(默认关：影刀流程按name引用元素库，改名会断流程)
        mark_frame = ttk.Frame(self)
        mark_frame.pack(fill="x", **pad)
        self.mark_var = tk.BooleanVar(value=False)
        self.mark_chk = ttk.Checkbutton(
            mark_frame, text="给转换后的元素名加标记",
            variable=self.mark_var, command=self._on_mark_toggle)
        self.mark_chk.pack(side="left")
        self.mark_text = tk.StringVar(value=eng.MARK_SUFFIX)
        self.mark_entry = ttk.Entry(mark_frame, textvariable=self.mark_text,
                                    width=10, state="disabled")
        self.mark_entry.pack(side="left", padx=6)
        ttk.Label(mark_frame, foreground="#B8860B",
                  text="⚠ 默认不加；勾选会改元素名，导致影刀流程按原名找不到元素。仅导出副本做台账时用").pack(side="left")

        # 操作按钮
        btn_row2 = ttk.Frame(self)
        btn_row2.pack(fill="x", **pad)
        self.btn_start = ttk.Button(btn_row2, text="▶  开始转换",
                                    command=self._start)
        self.btn_start.pack(side="left")
        ttk.Button(btn_row2, text="打开输出目录",
                   command=self._open_out_dir).pack(side="left", padx=10)

        # 日志
        log_frame = ttk.LabelFrame(self, text="运行日志")
        log_frame.pack(fill="both", expand=True, **pad)
        self.log = scrolledtext.ScrolledText(log_frame, height=10, font=CJK_FONT,
                                             wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, padx=8, pady=6)

        # 底部提示
        if not HAVE_DND:
            ttk.Label(self,
                      text="提示：未安装 tkinterdnd2，拖拽不可用（可用上方按钮选择）。"
                           "如需拖拽，请在命令行执行：pip install tkinterdnd2",
                      foreground="#B8860B").pack(anchor="w", **pad)

    # ------------------------------------------------------------- 输入管理
    def _add_paths(self, paths):
        """把若干路径加入输入列表：文件夹递归展开，文件仅收 .xml。"""
        added = 0
        for p in paths:
            p = p.strip().rstrip("\\")
            if not p:
                continue
            if os.path.isdir(p):
                xmls = eng.collect_xmls(p)
                for x in xmls:
                    self._add_one(x)
                    added += 1
                self._log(f"已添加文件夹(含 {len(xmls)} 个xml): {p}")
            elif os.path.isfile(p):
                if p.lower().endswith(".xml"):
                    if self._add_one(p):
                        added += 1
                else:
                    self._log(f"跳过非xml文件: {p}")
            else:
                self._log(f"路径不存在: {p}")
        self._set_status(f"当前输入 {len(self.inputs)} 个 xml。")

    def _add_one(self, path):
        path = os.path.abspath(path)
        if path in self.inputs:
            return False
        self.inputs.append(path)
        self.listbox.insert("end", path)
        return True

    def _clear_inputs(self):
        self.inputs.clear()
        self.listbox.delete(0, "end")
        self._set_status("已清空输入列表。")

    def _remove_selected(self):
        """删除列表中选中的条目(支持多选，也可用 Delete 键)。"""
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showinfo("提示", "请先在列表中选中要删除的项。")
            return
        # 从后往前删，避免索引错位
        for idx in sorted(sel, reverse=True):
            self.listbox.delete(idx)
            del self.inputs[idx]
        self._set_status(f"已删除 {len(sel)} 项；当前输入 {len(self.inputs)} 个 xml。")

    def _pick_files(self):
        files = filedialog.askopenfilenames(
            title="选择 XML 文件",
            filetypes=[("XML 文件", "*.xml"), ("所有文件", "*.*")])
        if files:
            self._add_paths(list(files))

    def _pick_folder(self):
        folder = filedialog.askdirectory(title="选择包含 XML 的文件夹")
        if folder:
            self._add_paths([folder])

    def _pick_out_dir(self):
        d = filedialog.askdirectory(title="选择输出目录",
                                    initialdir=self.out_dir)
        if d:
            self.out_dir = d
            self.out_var.set(d)

    def _on_mark_toggle(self):
        """勾选"加标记"时启用标记输入框，取消时禁用。"""
        self.mark_entry.config(state="normal" if self.mark_var.get() else "disabled")

    # ----------------------------------------------------------- 拖拽回调
    def _on_drop(self, event):
        self.drop_lbl.config(bg=DROP_COLOR_NORMAL)
        paths = parse_drop_paths(event.data)
        self._add_paths(paths)

    def _on_drag_enter(self, event):
        self.drop_lbl.config(bg=DROP_COLOR_HOVER)

    def _on_drag_leave(self, event):
        self.drop_lbl.config(bg=DROP_COLOR_NORMAL)

    # ------------------------------------------------------------- 执行转换
    def _start(self):
        if not self.inputs:
            messagebox.showinfo("提示", "请先拖入或选择 XML 文件。")
            return
        self.btn_start.config(state="disabled")
        self._log("=" * 60)
        self._log(f"开始转换：{len(self.inputs)} 个文件 -> {self.out_dir}")
        threading.Thread(target=self._worker, daemon=True).start()
        self.after(150, self._poll)

    def _worker(self):
        """后台线程：调用引擎处理所有输入。结果通过队列回传主线程。"""
        try:
            mark = self.mark_text.get().strip() if self.mark_var.get() else ""
            total, anomalies, outputs, list_paths = eng.transform_paths(
                list(self.inputs), self.out_dir, mark=mark)
            self._q.put(("done", (total, anomalies, outputs, list_paths)))
        except Exception as e:  # 捕获一切异常，回传给主线程展示，避免静默崩溃
            self._q.put(("error", f"{e}\n{traceback.format_exc()}"))

    def _poll(self):
        try:
            kind, payload = self._q.get_nowait()
        except queue.Empty:
            self.after(150, self._poll)
            return
        if kind == "done":
            total, anomalies, outputs, list_paths = payload
            self._log(f"完成。转换(聚水潭) {total['transformed']} 个 | "
                      f"需手动 {total['anomaly']} | 无需改 {total['unchanged']} | "
                      f"跳过(非聚水潭) {total['out_of_scope']}")
            self._log(f"输出文件 {len(outputs)} 个，目录：{self.out_dir}")
            if list_paths:
                for lp in list_paths:
                    self._log(f"已生成清单：{lp}")
                messagebox.showinfo("转换完成",
                                    f"完成。有 {len(anomalies)} 个弹窗类元素需手动重捕获，"
                                    f"已生成 {len(list_paths)} 个清单文件（见输出目录）。")
            else:
                messagebox.showinfo("转换完成", "全部完成，无需手动重捕获的弹窗元素。")
        else:
            self._log(f"出错：{payload}")
            messagebox.showerror("转换出错", str(payload))
        self.btn_start.config(state="normal")

    # --------------------------------------------------------------- 辅助
    def _open_out_dir(self):
        try:
            os.makedirs(self.out_dir, exist_ok=True)
            os.startfile(self.out_dir)   # Windows 资源管理器打开
        except Exception as e:
            messagebox.showerror("打开失败", str(e))

    def _log(self, msg):
        self.log.config(state="normal")
        self.log.insert("end", str(msg) + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def _set_status(self, msg):
        self.drop_var.set(msg + "\n\n把 .xml 文件 或 文件夹 拖到这里（或用下方按钮选择）")


def main():
    app = ConverterApp()
    app.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # .pyw 无控制台，出错时弹框显示，便于远程排查
        try:
            tk.Tk().withdraw()
            messagebox.showerror("启动失败", traceback.format_exc())
        except Exception:
            pass
        raise
