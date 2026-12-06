"""Build an anonymous historical decision from the submitted trade fields."""
import json
import math
import os
import re
from datetime import datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fuyao import TZ, millis

STOCK_API = "https://fuyao.aicubes.cn/api/a-share/prices/historical"


@lru_cache(maxsize=32)
def stock_bars(symbol, start, end):
    key = os.getenv("FUYAO_API_KEY") or os.getenv("HITHINK_FINANCE_API_KEY")
    if not key:
        raise ValueError("未配置行情密钥")
    query = urlencode(dict(thscode=symbol, interval="1d", adjust="none",
                           start=millis(start), end=millis(end+"T23:59:59")))
    with urlopen(Request(STOCK_API+"?"+query, headers={"X-api-key":key}), timeout=12) as response:
        result = json.load(response)
    if result["code"] != 0:
        raise ValueError("行情服务未返回成功")
    rows = {}
    for bar in result["data"]["item"]:
        day = datetime.fromtimestamp(bar["date_ms"]/1000, TZ).date().isoformat()
        prices = [bar[k] for k in ("open_price","high_price","low_price","close_price")]
        if not all(type(p) in (float,int) and math.isfinite(p) and p > 0 for p in prices):
            raise ValueError("日线字段无效")
        o,h,l,c = prices
        if not (start <= day <= end and l <= min(o,c) <= max(o,c) <= h):
            raise ValueError("行情日期或高低价异常")
        raw = f"date_ms={bar['date_ms']}；open_price={o}；high_price={h}；low_price={l}；close_price={c}"
        row = dict(id="M"+day.replace("-",""), available_at=day+"T15:00:00+08:00",
                   raw=raw, source="扶摇 · "+symbol, unit="元/股", status="已核实",
                   basis="不复权日K；北京时间收盘后可知；"+STOCK_API+"；request_id="+str(result.get("request_id","未提供")))
        if day in rows and rows[day] != row:
            raise ValueError("同日行情冲突")
        rows[day] = row
    if not rows:
        raise ValueError("区间无日线")
    return list(rows.values())


def build_case(form):
    if not isinstance(form, dict):
        raise ValueError("交易格式无效")
    symbol = str(form.get("symbol","")).strip().upper()
    if not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)",symbol):
        raise ValueError("请输入完整股票代码，如 600519.SH")
    dates = []
    for name in ("entry","exit"):
        value = str(form.get(name,""))
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d",value):
            raise ValueError("请填写北京时间")
        dates.append(datetime.fromisoformat(value).replace(tzinfo=TZ))
    entry, exit_at = dates
    if not entry < exit_at <= datetime.now(TZ) or (exit_at-entry).days > 366:
        raise ValueError("请选择一年内完成的一笔历史交易，卖出须晚于买入")
    prices = []
    for name in ("buy","sell"):
        value = str(form.get(name,""))
        if not re.fullmatch(r"[0-9]{1,8}(\.\d{1,4})?", value) or Decimal(value)<=0:
            raise ValueError("成交价须为正数，最多四位小数")
        prices.append(Decimal(value))
    qty = str(form.get("quantity",""))
    reason = form.get("note","")
    if not re.fullmatch(r"[1-9]\d{0,7}",qty) or not isinstance(reason,str) or not 1<=len(reason.strip())<=1500:
        raise ValueError("请填写有效股数和决策理由")
    buy,sell = prices
    def trade(i, at, price, side):
        return dict(id=i,available_at=at.isoformat(),source="用户录入 · "+side,raw=f"{symbol} {side} {qty} 股，成交价 {price} 元/股",
                    unit="元/股、股",status="已核实",basis="用户填写，未经券商核验；北京时间")
    records = [trade("E02",entry,buy,"买入"),trade("E04",exit_at,sell,"卖出")]
    try:
        if form.get("simulate_failure") is True:
            raise ValueError("演示：模拟行情服务中断")
        bars = stock_bars(symbol,(entry.date()-timedelta(days=7)).isoformat(),exit_at.date().isoformat())
        records.extend(r for r in bars if r["available_at"] <= exit_at.isoformat())
        if len(records)==2:
            raise ValueError("截止卖出时无已收盘日线")
        status = f"扶摇 {symbol} · 已取得 {len(records)-2} 条截止卖出时可知的日线"
    except (ValueError,KeyError,TypeError,OSError,OverflowError) as exc:
        status = "个股行情获取失败，相关价格走势归因已停用。"+(str(exc) if type(exc) is ValueError else type(exc).__name__)
    return dict(records=sorted(records,key=lambda r:r["available_at"]),entry=entry.isoformat(),exit=exit_at.isoformat(),
                market_status=status, pnl=f"{(sell-buy)*int(qty):,.2f}", pct=f"{(sell/buy-1)*100:.2f}%",
                formula=f"({sell} − {buy}) × {qty} 股；按录入的成交价，不计税费与分红。")
