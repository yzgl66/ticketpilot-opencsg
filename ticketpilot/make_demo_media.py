#!/usr/bin/env python3
"""生成演示截图与短演示视频：画面数据来自 decide() 的真实输出（规则引擎）。"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app import decide, department_load  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.dirname(HERE)
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
W, H = 1280, 720
BG, CARD, INK, MUT, BLUE = "#f4f6fb", "#ffffff", "#17233b", "#5b6b8c", "#2456d6"


def font(size):
    return ImageFont.truetype(FONT, size)


def wrap(draw, text, f, width):
    lines, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=f) > width and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def frame(title, subtitle, body_lines, accent=BLUE):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([60, 50, W - 60, H - 50], 24, fill=CARD)
    d.rectangle([60, 50, 72, H - 50], fill=accent)
    d.text((110, 84), title, font=font(40), fill=INK)
    d.text((110, 142), subtitle, font=font(24), fill=MUT)
    y = 210
    for line, size, color in body_lines:
        for ln in wrap(d, line, font(size), W - 260):
            d.text((110, y), ln, font=font(size), fill=color)
            y += size + 16
        y += 8
    d.text((110, H - 110), "工单分流官 TicketPilot · 开放引力OPC先锋挑战赛（盐城站）· 演示数据为脱敏仿真诉求",
           font=font(20), fill=MUT)
    return img


def result_lines(d):
    return [
        (f"诉求：{d['text']}", 28, INK),
        (f"类别 {d['category']}　优先级 {d['priority']}　承办部门 {d['department']}", 28, BLUE),
        (f"风险等级 {d['risk_level']}　人工复核 {'是' if d['human_review'] else '否'}　"
         f"SLA首次响应 {d['sla_first_response']}　处理目标 {d['sla_resolve_target']}", 26, INK),
        (f"回复草稿：{d['reply_draft']}", 24, "#166534"),
        (f"下一步：{d['next_action']}（引擎 {d['engine']}）", 24, MUT),
    ]


def main():
    d1 = decide("寝室天花板滴水，床都湿了", record=False)
    d2 = decide("室友说不想活了，我很担心", record=False)
    load = department_load()
    frames = [
        frame("一句话诉求 → 结构化分流决策",
              "v3：口语化识别 · 安全边界对抗修复 · 相似历史工单 · 部门负载提示 · 批量分流 · CSV导出",
              [("目标用户：高校/园区综合服务大厅受理人员与学生、入驻企业", 28, INK),
               ("核心功能：类别 / 优先级 / 部门 / 风险 / 人工复核 / SLA时效 / 回复草稿", 28, INK),
               ("平台模型优先，本地规则引擎离线兜底并记录兜底原因", 28, INK),
               ("每单附 top3 相似历史案例与处置参考；负载高时提示错峰，安全/P1不改派", 26, BLUE)]),
        frame("演示1：口语化诉求识别", "“寝室天花板滴水”也能正确分流，并附相似历史工单", result_lines(d1) + [(f"相似案例：{d1['similar_cases'][0]['text']}（相似度 {d1['similar_cases'][0]['similarity']}）", 24, BLUE)], "#dc2626"),
        frame("演示2：心理危机人工复核", "安全/心理类自动标记人工复核，不因部门负载改派", result_lines(d2), "#b91c1c"),
        frame("评测结果（106条脱敏仿真诉求）",
              "基础36 + 口语化困难40 + 对抗30；本地规则引擎实测，平台模型接入后同脚本重跑",
              [("类别准确率 106/106 = 100%　优先级准确率 105/106 = 99.1%", 30, BLUE),
               ("人工复核召回率 100%（漏报0 / 误报0）", 30, BLUE),
               ("18项自动化测试全过；唯一错例半夜敲门期望P3实际P2，如实保留；自建仿真集，不代表真实工单准确率", 26, MUT),
               ("对抗集修复前人工复核漏报10条，扩充安全信号后漏报0，仍需真实脱敏工单验证", 24, MUT)]),
    ]
    shot = os.path.join(OUT, "演示截图.png")
    frames[1].save(shot)
    tmp = "/tmp/tp_frames"
    os.makedirs(tmp, exist_ok=True)
    for i, fr in enumerate(frames):
        fr.save(os.path.join(tmp, f"f{i}.png"))
    video = os.path.join(OUT, "演示视频.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-framerate", "1/3", "-i", os.path.join(tmp, "f%d.png"),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30", video],
        check=True, capture_output=True)
    print(shot)
    print(video)


if __name__ == "__main__":
    main()
