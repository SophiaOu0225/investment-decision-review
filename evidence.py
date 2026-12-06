"""Fixed, synthetic fixture. available_at means publication/record time, not reporting period."""
from datetime import datetime

ENTRY = "2025-03-10T10:00:00+08:00"
EXIT = "2025-03-24T10:00:00+08:00"

def record(id, at, source, raw, unit):
    return dict(id=id, available_at="2025-03-" + at + ":00+08:00", source=source,
                raw=raw, unit=unit, status="示例", basis="模拟原始记录；北京时间")

RECORDS = [
    record("E01","07T18:00","公司公告","首批客户开始收货，数量和金额未披露。","公告原文"),
    record("N01","10T09:45","买入前笔记","我看过交付公告。预计收入可能增长，计划观察到4月10日，关注订单金额。若交付推迟则重新评估。","模拟笔记原文"),
    record("E02","10T10:00","买入成交","以100元/股买入100股。","人民币元/股、股"),
    record("E03","18T18:00","公司公告","首批客户交付按计划进行，销售金额尚未披露。","公告原文"),
    record("P01","21T15:00","日行情","收盘价95元/股。","人民币元/股，未复权"),
    record("N02","24T09:50","卖出前笔记","担心亏损继续扩大；是否改变了经营判断，我说不清。","模拟笔记原文"),
    record("E04","24T10:00","卖出成交","以94元/股卖出100股。","人民币元/股、股"),
]

def select_records(records, cutoff):
    valid, issues = {}, []
    duplicates = {}
    for row in records:
        duplicates.setdefault(row["id"], []).append(row)
    for key, copies in duplicates.items():
        row = copies[0]
        if any(other != row for other in copies):
            issues.append(key + " 数据冲突"); continue
        try:
            at = datetime.fromisoformat(row["available_at"])
            if at.tzinfo is None: raise ValueError()
            if at > datetime.fromisoformat(cutoff): continue
        except (ValueError, TypeError, KeyError):
            issues.append(key + " 发布时间缺失或无效"); continue
        if row.get("status") not in ("示例","已核实") or not row.get("raw"):
            issues.append(key + " 数据缺失或过期"); continue
        valid[key] = row
    return valid, issues
