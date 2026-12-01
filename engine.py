from datetime import datetime
import re

TITLE = "安全基线发布门禁"
DESCRIPTION = "核对发布候选版本的配置证据，追溯阻断原因和临时例外的到期日。"

def moment(value):
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("时间必须带时区")
    return timestamp

def evaluate(data):
    now = moment(data["as_of"])
    digest = data["release_digest"]
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("发布摘要须为 SHA-256 十六进制")
    evidence = data["evidence"]
    exceptions = data["exceptions"]
    controls = data["controls"]
    if not controls or len({row["id"] for row in controls}) != len(controls):
        raise ValueError("控制项需要唯一编号")
    ids = {row["id"] for row in controls}
    if (evidence.keys() | exceptions.keys()) - ids:
        raise ValueError("存在未知控制项")
    checks = []
    for control in controls:
        key = control["id"]
        row = evidence.get(key)
        hours = control["max_age_hours"]
        if type(hours) is not int or hours <= 0 or type(control["critical"]) is not bool:
            raise ValueError("控制项时限或级别无效")
        status, reason = "阻断", "缺少证据"
        if row:
            age = (now - moment(row["observed_at"])).total_seconds() / 3600
            if row["digest"] != digest:
                reason = "证据对应其他发布版本"
            elif not 0 <= age <= hours:
                reason = "证据过期或来自未来"
            elif type(row["passed"]) is not bool:
                raise ValueError("passed 必须为布尔值")
            elif row["passed"]:
                status, reason = "通过", "证据有效"
            else:
                reason = "配置未达标"
                waiver = exceptions.get(key)
                if waiver and not control["critical"]:
                    valid = (waiver["digest"] == digest
                             and moment(waiver["issued_at"]) <= now < moment(waiver["expires_at"])
                             and 0 < (moment(waiver["expires_at"]) - moment(waiver["issued_at"])).total_seconds() <= 604800
                             and waiver["reviewer"] in data["authorized_reviewers"]
                             and waiver["reviewer"] != waiver["requested_by"]
                             and bool(waiver["ticket"].strip()))
                    if valid:
                        status, reason = "临时例外", f'{waiver["ticket"]} / 到期 {waiver["expires_at"]}'
                    else:
                        reason = "配置未达标且例外无效"
        checks.append({"控制项": key, "检查": control["name"], "状态": status, "依据": reason})
    blocked = sum(row["状态"] == "阻断" for row in checks)
    waived = sum(row["状态"] == "临时例外" for row in checks)
    return {"decision": "暂停发布" if blocked else "允许发布", "metrics": {
        "通过": len(checks) - blocked - waived, "阻断": blocked, "临时例外": waived},
        "rows": checks}
