"""The categorical palette's slots (LDR-0055, LDR-0058): 1–8 dots, 9–16 rings, then "Other"."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ailn_graphrag.console.entities import COLOURS
from ailn_graphrag.console.graph import palette
from ailn_graphrag.entity.legend import LegendError, LegendType, check

CSS = Path(__file__).parents[2] / "src/ailn_graphrag/console/static/console.css"


def test_rank_colours_sixteen_types_then_other():
    types = [(f"t{i}", 100 - i) for i in range(20)]
    slots = palette(types)
    assert slots["t0"] == 1 and slots["t8"] == 9 and slots["t15"] == 16
    assert "t16" not in slots  # the 17th type is "Other"


def test_legend_slots_go_to_sixteen():
    assert check([LegendType("A", slot=9), LegendType("B", slot=16)])[1].slot == 16
    with pytest.raises(LegendError, match="1 to 16"):
        check([LegendType("A", slot=17)])


def test_every_slot_has_a_name_and_a_token_in_both_themes():
    assert sorted(COLOURS) == list(range(1, 17))
    assert all(COLOURS[n].endswith(" ring") for n in range(9, 17))
    css = CSS.read_text()
    for n in range(1, 17):
        assert len(re.findall(rf"--cat-{n}: #[0-9a-f]{{6}};", css)) == 3, n  # light, dark by preference, dark chosen
        assert f".cat-{n} {{" in css
