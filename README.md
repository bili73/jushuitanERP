# 聚水潭 ERP 元素转换工具（新版适配）

> ⚠️ 只支持 **影刀 5.21** 导出的元素选择器 XML。

聚水潭 ERP 新版移除了「欢迎页 iframe」(`iframe-聚水潭欢迎您`) 这一层外壳，导致影刀 RPA 流程里所有位于该 iframe 内的元素选择器全部失效。本工具自动把旧版选择器里那段被移除的「外壳链」删掉，让流程在新版 ERP 里重新定位到元素。

## 下载使用（普通用户）

1. 直接下载本仓库根目录的 **`聚水潭元素转换工具.exe`**（Windows，免安装，内含 Python 运行环境）。
2. 双击运行 → 弹出窗口。
3. 把影刀导出的 XML 文件/文件夹 **拖进窗口**（或点「选择文件」）。
4. 点 **▶ 开始转换**。
5. 完成后点「打开输出目录」：
   - 转换好的 XML → 导入影刀 / 覆盖回 `selectorsV2.xml`。
   - `<文件名>需手动重捕获清单.md` → 照着在影刀里手动重捕获弹窗类元素。

> 首次启动稍慢 2~3 秒（单文件 exe 需先解压到临时目录）。若 Windows 弹 SmartScreen，点「更多信息」→「仍要运行」。

## 工具特性

- **只改聚水潭元素**：自动跳过拼多多、天猫、浏览器 Win32 控件等非聚水潭元素（报告里单列「跳过(非聚水潭)」）。
- **默认不改元素名**：影刀流程按 `name` 引用元素库，改名会断流程，所以默认保持原名。（如需在「导出副本」上做台账标记，可勾选「给转换后的元素名加标记」并自定义标记。）
- **幂等**：重复运行安全，已转换的元素不会再动。
- **弹窗类自动列清单**：确认按钮、多文本输入框等弹窗元素（新版被挪进新的 `epaasDialogFrame` iframe）无法靠删外壳自动修复，会自动生成 `<文件名>需手动重捕获清单.md`，需在影刀里手动重新捕获。

## 转换原理

影刀 selector 里 `<web>` 是平级兄弟（祖先链，外→内），每个 web 内一个 `<optional>`。旧版在欢迎 iframe 内的元素，祖先链头部都拖着固定的 12 节点外壳链：

```
div#root → div → div → div → div#content → div → div.tabcontent
   → div → iframe#iframe-聚水潭欢迎您 → form#form1 → div#main → div#frame_list
```

工具找到 `<optional id="frame_list">` 所在的 `<web>`，把它及之前的所有 `<web>` 兄弟整段删除，保留下一个业务节点起往后的内容。安全校验：被删前缀必须含 `iframe-聚水潭欢迎您`，确保只动聚水潭元素。

## 替换回影刀（本地元素库）

影刀每个应用的元素库存在：

```
%LOCALAPPDATA%\ShadowBot\users\{用户UUID}\apps\{应用ID}\xbot_robot\selectorsV2.xml
```

格式与本工具的输出一致，可直接覆盖（务必：先完全退出影刀、先备份原文件、确认是本地应用而非云端应用）。

## 源码

- `transform_jst_erp.py` —— 核心引擎（转换逻辑、命令行、清单生成）。
- `转换工具.pyw` —— tkinter 拖拽 GUI 窗口。

### 命令行用法（不开 GUI）

```powershell
# 批处理整个目录
python transform_jst_erp.py "流程目录" --out "输出目录"
# 单文件
python transform_jst_erp.py "old.xml" --out "new.xml"
# 预演(不写文件)
python transform_jst_erp.py "old.xml" --dry-run
# 给元素名加自定义标记(仅导出副本做台账时用，生产替换不要加)
python transform_jst_erp.py "old.xml" --out "new.xml" --mark "_*"
```

### 重新打包 exe

需要 Python 3.8+，并安装依赖：

```powershell
python -m pip install pyinstaller tkinterdnd2
python -m PyInstaller --noconfirm --windowed --onefile --name "聚水潭元素转换工具" --collect-all tkinterdnd2 "转换工具.pyw"
```

产物在 `dist/聚水潭元素转换工具.exe`。
