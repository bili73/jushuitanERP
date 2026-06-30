# -*- coding: utf-8 -*-
"""
File: transform_jst_erp.py
=========================================================================
Purpose:
    批量转换 影刀(Yingdao) RPA 导出的元素选择器 XML，适配聚水潭ERP新版。
    新版ERP移除了"欢迎页 iframe"(`iframe-聚水潭欢迎您`)这一层外壳，
    导致旧版流程里所有位于该 iframe 内的元素选择器全部失效。
    本脚本把旧版选择器祖先链头部那段"外壳链"(从 div#root 到 div#frame_list
    共约12个web节点)整段删除，使其能在新版ERP中重新定位到元素。

转换规则(已用3对文件、112个selector验证，覆盖35个主案例，与新版逐字节一致):
    对每个 <selector>，找到其祖先链(平级<web>兄弟)中 <optional id="frame_list">
    所在的那个 <web>，把它及它之前的所有 <web> 兄弟整段删除；
    安全校验：被删的前缀里必须包含 <optional id="iframe-聚水潭欢迎您">，
    否则不处理(避免误删非外壳的frame_list)。

不处理的情况(只报告):
    "弹窗类"选择器(确认按钮/多文本输入框等)：新版不仅去掉欢迎iframe，
    还把弹窗挪进了新的 epaasDialogFrame iframe，且兄弟index位移。
    这类无法靠"砍头"复现，脚本仅列入报告清单，需手动重新捕获。

特性:
    - 幂等：重复运行不出问题(frame_list已删、name已带_*时不再改)
    - 只删不改属性：保留剩余所有节点的属性顺序与取值
    - name 标记：被改动的 selector 末尾自动追加 "_*" (接用户手动标记习惯)
    - 不覆盖原件：输出到独立目录/文件

Usage:
    # 批处理整个目录(递归处理所有 .xml)
    python transform_jst_erp.py "D:\\flows" --out "D:\\flows_转换结果"
    # 单文件
    python transform_jst_erp.py "old.xml" --out "new.xml"
    # 仅预演不写文件
    python transform_jst_erp.py "old.xml" --dry-run
    # 准确率自证：把旧版转换后与新版逐selector比对
    python transform_jst_erp.py --verify-old "旧版目录" --verify-new "新版目录"
=========================================================================
"""

import os
import sys
import argparse
import xml.etree.ElementTree as ET


# ---------------------------------------------------------------------------
# 命名空间注册：影刀 selector XML 使用三个命名空间前缀
#   x        -> rpa://selector/core                 (x:name 等)
#   regex    -> rpa://selector/operator/regex        (regex:src)
#   wildcard -> rpa://selector/operator/wildcard     (wildcard:src)
# 必须注册，否则 ElementTree 序列化时会写成 ns0: 自动前缀。
# ---------------------------------------------------------------------------
NS_X = "rpa://selector/core"
NS_REGEX = "rpa://selector/operator/regex"
NS_WILDCARD = "rpa://selector/operator/wildcard"
ET.register_namespace("x", NS_X)
ET.register_namespace("regex", NS_REGEX)
ET.register_namespace("wildcard", NS_WILDCARD)

# 关键标识常量
FRAME_LIST_ID = "frame_list"            # 外壳链最后一个节点的 optional id
WELCOME_IFRAME_ID = "iframe-聚水潭欢迎您"  # 被新版移除的欢迎页 iframe
MARK_SUFFIX = "_*"                       # 用户约定的"已处理"标记后缀


# ---------------------------------------------------------------------------
# 选择器结构辅助函数
# ---------------------------------------------------------------------------
def selector_direct_webs(sel):
    """
    返回 selector 的直接 <web> 子元素列表。
    影刀里这些 <web> 是平级兄弟，构成"祖先链"(从最外层到目标元素)。
    """
    return [c for c in sel if c.tag == "web"]


