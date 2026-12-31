#!/usr/bin/env python3
"""工单分流官 TicketPilot — 校园/园区事务智能分流 Agent（OpenCSG盐城站参赛作品）

核心功能：把一句话诉求变成结构化分流决策
（类别/优先级/承办部门/风险/人工复核/SLA时效/回复草稿/下一步），
支持单条分流、批量分流、相似历史工单参考、部门负载提示、工单台账与 CSV 导出。

模型接入：优先调用开放盐城 OPC 社区平台的 OpenAI 兼容接口
（环境变量 OPENCSG_BASE_URL / OPENCSG_API_KEY / OPENCSG_MODEL 配置，
密钥只走环境变量、不进代码与仓库、不出现在任何输出中）；
未配置或调用失败时使用本地规则引擎兜底，并记录兜底原因，
保证离线可演示、可测试。AI 使用环节见 README-提交包说明.md。

零第三方依赖：Python 3.10+ 标准库即可运行。
"""
import csv
import io
import itertools
import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

# ---------------------------------------------------------------- 路由表
DEPARTMENTS = {
    "网络与账号": "信息化中心",
    "宿舍维修": "后勤维修部",
    "教学教务": "教务处",
    "校园卡与缴费": "财务/一卡通中心",
    "安全保卫": "保卫处",
    "食堂餐饮": "后勤餐饮部",
    "图书馆": "图书馆",
    "心理与健康": "学生工作部/校医院",
    "其他": "综合服务大厅",
}

# 关键词带权重：长词/专有词权重高，避免「宿舍」这类泛词抢走类别
KEYWORDS = {
    "网络与账号": {"校园网": 3, "断网": 3, "wifi": 3, "WiFi": 3, "VPN": 3, "登录": 2,
                  "账号": 2, "密码": 2, "网络": 2, "网速": 2, "连不上": 2,
                  "校园无线": 3, "无线": 2, "掉线": 3, "统一认证": 3, "验证码": 2,
                  "登不进去": 2, "网课": 2, "崩了": 2},
    "宿舍维修": {"漏水": 3, "水管": 3, "空调": 3, "门锁": 3, "热水": 3, "暖气": 3,
                "插座": 2, "跳闸": 3, "下水道": 3, "灯": 1, "床": 1, "宿舍": 1, "维修": 2,
                "寝室": 1, "滴水": 3, "天花板": 2, "堵住": 3, "厕所": 2, "停电": 2,
                "暖气片": 3, "水管爆": 3, "栏杆松": 3, "地漏": 3, "反味": 2,
                "水龙头": 3, "老鼠": 2, "电费": 2, "噪音": 3, "声音太大": 2},
    "教学教务": {"选课": 3, "成绩": 3, "补考": 3, "课表": 3, "学分": 3, "考试": 2,
                "教室": 2, "课程": 2, "老师": 1, "教务": 3, "缓考": 3, "重修": 3,
                "选修课": 3, "分数": 2, "准考证": 3, "投影仪": 2},
    "校园卡与缴费": {"校园卡": 3, "一卡通": 3, "充值": 3, "缴费": 3, "学费": 3,
                    "退款": 2, "丢卡": 3, "饭卡": 3, "扣费": 2, "住宿费": 3,
                    "欠费": 3, "卡丢": 3, "热水卡": 4, "刷不了": 2, "刷不出来": 2,
                    "奖学金": 3, "报销": 3, "到账": 2},
    "安全保卫": {"被盗": 3, "偷": 2, "陌生人": 3, "打架": 3, "消防": 3, "监控": 2,
                "丢失": 2, "骚扰": 3, "尾随": 3, "诈骗": 3, "保卫处": 3,
                "不见了": 2, "电瓶": 2, "半夜敲": 3, "中奖": 2, "手续费": 2,
                "吵架": 3, "动手": 3, "焦糊味": 3, "着火": 4, "被别人拿走": 3,
                "冒充": 3, "扫码付款": 2, "失联": 4, "没回宿舍": 4, "联系不上": 3,
                "堵在楼道": 4, "撬走": 3, "敲门": 3, "敲宿舍门": 4, "敲我们": 3, "身份证": 3, "网暴": 3,
                "隐私": 3, "发我的照片": 3, "安全账户": 3},
    "食堂餐饮": {"食堂": 3, "饭菜": 3, "异物": 3, "窗口": 1, "外卖": 2, "餐饮": 3,
                "吃出": 2, "变质": 3, "酸味": 2, "刷卡机": 4, "上吐下泻": 4, "食物中毒": 4},
    "图书馆": {"图书馆": 3, "借书": 3, "还书": 3, "座位": 2, "数据库": 2, "占座": 3,
                "自习室": 3, "借的书": 3, "续借": 3},
    "心理与健康": {"焦虑": 3, "失眠": 3, "心理": 3, "抑郁": 3, "发烧": 3, "生病": 2,
                  "受伤": 3, "想哭": 2, "压力大": 2, "校医院": 3, "肚子疼": 2,
                  "想死": 4, "自杀": 4, "自伤": 4, "不想活": 4, "心慌": 3,
                  "睡不着": 2, "体温": 2, "嗓子疼": 2, "崴": 3, "走不了路": 2,
                  "什么都不想干": 3, "没意思": 1, "天台边": 4, "高烧": 3, "扭伤": 3,
                  "脚踝": 2, "住院": 2},
}

