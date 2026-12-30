"""Formulas of the model must survive JSON and be readable in Telegram."""

import json

import re

from agents import prompts
from agents.render import plain_formulas
from llm_backend import _keep_formulas


def test_latex_survives_json():
    raw = r'{"a": "$\frac{q}{r}$, \rho, \nabla, line\nnew, \\beta, tab\tend"}'
    text = json.loads(_keep_formulas(raw))["a"]
    assert text == "$\\frac{q}{r}$, \\rho, \\nabla, line\nnew, \\beta, tab\tend"


def test_latex_becomes_plain_text():
    assert plain_formulas(r"$E_y = \frac{E_{y}' + \frac{V}{c} H_z'}{\sqrt{1 - \beta^2}}$") == "E_y = (E_y' + (V)/(c) H_z')/(sqrt(1 - β^2))"
    assert plain_formulas(r"$\vec{E} = -\nabla \varphi$") == "E = -∇ φ"
    assert plain_formulas("costs 5 and a_b") == "costs 5 and a_b"


def test_armenian_answers_can_have_formulas_but_no_mixed_words():
    allowed = re.compile(prompts.ARMENIAN_ANSWER["pattern"])
    assert allowed.fullmatch("Ինտերվալը s² = c²·t² - l² է, իսկ s² > 0 դեպքում՝ ժամանակային։ E = -∇φ, x^2 <= 1")
    assert not allowed.fullmatch("դասifikացում") and not allowed.fullmatch("вес քաշ")
