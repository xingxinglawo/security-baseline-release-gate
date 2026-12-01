from collections import defaultdict
from datetime import timedelta

from engine import moment

TITLE = "安全告警研判"
DESCRIPTION = "关联同资产告警，区分优先级、已验证维护和待复验事件。"
KINDS = {"agent_offline": "采集代理离线", "request_errors": "接口错误率告警", "service_restart": "服务重启"}
COLUMNS = ("首个事件", "资产", "类型", "状态", "来源", "事件数", "末次时间", "研判证据")
LEVELS = {"low", "medium", "high"}
STATES = ("优先处置", "待研判", "已核对维护", "复验通过")

def identifier(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("标识不能为空")
    return value

def incident_groups(events, window):
    unique = {}
    for event in events:
        key = identifier(event["id"])
        previous = unique.setdefault(key, event)
        if previous != event:
            raise ValueError(f"重复事件编号的内容冲突：{key}")

    groups = defaultdict(list)
    for event in sorted(unique.values(), key=lambda row: (moment(row["at"]), row["id"])):
        key = (identifier(event["asset"]), event["kind"])
        identifier(event["source"])
        if event["kind"] not in KINDS or event["level"] not in LEVELS:
            raise ValueError(f'事件类型或等级无效：{event["id"]}')
        current = groups[key]
        if not current or moment(event["at"]) - moment(current[-1][0]["at"]) >= window:
            current.append([])
        current[-1].append(event)
    return [group for series in groups.values() for group in series], len(unique)

def maintenance_for(events, changes):
    first, last = events[0], events[-1]
    if first["kind"] != "service_restart" or any(event["level"] != "low" for event in events):
        return None
    sources = {event["source"] for event in events}
    for change in changes:
        if (change["asset"] == first["asset"] and change["approved"] is True
                and change["performed"] is True and sources <= set(change["expected_sources"])
                and moment(change["start"]) <= moment(first["at"])
                and moment(last["at"]) < moment(change["end"])):
            return change["ticket"]
    return None

def recovery_for(record, last_at, sources):
    if not record:
        return False, ""
    if not record["evidence"].strip():
        return False, "已有复验记录，待补证据编号"
    if moment(record["at"]) <= last_at:
        return False, "复验时间早于或等于最后告警"
    checks = record["checks"]
    if checks["service_ok"] is True and all(checks["sources_green"].get(source) is True for source in sources):
        return True, f'服务与全部来源复验通过 · {record["evidence"]}'
    return False, "复验未通过，保留原处置等级"

def evaluate(data):
    window = data["window_minutes"]
    if type(window) is not int or not 1 <= window <= 60:
        raise ValueError("聚合窗须为 1–60 分钟")
    assets = data["assets"]
    if any(level not in {"normal", "critical"} for level in assets.values()):
        raise ValueError("资产重要度无效")
    changes = data["maintenance"]
    for change in changes:
        identifier(change["ticket"])
        if change["asset"] not in assets or moment(change["start"]) >= moment(change["end"]):
            raise ValueError("维护资产或时间窗无效")
    groups, unique_count = incident_groups(data["alerts"], timedelta(minutes=window))
    unknown = set(data["retests"]) - {events[0]["id"] for events in groups}
    if unknown:
        raise ValueError(f"复验引用了不存在的告警组首个事件：{', '.join(sorted(unknown))}")
    rows = []
    for events in sorted(groups, key=lambda group: (moment(group[0]["at"]), group[0]["id"])):
        first, last = events[0], events[-1]
        asset, kind = first["asset"], first["kind"]
        if asset not in assets:
            raise ValueError(f"未登记资产：{asset}")
        sources = sorted({event["source"] for event in events})
        high_alert = any(event["level"] == "high" for event in events)
        critical = assets[asset] == "critical"
        corroborated = len(sources) >= 2 and kind in {"agent_offline", "request_errors"}
        status, reason = "待研判", "核对服务日志和来源状态"
        if high_alert or (critical and corroborated):
            status = "优先处置"
            reason = "存在高等级告警" if high_alert else "关键资产异常得到多个来源印证"
        ticket = maintenance_for(events, changes)
        if ticket and status == "待研判":
            status, reason = "已核对维护", f"低等级重启符合已执行维护单 {ticket}"
        closed, recovery = recovery_for(data["retests"].get(first["id"]), moment(last["at"]), sources)
        if recovery:
            reason += "；" + recovery
            if closed:
                status = "复验通过"
        rows.append({"首个事件": first["id"], "资产": asset, "类型": KINDS[kind],
                     "状态": status, "来源": "、".join(sources),
                     "事件数": len(events), "末次时间": last["at"], "研判证据": reason})
    metrics = {status: sum(row["状态"] == status for row in rows) for status in STATES}
    metrics["重复上报"] = len(data["alerts"]) - unique_count
    if metrics["优先处置"]:
        decision = "存在需优先处置的告警组"
    elif metrics["待研判"]:
        decision = "存在待研判告警组"
    else:
        decision = "本批告警已核对"
    return {"decision": decision, "metrics": metrics, "rows": rows}
