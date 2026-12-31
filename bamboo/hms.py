"""HMS error code decoder and compact offline zh/EN description table."""

from __future__ import annotations

from typing import Any

# Routine status codes that are not actual faults
HMS_STATUS_CODES = frozenset({
    "0C00-0300-0003-000B",
})

SEVERITY_MAP = {
    1: "fatal",
    2: "serious",
    3: "common",
    4: "info",
}

MODULE_MAP = {
    0x03: ("运动控制", "MC"),
    0x05: ("主板", "Mainboard"),
    0x07: ("AMS", "AMS"),
    0x08: ("工具头", "Toolhead"),
    0x0C: ("视觉/摄像头", "XCam"),
}

# Common Bambu Lab HMS error codes (offline zh/EN lookup)
COMMON_HMS: dict[str, tuple[str, str]] = {
    "0300-0100-0001-0007": ("热床温度异常，传感器可能开路", "Heatbed temp abnormal; sensor open"),
    "0300-0200-0001-0001": ("热床加热异常", "Heatbed heating abnormal"),
    "0300-0600-0001-0002": ("电机 A 短路或驱动异常", "Motor-A short circuit / driver error"),
    "0300-0A00-0001-0001": ("Z 轴归零失败或受阻", "Z-axis homing failed or blocked"),
    "0300-0D00-0001-000B": ("喷嘴裹料或热床上有异物", "Nozzle blob or foreign object on bed"),
    "0300-1000-0002-0001": ("工具头前盖脱落", "Toolhead front cover fell off"),
    "0300-1200-0002-0001": ("热端散热风扇转速异常", "Hotend cooling fan speed abnormal"),
    "0300-4000-0002-0004": ("检测到电机丢步", "Motor step loss detected"),
    "0500-0500-0001-0007": ("MQTT 控制命令鉴权失败（需开发者模式）", "MQTT command auth failed (Developer Mode)"),
    "0700-0100-0002-0002": ("AMS 通信异常", "AMS communication abnormal"),
    "0700-2000-0002-0001": ("AMS 进料受阻，请检查耗材路径", "AMS failed to feed filament"),
    "0700-2000-0002-0002": ("AMS 退料受阻，请检查料盘", "AMS failed to pull back filament"),
    "0700-2000-0002-0004": ("AMS 槽位耗材用尽，请装入新耗材", "AMS slot filament runout"),
    "0700-2100-0002-0001": ("AMS 槽位耗材缠绕或卡料", "AMS filament tangled or stuck"),
    "0700-4000-0002-0001": ("外挂料盘耗材用尽", "External spool filament runout"),
    "0700-8000-0002-0001": ("AMS 辅助送料电机过载", "AMS assist motor overloaded"),
    "0800-0100-0001-0001": ("喷嘴温度异常，热敏电阻故障", "Nozzle temp abnormal / thermistor fault"),
    "0800-0200-0001-0001": ("喷嘴加热异常", "Nozzle heating abnormal"),
    "0800-0300-0001-0002": ("挤出机电机过载或喷嘴堵塞", "Extruder overloaded / nozzle clogged"),
    "0800-4000-0002-0001": ("切刀卡住，请检查切刀手柄", "Filament cutter stuck"),
    "0C00-0300-0002-0001": ("检测到炒面/打印失败", "Spaghetti / print failure detected"),
    "0C00-0300-0002-0002": ("首层缺陷检测告警", "First layer defect detected"),
    "0C00-0300-0002-000C": ("打印板与切片设置不匹配", "Build plate mismatch"),
}


def format_hms_code(attr: int, code: int) -> str:
    a1 = (attr >> 16) & 0xFFFF
    a2 = attr & 0xFFFF
    c1 = (code >> 16) & 0xFFFF
    c2 = code & 0xFFFF
    return f"{a1:04X}-{a2:04X}-{c1:04X}-{c2:04X}"


def decode_hms_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    try:
        attr = int(entry.get("attr", 0))
        code = int(entry.get("code", 0))
    except (TypeError, ValueError):
        return None
    if attr == 0 and code == 0:
        return None
    raw = format_hms_code(attr, code)
    if raw in HMS_STATUS_CODES:
        return None
    sev_num = (code >> 16) & 0xFFFF
    severity = SEVERITY_MAP.get(sev_num, "info")
    mod_num = (attr >> 24) & 0xFF
    mod_zh, mod_en = MODULE_MAP.get(mod_num, ("系统", "System"))
    desc = COMMON_HMS.get(raw)
    if desc:
        text_zh, text_en = desc
    else:
        text_zh = f"{mod_zh}告警（详见拓竹 Wiki）"
        text_en = f"{mod_en} alert (see Bambu Wiki)"
    wiki_slug = raw.replace("-", "_")
    return {
        "code": f"HMS_{raw}",
        "raw": raw,
        "severity": severity,
        "module_zh": mod_zh,
        "module_en": mod_en,
        "text_zh": text_zh,
        "text_en": text_en,
        "wiki": f"https://wiki.bambulab.com/en/x1/troubleshooting/hmscode/{wiki_slug}",
    }