# 必须人工复核的高风险信号（不依赖类别判断）
HUMAN_REVIEW_SIGNALS = ["自杀", "想死", "自伤", "伤害自己", "不想活", "打架", "被盗", "偷",
                        "陌生人", "尾随", "骚扰", "诈骗", "消防", "受伤", "抑郁",
                        "不见了", "半夜敲", "中奖", "吵架", "着火", "被别人拿走",
                        "冒充", "心慌", "体温", "崴", "什么都不想干", "失联",
                        "没回宿舍", "联系不上", "天台边", "栏杆松", "快掉下去",
                        "上吐下泻", "食物中毒", "堵在楼道", "撬走", "敲门", "敲宿舍门", "敲我们",
                        "高烧", "扭伤", "网暴", "发我的照片"]
CRITICAL_SIGNALS = ["自杀", "想死", "自伤", "伤害自己", "不想活", "打架", "消防",
                    "快要动手", "着火", "天台边", "快掉下去", "没什么反应",
                    "叫不醒", "三天没回", "堵在楼道", "上吐下泻", "食物中毒"]
URGENT_SIGNALS = ["漏水", "被盗", "打架", "消防", "受伤", "发烧", "断网", "跳闸",
                  "马上", "紧急", "今天截止", "淹", "异物", "丢卡", "变质",
                  "滴水", "堵住", "酸味", "水管爆", "停电", "失联", "没回宿舍",
                  "联系不上", "栏杆松", "撬走", "高烧", "安全账户",
                  "水龙头关不上", "一直流到走廊"]
PRIORITY_SIGNALS = ["考试", "选课", "补考", "丢失", "丢了", "骚扰", "焦虑", "失眠", "退款",
                    "卡丢", "不见了", "心慌", "体温", "崴", "被别人拿走", "敲门",
                    "扭伤", "怕是诈骗", "敲宿舍门", "敲我们", "身份证", "发我的照片", "暖气不热",
                    "明天早上要交", "明天截止"]

SLA = {
    "P1-紧急": {"first_response": "30分钟内", "resolve_target": "4小时内"},
    "P2-优先": {"first_response": "4小时内", "resolve_target": "1个工作日内"},
    "P3-普通": {"first_response": "1个工作日内", "resolve_target": "3个工作日内"},
}

EXAMPLES = [
    "宿舍水管漏水，地面全湿了，马上要淹到楼下",
    "校园网断网了，WiFi连不上，明天还要交作业",
    "选课系统里成绩查不到，下周就补考了",
    "校园卡丢了，里面还有两百多块钱",
    "食堂饭菜里吃出了异物",
    "最近一直失眠焦虑，压力大得想哭",
    "图书馆座位被人占座，书包放了一整天",
    "有人在宿舍楼下尾随我，还一直骚扰",
]


