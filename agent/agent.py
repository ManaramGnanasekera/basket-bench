"""
The agent: a tool-calling loop around the Azure OpenAI Responses API.

How one customer message is handled:
  1. Send the conversation so far + the tool definitions to the model.
  2. If the model asks for tool calls, run them and append their results
     to the conversation, then go back to step 1.
  3. If the model asks for no tools, its text is the reply to the customer.

Every model call and tool call is written to results/traces/<timestamp>.jsonl.
"""

import json
import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from agent.tools import TOOL_SCHEMAS, ShopTools

ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
TRACES_DIR = ROOT / "results" / "traces"

MAX_STEPS_PER_TURN = 10  # safety limit so a confused model can't loop forever

# Same connection setup as hello_azure.py: values come from .env.
load_dotenv(ROOT / ".env")
client = OpenAI(
    base_url=os.environ["AZURE_OPENAI_BASE_URL"],
    api_key=os.environ["AZURE_OPENAI_API_KEY"],
)
MODEL = os.environ["AZURE_OPENAI_DEPLOYMENT"]


def load_prompt(version):
    """Read the system prompt for a version, e.g. 'v1' -> agent/prompts/v1.txt."""
    return (PROMPTS_DIR / f"{version}.txt").read_text(encoding="utf-8")


class Tracer:
    """Appends one JSON object per line to a trace file."""

    def __init__(self):
        TRACES_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")  # microseconds keep names unique
        self.path = TRACES_DIR / f"{stamp}.jsonl"

    def log(self, event_type, **data):
        record = {"time": datetime.now().isoformat(), "type": event_type, **data}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")


def run_conversation(user_messages, prompt_version="v1"):
    """Run a whole conversation and return what happened.

    user_messages: list of customer messages, sent one turn at a time, e.g.
        ["I want to buy some apples", "No, I need grapes instead"]

    Returns a dict:
        reply       - the agent's final reply (to the last message)
        basket      - the final basket (items and total)
        tool_calls  - every tool call: turn, name, arguments, result
        trace_file  - path of the JSONL trace
    """
    instructions = load_prompt(prompt_version)
    tools = ShopTools()  # fresh data and an empty basket for every conversation
    tracer = Tracer()
    tracer.log("conversation_start", prompt_version=prompt_version, model=MODEL,
               user_messages=user_messages)

    conversation = []  # the full history we send to the model on every call
    tool_calls = []
    reply = ""

    for turn, user_message in enumerate(user_messages, start=1):
        conversation.append({"role": "user", "content": user_message})
        tracer.log("user_message", turn=turn, content=user_message)

        for step in range(1, MAX_STEPS_PER_TURN + 1):
            # --- 1. Ask the model what to do next -----------------------------
            response = client.responses.create(
                model=MODEL,
                instructions=instructions,  # the system prompt
                input=conversation,
                tools=TOOL_SCHEMAS,
            )
            tracer.log(
                "model_call", turn=turn, step=step,
                output=[item.model_dump() for item in response.output],
                usage=response.usage.model_dump() if response.usage else None,
            )

            # Keep everything the model produced (text, tool calls, reasoning)
            # in the history so the next call sees it.
            conversation += response.output

            # --- 2. Run any tool calls it asked for --------------------------
            calls = [item for item in response.output if item.type == "function_call"]
            if not calls:
                # --- 3. No tools requested: this is the reply -----------------
                reply = response.output_text
                tracer.log("assistant_reply", turn=turn, content=reply)
                break

            for call in calls:
                try:
                    arguments = json.loads(call.arguments or "{}")
                    result = tools.call(call.name, arguments)
                except json.JSONDecodeError:
                    arguments = call.arguments
                    result = {"error": "Tool arguments were not valid JSON."}

                tool_calls.append({"turn": turn, "name": call.name,
                                   "arguments": arguments, "result": result})
                tracer.log("tool_call", turn=turn, step=step, name=call.name,
                           arguments=arguments, result=result)

                # Send the result back, linked to the call by its call_id.
                conversation.append({
                    "type": "function_call_output",
                    "call_id": call.call_id,
                    "output": json.dumps(result),
                })
        else:
            # The for-loop ran out of steps without a final reply.
            reply = "Sorry, I couldn't finish that request. Please try again."
            tracer.log("step_limit_reached", turn=turn)

    basket = tools.view_basket()
    tracer.log("conversation_end", reply=reply, basket=basket)
    return {"reply": reply, "basket": basket, "tool_calls": tool_calls,
            "trace_file": str(tracer.path)}
