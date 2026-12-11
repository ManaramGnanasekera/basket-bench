"""Run a few example conversations through agent v1 and print what happened."""

import json

from agent.agent import run_conversation

EXAMPLES = [
    ["Add 2L full cream milk"],
    ["Add Vegemite 380g"],
    ["I want to buy some apples",
     "No, I've changed my mind, I need to buy grapes"],
]

for messages in EXAMPLES:
    print("=" * 70)
    for m in messages:
        print("CUSTOMER:", m)

    result = run_conversation(messages, prompt_version="v1")

    print("\nAGENT:", result["reply"])
    print("\nBASKET:", json.dumps(result["basket"], indent=2))
    print("\nTOOL CALLS:")
    for c in result["tool_calls"]:
        print(f'  turn {c["turn"]}: {c["name"]}({json.dumps(c["arguments"])})')
        print(f'      -> {json.dumps(c["result"])[:200]}')
    print("\nTrace:", result["trace_file"])