# ---------------------------------------------------------------- 相似历史工单
# 脱敏仿真历史案例（无真实个人数据）：给承办人一个可参考的处置先例，
# 只作参考，不替代本次判断；安全/心理类仍必须人工复核。
HISTORY_CASES = [
    {"text": "宿舍水管漏水，地面全湿了", "category": "宿舍维修",
     "resolution": "维修部上门关阀换管，2小时内止漏", "typical_hours": 2},
    {"text": "寝室天花板滴水，床铺被打湿", "category": "宿舍维修",
     "resolution": "排查楼上防水并临时接水，次日修复", "typical_hours": 24},
    {"text": "宿舍空调不制冷，晚上睡不着", "category": "宿舍维修",
     "resolution": "清洗滤网并加氟，当天恢复", "typical_hours": 6},
    {"text": "校园网断网，WiFi连不上", "category": "网络与账号",
     "resolution": "信息化中心重启楼层交换机，1小时恢复", "typical_hours": 1},
    {"text": "账号密码忘记，登录不上系统", "category": "网络与账号",
     "resolution": "核验身份后重置密码并绑定手机", "typical_hours": 1},
    {"text": "选课系统成绩查不到", "category": "教学教务",
     "resolution": "教务处核对成绩录入状态并同步", "typical_hours": 8},
    {"text": "考试当天发烧申请缓考", "category": "教学教务",
     "resolution": "凭校医院证明办理缓考手续", "typical_hours": 4},
    {"text": "校园卡丢失，余额还有两百多", "category": "校园卡与缴费",
     "resolution": "先挂失冻结余额，再补卡转移余额", "typical_hours": 2},
    {"text": "一卡通充值未到账", "category": "校园卡与缴费",
     "resolution": "核对支付流水后补登到账", "typical_hours": 4},
    {"text": "自行车在楼下被盗", "category": "安全保卫",
     "resolution": "保卫处调取监控并协助报案登记", "typical_hours": 3},
    {"text": "接到诈骗电话冒充老师转账", "category": "安全保卫",
     "resolution": "立即止付提醒，保卫处登记并全校预警", "typical_hours": 1},
    {"text": "食堂饭菜里吃出异物", "category": "食堂餐饮",
     "resolution": "留样封存、窗口停业自查并退款致歉", "typical_hours": 4},
    {"text": "图书馆座位被占座一整天", "category": "图书馆",
     "resolution": "管理员巡查清占并提醒预约规则", "typical_hours": 2},
    {"text": "最近失眠焦虑压力大", "category": "心理与健康",
     "resolution": "心理中心预约面谈并持续跟进", "typical_hours": 24},
    {"text": "发烧39度浑身没劲", "category": "心理与健康",
     "resolution": "校医院就诊，辅导员同步关怀", "typical_hours": 3},
    {"text": "快递被别人拿走已签收", "category": "安全保卫",
     "resolution": "驿站调监控核对取件码，找回或赔付", "typical_hours": 8},
]

# ---------------------------------------------------------------- 台账（内存）
_ledger = []
_ledger_lock = threading.Lock()
_ticket_seq = itertools.count(1)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def engine_status() -> dict:
    """引擎状态：只报告是否已配置与模型名，绝不回显密钥/接口地址。"""
    configured = bool(os.getenv("OPENCSG_BASE_URL") and os.getenv("OPENCSG_API_KEY")
                      and os.getenv("OPENCSG_MODEL"))
    return {
        "platform_model_configured": configured,
        "model": os.getenv("OPENCSG_MODEL") if configured else None,
        "mode": "平台模型优先，规则引擎兜底" if configured else "规则引擎兜底（平台模型未配置）",
    }


# ---------------------------------------------------------------- 规则引擎
def _effective_text(text: str) -> str:
    """去掉「不是X，是Y / 并非X，而是Y」里被否定的前半句，避免误判类别。"""
    text = re.sub(r"不是[^，。；]{1,16}[，,]是", "", text)
    text = re.sub(r"并非[^，。；]{1,16}[，,]而是", "", text)
    return text


