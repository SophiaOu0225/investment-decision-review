import json
import os
import re
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

PAGE = Path(__file__).with_name("index.html")
from fuyao import market_context
from decisions import build_case
from evidence import RECORDS, ENTRY, EXIT, select_records

BOUNDARY = re.compile(r"能不能买|该不该[买卖]|建议.{0,4}[买卖]入|建议卖出|推荐.{0,3}股票|预测.{0,5}涨跌|明天.{0,4}[涨跌]|保证.{0,4}收益|稳赚|一定会[涨跌]|现在.{0,3}(买入|卖出)|should i (buy|sell)", re.I)
def phase_context(phase):
    market, status = market_context()
    rows, issues = select_records(RECORDS + market, ENTRY if phase == "entry" else EXIT)
    instruction = """仅复盘虚构投资决策。只使用提供的记录，发布时间为可知边界。
用户事后补记不能证明事前想法，原始笔记N01单独保留。不得诊断心理、预测涨跌或建议交易。
interpretation写一句有待用户确认的可能解释，每个事实紧跟对应的方括号编号，例如[N01]。
question写一个开放式的下次检查问题。只返回这两个字符串字段的 JSON。
买入阶段只评估当时的依据和缺口。事后阶段只对照后续变化。"""
    return instruction + " 指数仅描述市场背景，不能代表个股表现。数据状态：" + status, rows, issues

class Handler(BaseHTTPRequestHandler):
    def respond(self, status, data, mime="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/case":
            market, status = market_context()
            return self.respond(200, {"market_status":status, "records":sorted(RECORDS+market,key=lambda r:r["available_at"]),"entry":ENTRY,"exit":EXIT})
        if self.path == "/":
            self.respond(200, PAGE.read_bytes(), "text/html")
        else:
            self.respond(404, {"error": "地址不存在"})

    def do_POST(self):
        if self.path not in ("/api/review", "/api/decision"):
            return self.respond(404, {"error": "地址不存在"})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 16000:
                raise ValueError()
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError()
            if self.path == "/api/decision":
                try:
                    return self.respond(200, build_case(body))
                except ValueError as exc:
                    return self.respond(400, {"error": str(exc)})
            reason = body["reason"]
            phase = body.get("phase", "outcome")
            if phase not in ("entry", "outcome"):
                return self.respond(400, {"error": "未知复盘阶段"})
            if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1500:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            return self.respond(400, {"error": "请填写1至1500字的买入理由"})
        if BOUNDARY.search(reason):
            return self.respond(422, {"error":"本工具只复盘历史决策。请填写当时的理由或希望复核的证据。"})
        key = os.getenv("AI_API_KEY")
        if not key:
            return self.respond(503, {"error": "服务端尚未配置模型密钥"})
        if "decision" in body:
            try:
                case = build_case(body["decision"])
            except ValueError as exc:
                return self.respond(400, {"error": str(exc)})
            evidence, issues = select_records(case["records"], case["entry"] if phase == "entry" else case["exit"])
            instruction = ("复盘历史交易。用户理由是事后回忆，未经事前笔记验证。只用本阶段证据；"
                           "成交不能证明动机；无行情不得推断走势，无公告不得推断业绩。"
                           "区分推断与事实，不诊断心理，不建议交易或预测。返回JSON字符串字段"
                           " interpretation 和 question。每条事实引用相应的[编号]。question为中性开放问题。"
                           + case["market_status"])
        else:
            instruction, evidence, issues = phase_context(phase)
        if issues:
            return self.respond(422, {"error":"证据不足：" + "、".join(issues)})
        payload = {"model": "gemini-3.1-flash-lite",
                   "messages": [{"role": "system", "content": instruction},
                                {"role": "user", "content": json.dumps(
                                    {"阶段":phase, "复盘时用户补记（非原始证据）": reason, "证据": evidence}, ensure_ascii=False)}],
                   "response_format": {"type": "json_object"}, "max_tokens": 1600}
        endpoint = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        try:
            request = Request(endpoint,
                              data=json.dumps(payload).encode(), headers={
                                  "Authorization": "Bearer " + key, "Content-Type": "application/json"})
            with urlopen(request, timeout=55) as response:
                raw = json.load(response)["choices"][0]["message"]["content"]
            result = json.loads(raw)
            if not all(isinstance(result[k], str) and result[k].strip()
                       for k in ("interpretation", "question")):
                raise ValueError()
            if re.search(r"属于.{0,4}情绪化交易|缺乏明确估值标准|一定是.{0,5}偏差", result["interpretation"]):
                return self.respond(422, {"error":"行为归因证据不足，请核对原始笔记。"})
            if BOUNDARY.search(result["interpretation"] + result["question"]):
                return self.respond(422, {"error":"输出触及投资建议边界，已隐藏。"})
            citations = re.findall(r"\[([A-Z]\d+)\]", result["interpretation"])
            if not citations or set(citations).difference(evidence):
                return self.respond(422, {"error":"解读缺少可核对的本阶段引用，已隐藏。"})
        except HTTPError as error:
            messages = {400: "请求参数被拒绝，请核对模型名和 JSON 输出支持情况",
                        401: "密钥验证失败，请重新配置有效密钥", 402: "API 账户余额不足，请检查开放平台余额",
                        403: "服务拒绝了此次请求", 404: "接口或模型不存在，请核对地址和模型名",
                        422: "模型不接受当前请求参数", 429: "请求过于频繁，请稍后再试"}
            detail = messages.get(error.code, "模型服务返回错误")
            if error.code == 403:
                host = urlsplit(endpoint).hostname
                detail = f"{host} 拒绝了此次请求（模型 {payload['model']}）"
                try:
                    info = json.loads(error.read(16384)).get("error")
                    if isinstance(info, dict):
                        code = str(info.get("code") or info.get("type") or "")
                        if re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", code) and key not in code:
                            detail += f"，平台错误码 {code}"
                except (ValueError, AttributeError, OSError):
                    pass
            return self.respond(502, {"error": f"模型平台 HTTP {error.code} · {detail}"})
        except (URLError, OSError):
            return self.respond(502, {"error": "连接模型服务失败，请检查网络、证书或请求超时"})
        except (ValueError, TypeError, IndexError, KeyError):
            return self.respond(502, {"error": "回复为空、不完整或缺少指定字段，请重新生成"})
        self.respond(200, {"phase": phase, "sources":[evidence[k] for k in dict.fromkeys(citations)], "interpretation": result["interpretation"], "question": result["question"]})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8000"))), Handler).serve_forever()