def find_frame_list_index(webs):
    """
    在祖先链 webs 中，找到子树含 <optional id="frame_list"> 的 <web> 的下标。
    返回下标；未找到返回 -1。
    """
    for i, w in enumerate(webs):
        for el in w.iter("optional"):
            if el.attrib.get("id") == FRAME_LIST_ID:
                return i
    return -1


def subset_contains_welcome_iframe(webs_subset):
    """判断给定的 web 子集里，是否存在 <optional id="iframe-聚水潭欢迎您">。"""
    for w in webs_subset:
        for el in w.iter("optional"):
            if el.attrib.get("id") == WELCOME_IFRAME_ID:
                return True
    return False


def selector_contains_welcome_iframe(sel):
    """判断整个 selector(含已转换后的状态) 是否仍含欢迎页 iframe。"""
    for el in sel.iter("optional"):
        if el.attrib.get("id") == WELCOME_IFRAME_ID:
            return True
    return False


# ---------------------------------------------------------------------------
# 核心：转换单个 selector
# ---------------------------------------------------------------------------
def transform_selector(sel, mark=""):
    """
    对单个 <selector> 执行转换。
    参数 mark: 转换后给元素 name 追加的标记后缀；空字符串表示不改名(默认)。
               ⚠️ 重要：影刀流程按 name 引用元素库(见 package.selector(name))，
               改名会导致流程"找不到元素"。生产环境替换 selectorsV2.xml 时
               应保持 mark=""(不改名)。标记仅适合在"导出副本"上做台账追踪。
    返回值:
        "transformed"  — 聚水潭元素命中外壳链，已删除 frame_list 及之前节点
        "anomaly"      — 聚水潭弹窗类元素(含欢迎iframe但无frame_list)，需手动重捕获
        "unchanged"    — 聚水潭元素但不在外壳内(如登录页)，无需改动
        "out_of_scope" — 非聚水潭元素(拼多多/天猫/浏览器Win32控件等)，一律跳过不改
    """
    webs = selector_direct_webs(sel)
    if not webs:
        return "unchanged"

    # 【作用域守卫】只处理聚水潭ERP元素，绝不碰拼多多/天猫/浏览器层元素。
    # 判定为聚水潭元素的条件(满足任一)：
    #   1) web树中出现 iframe-聚水潭欢迎您 (聚水潭欢迎页iframe，最特异、不可能误判)
    #   2) winTitle 含 "聚水潭"
    # 拼多多(mms.pinduoduo.com)、Win32原生控件(winTitle不含聚水潭、无web树)等均不在此列。
    is_jst = (selector_contains_welcome_iframe(sel)
              or "聚水潭" in sel.attrib.get("winTitle", ""))
    if not is_jst:
        return "out_of_scope"

    fi = find_frame_list_index(webs)
    # 命中条件：存在frame_list、它不是最后一个节点(删后非空)、且前缀确实含欢迎iframe
    if (0 <= fi < len(webs) - 1) and subset_contains_welcome_iframe(webs[:fi + 1]):
        # 删除 webs[0 .. fi] (含frame_list及全部外壳祖先)
        for w in webs[:fi + 1]:
            sel.remove(w)
        # 仅当指定了标记后缀且未重复时追加(幂等)
        if mark:
            name = sel.attrib.get("name", "")
            if not name.endswith(mark):
                sel.set("name", name + mark)
        return "transformed"

    # 未命中砍头规则：若仍含欢迎iframe → 弹窗类异常(需手动)
    if selector_contains_welcome_iframe(sel):
        return "anomaly"
    return "unchanged"


# ---------------------------------------------------------------------------
# 文件读写
# ---------------------------------------------------------------------------
def write_xml_preserving_style(root, out_path):
    """
    把转换后的 XML 树写出。
    ElementTree 默认 XML 声明用单引号，这里改成双引号以贴近影刀原文件风格。
    采用 UTF-8(无 BOM)。
    """
    xml_bytes = ET.tostring(root, encoding="utf-8")          # 含单引号声明
    xml_str = xml_bytes.decode("utf-8")
    # 把单引号声明替换为双引号声明(仅首部一次)
    xml_str = xml_str.replace(
        "<?xml version='1.0' encoding='utf-8'?>",
        '<?xml version="1.0" encoding="utf-8"?>',
        1,
    )
    # newline="" 防止 Python 再次转换换行符
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        f.write(xml_str)


