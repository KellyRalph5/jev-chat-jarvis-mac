"""Local-only bubble classification and placement. All coordinates are top-origin points."""
from string import ascii_uppercase

import chat_context
from judge import INTENTS, Judge

OPTIONS = {
    **INTENTS,
    "催进度": "追问完成时间、是否已经完成，或要求加快进度",
    "问进度": "中性询问目前状态或反馈，不催促",
    "拒绝": "明确拒绝请求或婉拒邀请",
    "求安慰": "倾诉困扰，希望得到安慰或支持",
    "确认": "对之前的请求答复收到、好的或同意",
    "不明确": "信息不足，无法判断意图",
}
EMOTIONS = ["平静", "开心", "期待", "焦虑", "生气", "难过", "无奈", "不明确"]


class BubbleJudge(Judge):
    def classify(self, key):
        _, text, context = key
        self._load()
        prefix = context + "\n\n" if context else ""
        prompt = f"Context:\n{prefix}{text}\n\n"
        for question, choices in (
            ("这句话的真实意图是什么？", [f"{k} - {v}" for k, v in OPTIONS.items()]),
            ("最后一句话的说话人表达了什么情绪？", EMOTIONS),
        ):
            prompt += f"Question: {question}\nOptions:\n"
            prompt += "".join(f"({c}) {v}\n" for c, v in zip(ascii_uppercase, choices))
            prompt += "Answer: (\n\n"
        logits, slots = self._forward(prompt.rstrip(), 2)
        # User text can itself contain 'Answer: ('.
        result = []
        for pos, labels in zip(slots[-2:], (list(OPTIONS), EMOTIONS)):
            p = self._slot_probs([logits[pos]], len(labels), 0)
            result.append(labels[int(p.argmax())])
        return tuple(result)


def targets(title, messages, records, offset, limit):
    for i, m in enumerate(messages):
        if m.side != "them" or not m.text.strip() or min(m.w, m.h) <= 0:
            continue
        end = offset + i
        context = chat_context.context_text(records[:end + 1], end, limit)
        if not end and not m.sender and len(records[end]) == 3:
            context = ""
        yield i, (title, chat_context.model_message(m.text, context), context)


def place(messages, sizes, width, height):
    """Prefer the right edge, then the line below/above. Never cover OCR text."""
    occupied = [(m.x*width-12, m.y*height-8, (m.x+m.w)*width+12,
                 (m.y+m.h)*height+8) for m in messages]
    for i, (w, h) in sizes.items():
        left, top, right, bottom = occupied[i]
        x = min(width-w-5, max(5, left))
        for a, b in ((right+5, (top+bottom-h)/2), (x, bottom+2), (x, top-h-2)):
            if a < 0 or b < 0 or a+w > width-4 or b+h > height:
                continue
            if any(a < r and a+w > l and b < d and b+h > t for l,t,r,d in occupied):
                continue
            occupied.append((a,b,a+w,b+h))
            yield i, a, b
            break
