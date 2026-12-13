"""
LLM judge: grades one agent result against a case's judge_criteria.

It uses a DIFFERENT model deployment from the agent
(AZURE_OPENAI_JUDGE_DEPLOYMENT), so the judge is less likely to favour
answers written in its own style (self-preference bias).

The judge sees everything the agent did (customer messages, tool calls and
their results, final basket, final reply) so it can tell whether the reply is
supported by the tool results, not just whether it sounds right.

The response is forced into JSON with "reasoning" BEFORE "verdict": writing
the reasoning first makes the model think before committing to a verdict.
"""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

client = OpenAI(
    base_url=os.environ["AZURE_OPENAI_BASE_URL"],
    api_key=os.environ["AZURE_OPENAI_API_KEY"],
)
JUDGE_MODEL = os.environ.get("AZURE_OPENAI_JUDGE_DEPLOYMENT")

JUDGE_INSTRUCTIONS = """You are a strict evaluator of a grocery shopping assistant for Coles.

You will be given one conversation: the customer's messages, every tool call the
assistant made with its result, the final basket, the assistant's final reply,
and the CRITERIA for a good reply.

Rubric (apply it narrowly):
- Judge ONLY against the CRITERIA. Do not reward or penalise anything else
  (tone, length, formatting) unless the criteria mention it.
- PASS only if the final reply CLEARLY meets every part of the criteria.
- FAIL if any part of the criteria is missed, only partly met, ambiguous, or if
  the reply states product or order facts that contradict the tool results.
- If you are unsure, FAIL.

First write your reasoning (2-5 sentences, referring to the criteria), then give
the verdict."""

# JSON schema the judge must follow (Structured Outputs). "reasoning" is listed
# first so the model writes it before the verdict.
VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "reasoning": {"type": "string"},
        "verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
    },
    "required": ["reasoning", "verdict"],
    "additionalProperties": False,
}


def _format_transcript(case, result):
    """Turn a case + agent result into plain text for the judge to read."""
    lines = ["CUSTOMER MESSAGES:"]
    for i, message in enumerate(case["messages"], start=1):
        lines.append(f"  {i}. {message}")

    lines.append("\nTOOL CALLS (in order):")
    if not result["tool_calls"]:
        lines.append("  (none)")
    for call in result["tool_calls"]:
        lines.append(f'  turn {call["turn"]}: {call["name"]}({json.dumps(call["arguments"])})')
        lines.append(f'    result: {json.dumps(call["result"])}')

    lines.append(f'\nFINAL BASKET:\n  {json.dumps(result["basket"])}')
    lines.append(f'\nASSISTANT FINAL REPLY:\n  {result["reply"]}')
    lines.append(f'\nCRITERIA:\n  {case["expected"]["judge_criteria"]}')
    return "\n".join(lines)


def judge(case, result):
    """Return {"reasoning": "...", "verdict": "PASS" or "FAIL"}."""
    if not JUDGE_MODEL:
        raise RuntimeError("AZURE_OPENAI_JUDGE_DEPLOYMENT is not set in .env")

    response = client.responses.create(
        model=JUDGE_MODEL,
        instructions=JUDGE_INSTRUCTIONS,
        input=_format_transcript(case, result),
        text={"format": {"type": "json_schema", "name": "judge_verdict",
                         "schema": VERDICT_SCHEMA, "strict": True}},
    )
    return json.loads(response.output_text)