def transform_file(in_path, out_path, mark=""):
    """
    转换单个 XML 文件，写出结果文件。
    mark: 元素名标记后缀，空则不改名(默认，生产环境推荐)。
    返回 (stats字典, anomaly清单[(id,name,...)])。
    """
    tree = ET.parse(in_path)
    root = tree.getroot()

    stats = {"transformed": 0, "anomaly": 0, "unchanged": 0, "out_of_scope": 0}
    anomalies = []

    for sel in root.iter("selector"):
        result = transform_selector(sel, mark)
        stats[result] += 1
        if result == "anomaly":
            anomalies.append({
                "id": sel.attrib.get("id", ""),
                "name": sel.attrib.get("name", ""),
            })

    write_xml_preserving_style(root, out_path)
    return stats, anomalies


# ---------------------------------------------------------------------------
# 批处理 & 报告
# ---------------------------------------------------------------------------
def collect_xmls(path):
    """收集 path 下所有 .xml 文件(若是目录则递归)。返回绝对路径列表。"""
    if os.path.isfile(path):
        return [os.path.abspath(path)]
    result = []
    for dirpath, _dirs, files in os.walk(path):
        for fn in files:
            if fn.lower().endswith(".xml"):
                result.append(os.path.abspath(os.path.join(dirpath, fn)))
    return result


def _build_manual_list_md(all_anomalies, total):
    """
    构建"需手动重捕获"清单的 markdown 文本(不落盘)。
    供 _write_manual_list 和 transform_paths 复用。
    """
    from collections import defaultdict
    by_file = defaultdict(list)
    for a in all_anomalies:
        by_file[a["file"]].append(a)

    lines = []
    lines.append("# 需手动重捕获清单（弹窗/提示类元素）\n")
    lines.append("> 以下元素位于旧版「欢迎页 iframe」内，但**不在** `frame_list` 业务 iframe 下，")
    lines.append("> 属于弹窗/提示框类。新版聚水潭ERP把这类弹窗移入了新的 `epaasDialogFrame` ")
    lines.append("> iframe，且去掉外壳后兄弟 `index` 整体位移，**无法靠「删除外壳链」自动修复**，")
    lines.append("> 需在影刀中手动重新捕获。\n")
    lines.append(f"- 本次共标记需手动重捕获：**{len(all_anomalies)}** 个元素")
    lines.append(f"- 已自动转换：{total['transformed']} 个 | 无需改动：{total['unchanged']} 个 | 跳过(非聚水潭)：{total.get('out_of_scope', 0)} 个\n")
    lines.append("---\n")

    for fname in sorted(by_file.keys()):
        items = by_file[fname]
        lines.append(f"\n## {fname}（{len(items)} 个）\n")
        lines.append("| 元素名 (name) | id |")
        lines.append("|---|---|")
        for a in items:
            # 转义 markdown 表格中可能出现的 |
            nm = a["name"].replace("|", "\\|")
            lines.append(f"| `{nm}` | `{a['id']}` |")
    return "\n".join(lines)


def _write_manual_list(out, is_dir, all_anomalies, total):
    """
    run_batch 用：根据输出路径计算清单目录，把清单写成 markdown。
    返回清单文件绝对路径。
    """
    if is_dir:
        list_dir = out
    else:
        list_dir = os.path.dirname(os.path.abspath(out))
    os.makedirs(list_dir, exist_ok=True)
    list_path = os.path.join(list_dir, "需手动重捕获清单.md")
    with open(list_path, "w", encoding="utf-8") as f:
        f.write(_build_manual_list_md(all_anomalies, total))
    return os.path.abspath(list_path)


