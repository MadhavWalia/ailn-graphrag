"""A fake chat responder that speaks LightRAG 1.5.8's prompt formats, for tests that run LightRAG.

Extraction prompts get entity and relation rows (LightRAG's ``<|#|>`` line format) for the known
names found in the fenced input text; keyword prompts get keywords JSON; anything else gets a short
answer; AILN's ``ailn.keywords`` program gets keywords per query. A chunk or query holding
``BLOCKME`` is refused like a gateway content-filter block.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Sequence

from ailn_graphrag.llm import ModelBlockedError, ModelRequest, PermanentModelError

FENCE = re.compile(r"---Input Text---\n```\n(.*?)\n```", re.DOTALL)
NAMES = ("CHC", "Customer Help Center", "Chargeback", "Card Dispute", "Merchant")
BLOCK_MARK = "BLOCKME"
TOO_LONG_MARK = "TOOLONG"  # the gateway refuses the call (HTTP 400), as for an oversized prompt


def _text(request: ModelRequest) -> str:
    return "\n".join([request.instructions, *(t.content for t in request.messages)])


def lightrag_responder(names: Sequence[str] = NAMES):
    pattern = re.compile(r"\b(" + "|".join(re.escape(n) for n in names) + r")\b")

    def respond(request: ModelRequest) -> dict:
        if request.program_id == "ailn.keywords":  # AILN's batched keyword program (query.py)
            queries = request.inputs["queries"]
            if any(BLOCK_MARK in q["text"] for q in queries):
                raise ModelBlockedError("fake content filter")
            return {
                "queries": [
                    {
                        "id": q["id"],
                        "high_level": ["card disputes"],
                        "low_level": sorted(set(pattern.findall(q["text"]))) or ["Chargeback"],
                    }
                    for q in queries
                ]
            }
        if request.program_id == "ailn.resolution.judge":  # the duplicate judge (entity/resolution.py)
            names = [e["name"] for e in request.inputs["entities"]]
            if any(BLOCK_MARK in e["description"] for e in request.inputs["entities"]):
                raise ModelBlockedError("fake content filter")
            return {"same": True, "canonical": max(names, key=len), "reason": "The same thing, named two ways."}
        prompt = request.messages[-1].content if request.messages else ""
        whole = _text(request)
        if "keyword extractor" in whole:
            if BLOCK_MARK in prompt:
                raise ModelBlockedError("fake content filter")
            return {
                "text": json.dumps({"high_level_keywords": ["card disputes"], "low_level_keywords": ["chargeback"]})
            }
        fenced = FENCE.search(prompt)
        if fenced and "Extract entities and relationships" in prompt:
            chunk = fenced.group(1)
            if BLOCK_MARK in chunk:
                raise ModelBlockedError("fake content filter")
            if TOO_LONG_MARK in chunk:  # a gateway refusal, worded as AILN's client words it
                raise PermanentModelError(
                    "lightrag.extract: rejected (HTTP 400, BadRequestError: context_length_exceeded)"
                )
            found = sorted(set(pattern.findall(chunk)))
            rows = [f"entity<|#|>{n}<|#|>Concept<|#|>{n} as described in the text." for n in found]
            rows += [
                f"relation<|#|>{a}<|#|>{b}<|#|>related<|#|>{a} relates to {b}." for a, b in itertools.pairwise(found)
            ]
            return {"text": "\n".join([*rows, "<|COMPLETE|>"])}
        if "Extract entities" in prompt or "missed" in prompt:
            return {"text": "<|COMPLETE|>"}
        return {"text": "An answer from the fake model."}

    return respond
