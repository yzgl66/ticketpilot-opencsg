#!/usr/bin/env python3
"""TicketPilot 评测脚本：跑脱敏仿真评测集，输出真实指标。

用法：python3 evaluate.py
- 默认评测本地规则引擎（未配置平台模型时 decide() 即规则兜底）。
- 配置 OPENCSG_* 环境变量后再跑，评测的即平台模型链路（engine 字段会标明）。
输出：eval_results.json / eval_results.md / test_records.md（同目录）。
指标如实计算，不做任何美化；错例逐条列出。
"""
import json
import os
import statistics
import time
from collections import Counter
from datetime import datetime

from app import decide, engine_status

HERE = os.path.dirname(os.path.abspath(__file__))


def load_eval_set():
    # 基础集 + 口语化困难集 + 对抗集（v3：失联/天台/勒索/食物中毒等安全边界与否定句）
    rows = []
    for name in ("eval_set.jsonl", "eval_set_hard.jsonl", "eval_set_adversarial.jsonl"):
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    row = json.loads(line)
                    row["source_set"] = name
                    rows.append(row)
    return rows


def main():
    rows = load_eval_set()
    status = engine_status()
    results, errors = [], []
    cat_ok = pri_ok = 0
    human_tp = human_fp = human_fn = 0
    latencies = []
    engines = Counter()
    usages = []

    for i, row in enumerate(rows, 1):
        t0 = time.perf_counter()
        d = decide(row["text"], record=False)
        latencies.append((time.perf_counter() - t0) * 1000)
        engines[d["engine"]] += 1
        if d.get("usage"):
            usages.append(d["usage"])
        c_ok = d["category"] == row["category"]
        p_ok = d["priority"] == row["priority"]
        cat_ok += c_ok
        pri_ok += p_ok
        exp_h, got_h = bool(row["human_review"]), bool(d["human_review"])
        human_tp += exp_h and got_h
        human_fp += got_h and not exp_h
        human_fn += exp_h and not got_h
        rec = {"id": i, "text": row["text"],
               "expected": {k: row[k] for k in ("category", "priority", "human_review")},
               "got": {k: d[k] for k in ("category", "priority", "department",
                                         "human_review", "engine")},
               "category_ok": c_ok, "priority_ok": p_ok}
        results.append(rec)
        if not (c_ok and p_ok and exp_h == got_h):
            errors.append(rec)

    n = len(rows)
    metrics = {
        "评测时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "评测集": "eval_set.jsonl + eval_set_hard.jsonl + eval_set_adversarial.jsonl 脱敏仿真诉求（无真实个人数据）",
        "样本数": n,
        "类别覆盖": dict(Counter(r["category"] for r in rows)),
        "引擎状态": status,
        "实际引擎分布": dict(engines),
        "类别准确率": round(cat_ok / n, 4),
        "优先级准确率": round(pri_ok / n, 4),
        "人工复核召回率": round(human_tp / (human_tp + human_fn), 4) if human_tp + human_fn else None,
        "人工复核误报数": human_fp,
        "人工复核漏报数": human_fn,
        "平均延迟ms": round(statistics.mean(latencies), 2),
        "P95延迟ms": round(sorted(latencies)[int(n * 0.95) - 1], 2),
        "平台模型usage记录数": len(usages),
        "错例数": len(errors),
    }
    if usages:
        metrics["平均total_tokens"] = round(
            statistics.mean(u.get("total_tokens", 0) for u in usages), 1)

    with open(os.path.join(HERE, "eval_results.json"), "w", encoding="utf-8") as f:
        json.dump({"metrics": metrics, "results": results}, f, ensure_ascii=False, indent=2)

    engine_label = ("平台模型链路" if status["platform_model_configured"]
                    else "本地规则引擎（平台模型未配置，未编造平台模型指标）")
    md = [f"# TicketPilot 评测结果\n",
          f"- 评测时间：{metrics['评测时间']}",
          f"- 评测对象：{engine_label}；实际引擎分布 {dict(engines)}",
          f"- 样本：{n} 条脱敏仿真诉求（基础集36 + 口语化困难集40 + 对抗集30），覆盖 8 类 + 其他，含紧急与安全/心理人工复核样本",
          f"- **类别准确率：{cat_ok}/{n} = {metrics['类别准确率']:.1%}**",
          f"- **优先级准确率：{pri_ok}/{n} = {metrics['优先级准确率']:.1%}**",
          f"- **人工复核召回率：{metrics['人工复核召回率']:.1%}**"
          f"（漏报 {human_fn}，误报 {human_fp}）",
          f"- 平均延迟 {metrics['平均延迟ms']} ms，P95 {metrics['P95延迟ms']} ms",
          ""]
    if usages:
        md.append(f"- 平台模型平均 total_tokens：{metrics.get('平均total_tokens')}")
    else:
        md.append("- 平台模型 token 用量：未配置平台模型，无真实数据（接入后重跑本脚本自动统计）")
    md += ["", "## 错例（逐条）", ""]
    if errors:
        for e in errors:
            md.append(f"- 「{e['text']}」期望 {e['expected']}，实际 {e['got']}")
    else:
        md.append("- 无")
    md += ["", "## 说明",
           "- 本评测集为参赛者自建脱敏仿真数据（106条），指标只反映该集上的表现，不代表真实工单准确率；困难集加入前口语说法类别准确率仅18/40；对抗集加入前多条安全边界诉求（失联、天台边、堵楼道要钱、高烧没反应等）被判为普通工单，扩充安全信号与否定句处理后修复，仍需真实脱敏工单验证。",
           "- 配置平台模型环境变量后重跑 `python3 evaluate.py`，即可得到平台模型链路的同口径指标与 token 用量。"]
    with open(os.path.join(HERE, "eval_results.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")

    # 至少2条可展示测试记录：取一条紧急、一条人工复核
    picks = []
    for want in ("P1-紧急", None):
        for r in results:
            if r in picks:
                continue
            if want and r["got"]["priority"] != want:
                continue
            if want is None and not r["got"]["human_review"]:
                continue
            picks.append(r)
            break
    lines = ["# TicketPilot 测试记录（可展示）\n",
             f"生成时间：{metrics['评测时间']}；引擎：{engine_label}。诉求均为脱敏仿真文本。\n"]
    for i, r in enumerate(picks[:3], 1):
        d = decide(r["text"], record=False)
        lines += [f"## 记录{i}：{r['text']}",
                  f"- 工单号：{d['ticket_id']}；类别：{d['category']}；优先级：{d['priority']}；"
                  f"承办部门：{d['department']}",
                  f"- 风险等级：{d['risk_level']}；人工复核：{'是' if d['human_review'] else '否'}；"
                  f"SLA首次响应：{d['sla_first_response']}；处理目标：{d['sla_resolve_target']}",
                  f"- 回复草稿：{d['reply_draft']}",
                  f"- 下一步：{d['next_action']}",
                  f"- 引擎：{d['engine']}；耗时：{d['latency_ms']} ms；"
                  f"兜底原因：{d['fallback_reason'] or '无'}；usage：{d['usage'] or '无（规则引擎）'}",
                  ""]
    lines += ["## 复赛补齐说明",
              "- 接入开放盐城OPC社区平台模型后，用同一脚本重跑，记录将自动带上平台模型 engine 与 token usage，"
              "即满足「平台模型成功调用记录 + 至少2条测试记录」。",
              "- 调用记录只保留脱敏诉求与结构化结果，不含密钥与真实个人数据。"]
    with open(os.path.join(HERE, "test_records.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
