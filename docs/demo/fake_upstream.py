"""Stand-in for api.anthropic.com used by the README demo.

It prints the request body exactly as it arrives, which is the point of the
demo: what you see here is what would have left the machine. It then answers
with the placeholder tokens still in place, so the recording also shows
pii-hole putting the real values back on the way in.

Not part of the package. Run it only to reproduce docs/demo/demo.gif.
"""

from __future__ import annotations

import json

from fastapi import FastAPI, Request

app = FastAPI()

RED = "\033[31m"
DIM = "\033[2m"
OFF = "\033[0m"


@app.post("/v1/messages")
async def messages(request: Request) -> dict:
    body = await request.json()
    prompt = body["messages"][0]["content"]
    print(f"{DIM}what api.anthropic.com actually received:{OFF}")
    print(f"{RED}{json.dumps(prompt, ensure_ascii=False)}{OFF}", flush=True)
    return {
        "id": "msg_demo",
        "type": "message",
        "role": "assistant",
        "model": body.get("model", "claude-opus-4-8"),
        "content": [
            {
                "type": "text",
                "text": "Understood — I will email [PERSON_1] at [EMAIL_1] "
                "and rotate [SECRET_1] on [IP_1].",
            }
        ],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 42, "output_tokens": 24},
    }