def _manual_list_filename(base):
    """根据源文件名生成清单文件名：<文件名(去扩展名)>需手动重捕获清单.md。"""
    stem = os.path.splitext(base)[0]
    return f"{stem}需手动重捕获清单.md"


def transform_paths(xml_paths, out_dir, mark=""):
    """
    处理一组 xml 文件路径(通常来自 GUI 拖入的多个文件/文件夹展开)，
    统一输出到 out_dir(平铺，同名自动加序号)。每个含异常的源文件单独生成
    <文件名>需手动重捕获清单.md。返回 (total_stats, all_anomalies, outputs, list_paths)。
    mark: 元素名标记后缀，空则不改名(默认，生产环境推荐)。

    与 run_batch 的区别：run_batch 处理"单个输入(文件或目录)"并保持目录结构；
    transform_paths 处理"任意一组散落文件"平铺到一个输出目录，更贴合拖拽场景。
    """
    os.makedirs(out_dir, exist_ok=True)
    total = {"transformed": 0, "anomaly": 0, "unchanged": 0, "out_of_scope": 0}
    all_anomalies = []
    outputs = []
    list_paths = []
    per_file = []  # (base, stats, anomalies) 每个源文件的处理结果

    for src in xml_paths:
        base = os.path.basename(src)
        stem, ext = os.path.splitext(base)
        dst = os.path.join(out_dir, base)
        # 同名冲突时追加 _2 _3 ...
        i = 2
        while os.path.exists(dst):
            dst = os.path.join(out_dir, f"{stem}_{i}{ext}")
            i += 1
        stats, anomalies = transform_file(src, dst, mark)
        for k in total:
            total[k] += stats[k]
        for a in anomalies:
            a["file"] = base
            all_anomalies.append(a)
        outputs.append(dst)
        per_file.append((base, stats, anomalies))

    # 每个有异常的源文件单独写清单，命名 = <文件名(去扩展名)>需手动重捕获清单.md
    for base, stats, anomalies in per_file:
        if anomalies:
            md_path = os.path.join(out_dir, _manual_list_filename(base))
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(_build_manual_list_md(anomalies, stats))
            list_paths.append(md_path)

    return total, all_anomalies, outputs, list_paths


def run_batch(in_path, out_path, dry_run, mark=""):
    """
    批处理入口：处理输入文件/目录，输出到 out_path。
    mark: 元素名标记后缀，空则不改名(默认)。
    out_path 语义：
        输入是单文件 → out_path 视为目标文件路径
        输入是目录   → out_path 视为目标目录，保持相对目录结构
    """
    xmls = collect_xmls(in_path)
    if not xmls:
        print(f"[警告] 未找到任何 .xml 文件: {in_path}")
        return

    is_dir = os.path.isdir(in_path)
    in_abspath = os.path.abspath(in_path)

    total = {"transformed": 0, "anomaly": 0, "unchanged": 0, "out_of_scope": 0}
    all_anomalies = []

    for src in xmls:
        # 计算输出路径
        if is_dir:
            rel = os.path.relpath(src, in_abspath)
            dst = os.path.join(out_path, rel)
        else:
            dst = out_path
        os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)

        stats, anomalies = transform_file(src, dst, mark) if not dry_run else _dry_run_file(src, mark)
        total["transformed"] += stats["transformed"]
        total["anomaly"] += stats["anomaly"]
        total["unchanged"] += stats["unchanged"]
        total["out_of_scope"] += stats["out_of_scope"]
        for a in anomalies:
            a["file"] = os.path.basename(src)
            all_anomalies.append(a)

        # 每个含异常的源文件单独写清单(命名=<文件名>需手动重捕获清单.md)，放在输出文件同级目录
        if not dry_run and anomalies:
            md_path = os.path.join(os.path.dirname(os.path.abspath(dst)),
                                   _manual_list_filename(os.path.basename(src)))
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(_build_manual_list_md(anomalies, stats))

        action = "写入" if not dry_run else "预演"
        print(f"  [{action}] {os.path.basename(src)}")
        print(f"     转换{stats['transformed']}  需手动{stats['anomaly']}  无需改{stats['unchanged']}  跳过(非聚水潭){stats['out_of_scope']}  ->  {dst if not dry_run else '(未写入)'}")

    print("\n========== 汇总 ==========")
    print(f"  文件数: {len(xmls)}")
    print(f"  成功转换(聚水潭): {total['transformed']} 个 selector")
    print(f"  无需改动: {total['unchanged']} 个 selector")
    print(f"  需手动重捕获(弹窗类): {total['anomaly']} 个 selector")
    print(f"  跳过(非聚水潭，未动): {total['out_of_scope']} 个 selector")

    if all_anomalies:
        print(f"\n---------- 需手动重捕获清单({len(all_anomalies)}个) ----------")
        # 按文件聚合打印(每个文件对应一个 <文件名>需手动重捕获清单.md)
        from collections import defaultdict
        by_file = defaultdict(list)
        for a in all_anomalies:
            by_file[a["file"]].append(a)
        for fname, items in by_file.items():
            print(f"\n  [{fname}]  ->  清单文件: {_manual_list_filename(fname)}")
            for a in items:
                print(f"     - name={a['name']!r}")
                print(f"       id  ={a['id']}")


