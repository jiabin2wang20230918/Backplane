"""两个站点的下单表单长什么样：标签、选项文字、哪些要由使用者决定。

2026-12-25 用未登录的空白浏览器对照公开页面核过 PCB 表单的标签和选项（见 README「页面依据」）；标了“未核实”的是登录或上传之后才出现的部分。
只写页面上一模一样的选项。没有完全对应的不收进来，计划会把它列为由使用者选择。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

_YES_NO = {True: "Yes", False: "No"}
_THICK = (0.4, 0.6, 0.8, 1.0, 1.2, 1.6, 2.0)

# 自动步骤绝不能碰的文字：提交、付款、推进流程、放行、取消、删除。计划生成时查一遍，点击前再查一遍。
FORBIDDEN = re.compile(r"提交|付款|支付|结算|购物车|下单|下一步|放行|取消|删除|生产稿|DFM|替料|submit|checkout|\bpay|\bcart\b|\bnext\b|\border\b|\bdelete\b|\bcancel|\bconfirm|\bprocess\b|production file", re.I)


@dataclass(frozen=True)
class Form:
    hosts: Tuple[str, ...]                      # 只在这些域名（及子域）上动手
    pcb_url: str
    smt_url: str
    fields: Dict[str, Tuple[str, Dict[Any, str]]]  # 选项键 → (页面标签, {值: 页面上的选项文字})
    ask: List[Tuple[str, str]]                  # PCB 表单里订单没有说明、必须由使用者决定的项：(页面标签, 说明)
    ask_multilayer: List[Tuple[str, str]]       # 四层及以上另加
    ask_smt: List[Tuple[str, str]]
    size_label: str
    size_unit_mm: float                         # 页面上的 1 是多少毫米
    dropdowns: Dict[str, Tuple[str, str]] = field(default_factory=dict)  # 页面标签 → (展开它的控件, 展开后的列表)
    smt_labels: Tuple[str, str] = ("", "")      # (贴片数量, 贴装面)
    sides: Dict[str, str] = field(default_factory=dict)


FORMS: Dict[str, Form] = {
    "cn": Form(
        hosts=("jlc.com", "jlc-smt.com"),
        # 站点首页自己的链接就这样写：plateType=1 直接选中 FR-4，不弹板材选择框
        pcb_url="https://pcb.jlc.com/newOrder/#/pcb/pcbPlaceOrder?plateType=1",
        smt_url="https://www.jlc-smt.com/order",
        fields={
            "kind": ("板材类别", {"pcb": "FR-4", "flex": "FPC软板", "hdi": "HDI盲埋孔板", "aluminum": "铝基板", "copper_core": "铜基板", "rogers": "罗杰斯高频板", "ptfe": "铁氟龙高频板"}),
            "layers": ("板子层数", {n: str(n) for n in (1, 2, 4, 6, 8, 10, 12)}),
            "qty": ("板子数量", {}),
            "thickness_mm": ("成品板厚", {t: f"{t:.1f}" for t in _THICK}),
            "color": ("阻焊颜色", {"green": "绿色", "red": "红色", "yellow": "黄色", "blue": "蓝色", "white": "白色"}),  # 黑色只有“哑黑色”，紫色是“嘉立创紫”，不替使用者认定
            "finish": ("焊盘喷镀", {"hasl": "有铅喷锡", "hasl_lead_free": "无铅喷锡", "enig": "沉金", "osp": "无铅OSP"}),
            "copper_oz": ("外层铜厚", {1: "1盎司", 2: "2盎司"}),  # 填好尺寸和数量之后才显示
            "castellated": ("半孔", {False: "不需要"}),  # 需要时还要说明是几边
            "gold_fingers": ("金(锡)手指斜边", {}),  # 问的是斜边，与有没有金手指不是一回事
            "panelized": ("", {}),  # 没有一一对应的项；拼板相关的几项由使用者填
            "assembled": ("是否SMT贴片", {True: "需要", False: "不需要"}),
        },
        ask=[("产品类型", "工业消费 / 航空 / 医疗"), ("确认生产稿", "是否先看生产稿再投产；会影响费用和交期"), ("拼板款数", "文件里有几款不同的板子"), ("阻焊覆盖", "过孔塞油 / 开窗 / 塞树脂等"),
             ("最小孔径/外径", "要按过孔外径选，订单里没有外径"), ("字符颜色", "丝印颜色"), ("锣边外形公差", "普锣或精锣"), ("板上加标志", "是否加客编或二维码"), ("是否开钢网", "是否另购钢网"),
             ("收货地址", "地址、快递、开票由你填写")],
        ask_multilayer=[("板材选项", "板材品牌与 TG 值"), ("层压顺序", "内层顺序要与源板一致"), ("需要阻抗", "是否控制阻抗、用哪种叠层")],
        ask_smt=[("产品类型", "经济型或标准型"), ("应用行业", "按实际用途"), ("确认DFM", "是否要你先确认 DFM"), ("确认钢网", "是否要你先确认钢网"), ("贴插焊点", "插件焊点间距"), ("匹配选型方式", "自助匹配或由嘉立创选型")],
        size_label="板子尺寸",
        size_unit_mm=10,  # 厘米
        dropdowns={"板子数量": (".pcbNumberLabel input", "#pcbNumberModal")},
        smt_labels=("贴片数量", "焊接层"),
        sides={"top": "只贴顶层", "bottom": "只贴底层", "both": "顶层、底层全贴"},
    ),
    "intl": Form(
        hosts=("jlcpcb.com",),
        pcb_url="https://cart.jlcpcb.com/quote",
        smt_url="",  # 贴片和 PCB 在同一张单里，没有单独的入口
        fields={
            "kind": ("Base Material", {"pcb": "FR-4", "flex": "Flex", "hdi": "HDI", "aluminum": "Aluminum", "copper_core": "Copper Core", "rogers": "Rogers", "ptfe": "PTFE Teflon"}),
            "layers": ("Layers", {n: str(n) for n in (1, 2, 4, 6, 8, 10, 12, 14, 16)}),
            "qty": ("PCB Qty", {}),
            "thickness_mm": ("PCB Thickness", {t: f"{t:.1f}mm" for t in _THICK}),
            "color": ("PCB Color", {c: c.capitalize() for c in ("green", "purple", "red", "yellow", "blue", "white", "black")}),
            "finish": ("Surface Finish", {"hasl": "HASL(with lead)", "hasl_lead_free": "LeadFree HASL", "enig": "ENIG", "osp": "OSP"}),
            "copper_oz": ("Outer Copper Weight", {1: "1 oz", 2: "2 oz"}),
            "castellated": ("Castellated Holes", _YES_NO),
            "gold_fingers": ("Gold Fingers", _YES_NO),
            "panelized": ("Delivery Format", {True: "Panel by Customer", False: "Single PCB"}),
            "assembled": ("PCB Assembly", {}),  # 是个开关，要先上传 Gerber；由使用者自己打开
        },
        ask=[("Product Type", "用途：工业消费 / 航空 / 医疗"), ("Different Design", "文件里有几款不同的板子"), ("Material Type", "板材品牌与 TG 值"), ("Silkscreen", "丝印颜色"), ("Via Covering", "过孔盖油 / 开窗 / 塞孔"),
             ("Via Plating Method", "过孔沉铜方式"), ("Min via hole size/diameter", "要按过孔外径选，订单里没有外径"), ("Board Outline Tolerance", "外形公差"), ("Confirm Production file", "是否先看生产稿再投产；会影响费用和交期"),
             ("Mark on PCB", "板上是否加编号或二维码")],
        ask_multilayer=[("Impedance Control", "是否控制阻抗、用哪种叠层；内层铜厚和层序也要核对")],
        ask_smt=[("PCBA Type", "Economic 或 Standard"), ("Tooling holes", "定位孔由谁加"), ("Confirm Parts Placement", "是否要你先确认贴片位置")],  # 未核实
        size_label="Dimensions",
        size_unit_mm=1,
        dropdowns={"PCB Qty": (".qtySelect", ".qty-select-list")},
        smt_labels=("PCBA Qty", "Assembly Side"),  # 未核实
        sides={"top": "Top Side", "bottom": "Bottom Side", "both": "Both Sides"},
    ),
}
