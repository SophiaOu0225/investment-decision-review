"""Historical index context only; no transaction data is sent to the provider."""
import json
import math
import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TZ = timezone(timedelta(hours=8))
ENDPOINT = "https://fuyao.aicubes.cn/api/a-share-index/prices/historical"
def millis(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=TZ).timestamp()*1000)
QUERY = urlencode(dict(thscode="000001.SH", interval="1d", start=millis("2025-03-07"), end=millis("2025-03-21T23:59:59")))

@lru_cache(maxsize=1)
def fetch_market():
    key = os.environ.get("FUYAO_API_KEY") or os.environ.get("HITHINK_FINANCE_API_KEY")
    if not key: raise ValueError("未配置扶摇密钥")
    with urlopen(Request(ENDPOINT+"?"+QUERY,headers={"X-api-key":key}),timeout=12) as resp:
        result=json.load(resp)
    if result["code"] != 0: raise ValueError("扶摇业务码 "+str(result["code"]))
    rows={}
    for bar in result["data"]["item"]:
        day=datetime.fromtimestamp(bar["date_ms"]/1000,TZ).date().isoformat()
        price=bar["close_price"]
        if not isinstance(price,(float,int)) or not math.isfinite(price) or price<=0: raise ValueError("收盘点位异常")
        if not "2025-03-07"<=day<="2025-03-21": raise ValueError("行情日期超出请求范围")
        row=dict(id="M"+day.replace("-",""),available_at=day+"T15:00:00+08:00",source="同花顺扶摇 · 上证指数 000001.SH",
            raw=f"date_ms={bar['date_ms']}；close_price={price}",unit="指数点",status="已核实",
            basis="指数日线收盘；无复权；按北京时间收盘后可知。来源 "+ENDPOINT+"；request_id="+str(result.get("request_id","未提供")))
        if day in rows and row!=rows[day]: raise ValueError("同日行情冲突")
        rows[day]=row
    if not rows: raise ValueError("区间无数据")
    return list(rows.values())

def market_context():
    try:
        rows=fetch_market()
        return rows, f"扶摇上证指数 · 已取得 {len(rows)} 个历史收盘点位"
    except (ValueError,KeyError,TypeError,OSError,OverflowError) as e:
        reason=str(e) if type(e) is ValueError else type(e).__name__
        return [], "扶摇指数行情不可用（"+reason+"），本次不作大盘归因。"