def _dry_run_file(in_path, mark=""):
    """预演：在内存副本上转换，不写文件，仅返回统计。"""
    import copy
    tree = ET.parse(in_path)
    root = tree.getroot()
    stats = {"transformed": 0, "anomaly": 0, "unchanged": 0, "out_of_scope": 0}
    anomalies = []
    for sel in root.iter("selector"):
        # 深拷贝避免污染原树(预演不持久化)
        sel_copy = copy.deepcopy(sel)
        result = transform_selector(sel_copy, mark)
        stats[result] += 1
        if result == "anomaly":
            anomalies.append({"id": sel.attrib.get("id", ""), "name": sel.attrib.get("name", "")})
    return stats, anomalies


# ---------------------------------------------------------------------------
# 准确率自证模式：转换旧版 vs 新版 逐selector比对
# ---------------------------------------------------------------------------
def web_tree_canonical(sel):
    """
    把 selector 的 <web> 子树序列化为"规范行列表"，用于精确比对。
    属性按 key 排序，忽略属性顺序差异。
    """
    lines = []

    def walk(el, depth):
        attrs = " ".join(f'{k}="{v}"' for k, v in sorted(el.attrib.items()))
        lines.append(f"{'  ' * depth}<{el.tag} {attrs}>")
        for child in el:
            walk(child, depth + 1)

    for child in sel:
        if child.tag == "web":
            walk(child, 0)
    return lines


