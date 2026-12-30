"""A stand-in for the local model, so the tests run without a GPU or a server."""

from __future__ import annotations

import re
from copy import deepcopy

import pymupdf

PLAN = {
    "objectives": [
        {"text": "Explain why transfer learning saves data", "slides": [1]},
        {"text": "Compare feature extraction and fine-tuning", "slides": [3]},
        {"text": "Choose a strategy for a small dataset", "slides": [3]},
    ],
    "segments": [
        {"kind": "introduction", "title": "Why reuse a model", "minutes": 5, "teacher": "Shows the cost of training.", "students": "Guess the cost.", "slides": [1]},
        {"kind": "explanation", "title": "Backbone and head", "minutes": 10, "teacher": "Explains that the backbone extracts features.", "students": "Take notes.", "slides": [2]},
        {"kind": "example", "title": "Medical images", "minutes": 10, "teacher": "Freezes the backbone for 300 images.", "students": "Predict the result.", "slides": [2, 3]},
        {"kind": "exercise", "title": "Pick a strategy", "minutes": 15, "teacher": "Gives three cases.", "students": "Solve in pairs.", "slides": [3]},
        {"kind": "recap", "title": "Main points", "minutes": 5, "teacher": "Repeats the two strategies.", "students": "Write one sentence.", "slides": [3]},
    ],
    "exercises": [
        {"title": "Pick a strategy", "task": "You have 50 X-ray images. What do you train?", "answer": "Only the new head.", "slides": [3]}
    ],
}

ANSWERS = {
    "summary": {"title": "Transfer Learning Basics", "summary": "The lecture shows how to reuse a trained network."},
    "concepts": {
        "concepts": [
            {"name": n, "explanation": f"About {n}.", "slides": [s, 99]}
            for n, s in [("transfer learning", 1), ("backbone", 2), ("head", 2), ("fine-tuning", 3)]
        ],
        "prerequisites": ["Neural networks", "Gradient descent"],
        "terms": ["backbone", "head", "fine-tuning", "softmax"],
    },
    "queries": {"queries": ["transfer learning explained", "fine-tuning tutorial", "cnn filters visual"]},
    "pick links": {"picks": [{"id": 2, "why": "Clear guide."}, {"id": 77, "why": "Invented."}, {"id": 1, "why": "Official docs."}]},
    "plan": PLAN,
    "revise": PLAN,
    "review": {
        "issues": [],
        "claims": [
            {"claim": "The backbone extracts features", "source": "slides", "slides": [2]},
            {"claim": "Volcanoes produce basalt lava", "source": "slides", "slides": [1]},
            {"claim": "GPUs are fast", "source": "general knowledge", "slides": []},
            {"claim": "Fine-tuning updates all weights", "source": "slides", "slides": [3]},
        ],
    },
    "email": {"subject": "Lesson plan", "body": "The plan is attached.\n\nPlease check the timing."},
}


class FakeLLM:
    context_tokens = 16384

    def __init__(self, **changes):
        self.answers = {**deepcopy(ANSWERS), **changes}
        self.labels: list[str] = []
        self.ready = True

    async def is_ready(self) -> bool:
        return self.ready

    async def close(self) -> None:
        pass

    async def generate_json(self, messages, schema, temperature=0.3, max_tokens=1000, label=""):
        self.labels.append(label)
        if label == "translate":
            numbers = re.findall(r"^(\d+)\. ", messages[1]["content"].split("TEXTS")[1], flags=re.M)
            return {"items": [{"id": int(n), "text": f"Հայերեն տեքստ {n}"} for n in numbers]}
        answer = self.answers[label]
        if isinstance(answer, Exception):
            raise answer
        return deepcopy(answer)


def make_pdf(path, pages: list[list[str]], footer: bool = True):
    doc = pymupdf.open()
    for i, lines in enumerate(pages, start=1):
        page = doc.new_page(width=400, height=300)
        for row, line in enumerate(lines):
            page.insert_text((30, 40 + 20 * row), line, fontsize=12)
        if footer:
            page.insert_text((30, 290), f"A. Teacher    Deep Learning    {i} / {len(pages)}", fontsize=8)
    doc.save(path)
    return path


LECTURE = [
    ["Transfer learning", "Training from scratch needs a lot of data and many days of GPU time."],
    ["Backbone and head", "The backbone extracts features from the image."],
    ["Backbone and head", "The backbone extracts features from the image.", "The head gives the class scores."],
    ["Two strategies", "Feature extraction trains only the new head.", "Fine-tuning updates all weights slowly."],
]