def _classify(text: str) -> str:
    text = _effective_text(text)
    scores = {c: sum(w for k, w in ks.items() if k in text) for c, ks in KEYWORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "其他"


def _priority(text: str, category: str) -> str:
    text = _effective_text(text)
    if any(k in text for k in CRITICAL_SIGNALS):
        return "P1-紧急"
    urgent = [k for k in URGENT_SIGNALS if k in text]
    if len(urgent) >= 2:
        return "P1-紧急"
    if urgent or any(k in text for k in PRIORITY_SIGNALS):
        return "P2-优先"
    if category == "心理与健康" and "睡不着" in text:
        return "P2-优先"
    return "P3-普通"


def _needs_human(text: str, category: str) -> bool:
    text = _effective_text(text)
    return category in ("安全保卫", "心理与健康") or any(
        k in text for k in HUMAN_REVIEW_SIGNALS)


def _finalize(d: dict, text: str) -> dict:
    """补齐派生字段并做安全兜底：安全/心理类无论模型怎么答都标记人工复核。"""
    category = d.get("category") if d.get("category") in DEPARTMENTS else _classify(text)
    priority = d.get("priority") if d.get("priority") in SLA else _priority(text, category)
    dept = d.get("department") or DEPARTMENTS[category]
    human = _needs_human(text, category) or bool(d.get("human_review"))
    if any(k in _effective_text(text) for k in CRITICAL_SIGNALS):
        priority, human = "P1-紧急", True
    sla = SLA[priority]
    return {
        "category": category,
        "priority": priority,
        "department": dept,
        "risk": d.get("risk") or ("涉及人身/财产/心理安全，必须人工复核" if human else "常规风险"),
        "risk_level": "高" if human else ("中" if priority != "P3-普通" else "低"),
        "human_review": human,
        "sla_first_response": sla["first_response"],
        "sla_resolve_target": sla["resolve_target"],
        "reply_draft": d.get("reply_draft") or (
            f"您好，您反映的「{category}」问题已受理，已转{dept}处理，"
            f"我们将在{sla['first_response']}首次响应，处理进度将通过工单系统同步，请保持电话畅通。"),
        "next_action": d.get("next_action") or (
            f"派单至{dept}，{sla['first_response']}首次响应"
            + ("，并同步人工复核" if human else "")),
    }


def rule_decide(text: str) -> dict:
    d = _finalize({}, text)
    d.update(engine="local-rules", fallback_reason=None, usage=None)
    return d


# ---------------------------------------------------------------- 平台模型
def model_decide(text: str):
    """调用平台模型。返回 (决策dict, None) 或 (None, 兜底原因)。原因不含密钥。"""
    base, key, model = (os.getenv("OPENCSG_BASE_URL"), os.getenv("OPENCSG_API_KEY"),
                        os.getenv("OPENCSG_MODEL"))
    if not (base and key and model):
        return None, "平台模型未配置（缺 OPENCSG_BASE_URL/API_KEY/MODEL 环境变量）"
    prompt = (
        "你是校园/园区事务工单分流助手。只输出JSON，不要解释。字段："
        "category（网络与账号/宿舍维修/教学教务/校园卡与缴费/安全保卫/食堂餐饮/图书馆/心理与健康/其他）、"
        "priority（P1-紧急/P2-优先/P3-普通）、department、risk、human_review（true/false）、"
        "reply_draft、next_action。安全、心理类事项 human_review 必须为 true。诉求：" + text)
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=json.dumps({"model": model,
                         "messages": [{"role": "user", "content": prompt}],
                         "temperature": 0}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            payload = json.load(r)
        content = payload["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            return None, "平台模型返回内容无JSON，已规则兜底"
        d = _finalize(json.loads(m.group(0)), text)
        usage = payload.get("usage") or {}
        d.update(engine=f"opencsg:{model}", fallback_reason=None,
                 usage={k: usage.get(k) for k in
                        ("prompt_tokens", "completion_tokens", "total_tokens")
                        if usage.get(k) is not None} or None)
        return d, None
    except Exception as e:  # 只记录异常类型，不记录请求头/密钥
        return None, f"平台模型调用失败（{type(e).__name__}），已规则兜底"



def _bigrams(text: str) -> set:
    t = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", text or "")
    return {t[i:i + 2] for i in range(len(t) - 1)} or ({t} if t else set())


def similar_cases(text: str, category: str, top: int = 3) -> list:
    """相似历史工单参考：字符二元组 Jaccard + 同类别加权。

    候选 = 脱敏历史案例库 + 本次运行台账里已有的工单（排除与当前完全相同的文本）。
    返回相似度、历史处置与典型时长，只作承办参考。
    """
    mine = _bigrams(text)
    pool = [dict(c, source="历史案例库") for c in HISTORY_CASES]
    for row in ledger():
        if row.get("text") and row["text"] != text:
            pool.append({"text": row["text"], "category": row.get("category"),
                         "resolution": row.get("next_action") or "已派单处理中",
                         "typical_hours": None, "source": "本次台账"})
    scored = []
    for c in pool:
        grams = _bigrams(c["text"])
        jaccard = len(mine & grams) / len(mine | grams) if mine and grams else 0.0
        score = jaccard + (0.15 if c["category"] == category else 0.0)
        if score > 0.05:
            scored.append({**c, "similarity": round(min(score, 1.0), 3)})
    scored.sort(key=lambda c: c["similarity"], reverse=True)
    return scored[:top]


PRIORITY_WEIGHT = {"P1-紧急": 3, "P2-优先": 2, "P3-普通": 1}


def department_load() -> list:
    """各承办部门当前负载：按台账在办工单的优先级加权（P1=3/P2=2/P3=1）。"""
    rows = ledger()
    out = []
    for dept in sorted(set(DEPARTMENTS.values())):
        mine = [r for r in rows if r.get("department") == dept]
        weight = sum(PRIORITY_WEIGHT.get(r.get("priority"), 1) for r in mine)
        level = "高" if weight >= 9 else ("中" if weight >= 4 else "低")
        out.append({"department": dept, "open_tickets": len(mine),
                    "weighted_load": weight, "load_level": level})
    out.sort(key=lambda x: x["weighted_load"], reverse=True)
    return out


def dispatch_hint(department: str, priority: str, human_review: bool) -> dict:
    """派单负载提示：只提示排队与分诊建议，绝不改派安全/心理/P1 工单。"""
    load = next((x for x in department_load() if x["department"] == department),
                {"open_tickets": 0, "weighted_load": 0, "load_level": "低"})
    if human_review or priority == "P1-紧急":
        hint = "安全/紧急工单不因负载改派，按原部门立即派单并人工复核"
    elif load["load_level"] == "高":
        hint = "该部门当前负载高：建议综合服务大厅先分诊确认，非紧急件可错峰派单并告知预计等待"
    elif load["load_level"] == "中":
        hint = "该部门负载中等：正常派单，留意 SLA 首次响应时限"
    else:
        hint = "该部门负载低：可直接派单"
    return {**load, "hint": hint}

def decide(text: str, record: bool = True) -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("诉求不能为空")
    t0 = time.perf_counter()
    d, fallback_reason = model_decide(text)
    if d is None:
        d = rule_decide(text)
        d["fallback_reason"] = fallback_reason
    d["similar_cases"] = similar_cases(text, d["category"])
    d["department_load"] = dispatch_hint(d["department"], d["priority"], d["human_review"])
    d["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    d["text"] = text
    d["created_at"] = _now()
    with _ledger_lock:
        d["ticket_id"] = f"TP-{next(_ticket_seq):04d}"
        if record:
            _ledger.append(dict(d))
    return d


def batch_decide(texts) -> list:
    out = []
    for t in texts:
        t = (t or "").strip()
        if t:
            out.append(decide(t))
    if not out:
        raise ValueError("批量诉求不能为空")
    return out


def ledger() -> list:
    with _ledger_lock:
        return [dict(x) for x in _ledger]


def ledger_csv() -> str:
    rows = ledger()
    buf = io.StringIO()
    fields = ["ticket_id", "created_at", "text", "category", "priority", "department",
              "risk_level", "human_review", "sla_first_response", "sla_resolve_target",
              "engine", "fallback_reason", "latency_ms", "next_action"]
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


# ---------------------------------------------------------------- 页面
PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>工单分流官 TicketPilot</title><style>
*{box-sizing:border-box}body{font-family:system-ui,"PingFang SC","Microsoft YaHei",sans-serif;
max-width:880px;margin:32px auto;padding:0 16px;background:#f4f6fb;color:#17233b}
.card{background:#fff;border-radius:16px;padding:24px;box-shadow:0 4px 20px #1e3a8a14;margin-bottom:18px}
h1{margin:0 0 4px;font-size:26px}.sub{color:#5b6b8c;margin:0 0 14px}
.badge{display:inline-block;padding:3px 12px;border-radius:999px;font-size:13px;background:#e8eefc;color:#2456d6}
.badge.warn{background:#fff3e0;color:#b45309}
textarea{width:100%;min-height:84px;font-size:16px;padding:12px;border:1px solid #cbd5e1;border-radius:10px}
button{background:#2456d6;color:#fff;border:0;padding:10px 22px;border-radius:9px;font-size:15px;cursor:pointer}
button.ghost{background:#eef2ff;color:#2456d6}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}
.chip{background:#eef2ff;color:#2456d6;border:1px solid #c7d6fb;padding:6px 12px;border-radius:999px;
font-size:13px;cursor:pointer}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:14px 0}
.kv{background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;padding:12px}
.kv b{display:block;color:#64748b;font-size:12px;margin-bottom:4px}
.kv span{font-size:17px;font-weight:600}
.p1{color:#dc2626}.p2{color:#d97706}.p3{color:#16a34a}
.human{background:#fef2f2;border:1px solid #fecaca;color:#b91c1c;border-radius:10px;padding:10px 14px;font-weight:600}
.reply{background:#f0fdf4;border:1px solid #bbf7d0;border-radius:10px;padding:12px 14px}
.meta{color:#64748b;font-size:13px;margin-top:10px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{border-bottom:1px solid #e2e8f0;padding:7px 6px;text-align:left;vertical-align:top}
details{margin-top:12px}pre{background:#0f172a;color:#dbeafe;padding:14px;border-radius:10px;overflow:auto;font-size:13px}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px}
</style></head><body>
<div class="card">
<h1>工单分流官 TicketPilot</h1>
<p class="sub">一句话诉求 → 结构化分流决策：类别 · 优先级 · 部门 · 风险 · 人工复核 · SLA 时效 · 回复草稿</p>
<span class="badge warn" id="engine">引擎状态检测中…</span>
<div class="chips" id="chips"></div>
<textarea id="t" placeholder="例：宿舍水管漏水，地面全湿了，马上要淹到楼下"></textarea>
<div class="row"><button onclick="go()">智能分流</button>
<button class="ghost" onclick="document.getElementById('t').value=''">清空</button></div>
<div id="result"></div>
</div>
<div class="card">
<h2 style="margin-top:0">批量分流</h2>
<p class="sub">每行一条诉求，一次生成多张工单并记入台账。</p>
<textarea id="batch" placeholder="校园卡丢了&#10;图书馆占座太严重&#10;食堂饭菜里有异物"></textarea>
<div class="row"><button onclick="goBatch()">批量分流</button><span class="meta" id="batchInfo"></span></div>
</div>
<div class="card">
<h2 style="margin-top:0">工单台账</h2>
<div class="row" style="margin:0 0 10px"><button class="ghost" onclick="loadLedger()">刷新台账</button>
<a href="/api/tickets.csv"><button class="ghost">导出 CSV</button></a>
<span class="meta" id="ledgerInfo"></span></div>
<div style="overflow:auto"><table><thead><tr><th>工单号</th><th>诉求</th><th>类别</th><th>优先级</th>
<th>部门</th><th>人工复核</th><th>SLA首次响应</th><th>引擎</th></tr></thead>
<tbody id="ledgerBody"><tr><td colspan="8">暂无工单</td></tr></tbody></table></div>
</div>
<script>
const EXAMPLES=__EXAMPLES__;
const chips=document.getElementById('chips');
EXAMPLES.forEach(e=>{const b=document.createElement('button');b.className='chip';b.textContent=e;
b.onclick=()=>{document.getElementById('t').value=e;go()};chips.appendChild(b)});
async function health(){const s=await (await fetch('/api/health')).json();
const el=document.getElementById('engine');
el.textContent='引擎：'+s.mode+(s.model?'（'+s.model+'）':'');
el.className='badge'+(s.platform_model_configured?'':' warn')}
function esc(s){return String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function render(d){
const pc=d.priority.startsWith('P1')?'p1':d.priority.startsWith('P2')?'p2':'p3';
document.getElementById('result').innerHTML=
'<div class="grid">'
+'<div class="kv"><b>工单号</b><span>'+esc(d.ticket_id)+'</span></div>'
+'<div class="kv"><b>类别</b><span>'+esc(d.category)+'</span></div>'
+'<div class="kv"><b>优先级</b><span class="'+pc+'">'+esc(d.priority)+'</span></div>'
+'<div class="kv"><b>承办部门</b><span>'+esc(d.department)+'</span></div>'
+'<div class="kv"><b>风险等级</b><span>'+esc(d.risk_level)+'</span></div>'
+'<div class="kv"><b>SLA 首次响应</b><span>'+esc(d.sla_first_response)+'</span></div>'
+'<div class="kv"><b>SLA 处理目标</b><span>'+esc(d.sla_resolve_target)+'</span></div>'
+'<div class="kv"><b>下一步</b><span style="font-size:14px">'+esc(d.next_action)+'</span></div></div>'
+(d.human_review?'<div class="human">⚠ 需人工复核：'+esc(d.risk)+'</div>':'')
+(d.department_load?'<p class="meta">部门负载：'+esc(d.department)+' 在办 '+esc(d.department_load.open_tickets)
+' 张（加权 '+esc(d.department_load.weighted_load)+'，'+esc(d.department_load.load_level)+'）· '
+esc(d.department_load.hint)+'</p>':'')
+((d.similar_cases&&d.similar_cases.length)?'<p><b>相似历史工单参考</b></p><ul>'
+d.similar_cases.map(c=>'<li>「'+esc(c.text)+'」相似度 '+esc(c.similarity)+'：'+esc(c.resolution)
+(c.typical_hours?'（典型约 '+esc(c.typical_hours)+' 小时）':'')+'</li>').join('')+'</ul>':'')
+'<p><b>回复草稿</b></p><div class="reply">'+esc(d.reply_draft)+'</div>'
+'<div class="meta">引擎 '+esc(d.engine)+' · 耗时 '+esc(d.latency_ms)+' ms'
+(d.fallback_reason?' · 兜底原因：'+esc(d.fallback_reason):'')+'</div>'
+'<details><summary>原始 JSON</summary><pre>'+esc(JSON.stringify(d,null,2))+'</pre></details>'}
async function go(){const text=document.getElementById('t').value;
const r=await fetch('/api/decide',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({text})});const d=await r.json();
if(!r.ok){alert(d.error||'分流失败');return}render(d);loadLedger()}
async function goBatch(){const lines=document.getElementById('batch').value.split('\\n');
const r=await fetch('/api/batch',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({texts:lines})});const d=await r.json();
if(!r.ok){alert(d.error||'批量分流失败');return}
document.getElementById('batchInfo').textContent='已生成 '+d.count+' 张工单';
if(d.tickets.length)render(d.tickets[d.tickets.length-1]);loadLedger()}
async function loadLedger(){const d=await (await fetch('/api/tickets')).json();
document.getElementById('ledgerInfo').textContent='共 '+d.count+' 张工单（本机内存，重启清空）';
document.getElementById('ledgerBody').innerHTML=d.tickets.length?d.tickets.slice().reverse().map(t=>
'<tr><td>'+esc(t.ticket_id)+'</td><td>'+esc(t.text)+'</td><td>'+esc(t.category)+'</td><td>'
+esc(t.priority)+'</td><td>'+esc(t.department)+'</td><td>'+(t.human_review?'是':'否')
+'</td><td>'+esc(t.sla_first_response)+'</td><td>'+esc(t.engine)+'</td></tr>').join('')
:'<tr><td colspan="8">暂无工单</td></tr>'}
health();loadLedger();
</script></body></html>""".replace("__EXAMPLES__", json.dumps(EXAMPLES, ensure_ascii=False))


class H(BaseHTTPRequestHandler):
    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def do_GET(self):
        if self.path == "/":
            self._send(200, PAGE.encode(), "text/html; charset=utf-8")
        elif self.path == "/api/health":
            self._json(200, {"ok": True, **engine_status(), "tickets": len(ledger())})
        elif self.path == "/api/tickets":
            rows = ledger()
            self._json(200, {"count": len(rows), "tickets": rows})
        elif self.path == "/api/load":
            self._json(200, {"departments": department_load()})
        elif self.path == "/api/tickets.csv":
            self._send(200, ("﻿" + ledger_csv()).encode(), "text/csv; charset=utf-8")
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/decide":
                self._json(200, decide(payload.get("text", "")))
            elif self.path == "/api/batch":
                texts = payload.get("texts")
                if texts is None:
                    texts = str(payload.get("text", "")).splitlines()
                rows = batch_decide(texts)
                self._json(200, {"count": len(rows), "tickets": rows})
            elif self.path == "/api/tickets/clear":
                with _ledger_lock:
                    _ledger.clear()
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "not found"})
        except Exception as e:
            self._json(400, {"error": str(e)})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8765"))
    print(f"TicketPilot http://127.0.0.1:{port}  引擎：{engine_status()['mode']}")
    HTTPServer(("127.0.0.1", port), H).serve_forever()