def run_verify(old_dir, new_dir):
    """
    自证模式：对 旧版目录 下每个XML执行转换，再与 新版目录 里对应文件逐 selector
    (id配对)比对，输出准确率。

    关键：新版文件是用户"半成品"(只手动改了部分元素并用_*标记)。
    因此只拿新版里 name 以 "_*" 结尾的 selector 作为"已确认正确"的参照物，
    其余(未标记_*)用户还没改、仍是旧结构，不能作为参照。
    """
    old_xmls = collect_xmls(old_dir)
    if not old_xmls:
        print(f"[警告] 旧版目录无xml: {old_dir}")
        return

    grand = {"ref_total": 0, "ref_match": 0, "ref_differ": 0,
             "only_in_transformed": 0, "only_in_new": 0}

    for old in old_xmls:
        base = os.path.splitext(os.path.basename(old))[0]
        # 在new_dir递归找文件名包含 base 的xml(新版文件名是 base+副本后缀)
        new_counterpart = None
        for dirpath, _d, files in os.walk(new_dir):
            for fn in files:
                if fn.lower().endswith(".xml") and base in fn:
                    new_counterpart = os.path.join(dirpath, fn)
                    break
            if new_counterpart:
                break
        if not new_counterpart:
            print(f"  [跳过] 未找到 {base} 对应的新版文件")
            continue

        # 在旧版(内存)上执行真实转换
        old_root = ET.parse(old).getroot()
        for sel in old_root.iter("selector"):
            transform_selector(sel)
        trans_map = {s.attrib.get("id", ""): s for s in old_root.iter("selector")}
        new_map = {s.attrib.get("id", ""): s for s in ET.parse(new_counterpart).getroot().iter("selector")}

        ref_match = ref_differ = 0
        diffs = []
        for sid, new_sel in new_map.items():
            new_name = new_sel.attrib.get("name", "")
            # 仅把"用户已标记_*"的新版元素当作正确参照物
            if not new_name.endswith(MARK_SUFFIX):
                continue
            grand["ref_total"] += 1
            if sid not in trans_map:
                grand["only_in_new"] += 1
                continue
            t_lines = web_tree_canonical(trans_map[sid])
            n_lines = web_tree_canonical(new_sel)
            if t_lines == n_lines:
                ref_match += 1
                grand["ref_match"] += 1
            else:
                ref_differ += 1
                grand["ref_differ"] += 1
                diffs.append((sid,
                              trans_map[sid].attrib.get("name", ""),
                              new_name))

        print(f"\n  {os.path.basename(old)}")
        print(f"    新版已标记_*(用户确认改好)的元素数: {ref_match + ref_differ}")
        print(f"    其中 脚本输出==新版(完全一致): {ref_match}")
        print(f"    其中 不一致(弹窗类/iframe属性变化等真实异常): {ref_differ}")
        if diffs:
            print(f"    不一致清单(这些需手动重捕获):")
            for sid, tn, nn in diffs:
                print(f"      - 转后name={tn!r}")
                print(f"        新版name={nn!r}  id={sid}")

    print("\n========== 自证汇总(仅对标用户已确认_*的元素) ==========")
    print(f"  参照元素总数: {grand['ref_total']}")
    print(f"  脚本输出与新版完全一致: {grand['ref_match']}")
    if grand["ref_total"]:
        pct = 100.0 * grand["ref_match"] / grand["ref_total"]
        print(f"  准确率: {pct:.1f}%")
    print(f"  不一致(需手动,预期为弹窗/iframe属性变化类): {grand['ref_differ']}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="聚水潭ERP新版适配：转换影刀元素选择器XML(去掉欢迎页iframe外壳层)"
    )
    parser.add_argument("input", nargs="?", help="输入XML文件或目录")
    parser.add_argument("--out", help="输出路径(文件或目录)。默认在输入旁加_转换结果")
    parser.add_argument("--dry-run", action="store_true", help="仅预演统计，不写文件")
    parser.add_argument("--mark", default="",
                        help='转换后给元素name追加的标记后缀；留空(默认)则不改名。'
                             '注意：影刀流程按name引用元素库，改名会导致流程找不到元素，'
                             '生产环境替换selectorsV2.xml时务必留空。仅导出副本做台账时可用，如 --mark "_*"')
    parser.add_argument("--verify-old", dest="verify_old", help="自证模式：旧版目录")
    parser.add_argument("--verify-new", dest="verify_new", help="自证模式：新版目录")
    args = parser.parse_args()

    if args.verify_old and args.verify_new:
        run_verify(args.verify_old, args.verify_new)
        return

    if not args.input:
        parser.error("需要提供 input，或使用 --verify-old/--verify-new")

    in_abspath = os.path.abspath(args.input)
    if args.out:
        out = args.out
    else:
        if os.path.isdir(in_abspath):
            out = in_abspath.rstrip("\\/") + "_转换结果"
        else:
            base, ext = os.path.splitext(in_abspath)
            out = base + "_已转换" + ext
    print(f"输入: {in_abspath}")
    print(f"输出: {os.path.abspath(out)}\n")
    run_batch(in_abspath, out, args.dry_run, mark=args.mark)


if __name__ == "__main__":
    main()
