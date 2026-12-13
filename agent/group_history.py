#!/usr/bin/env python3
"""
group_history.py - let the model group the shopper's search-history requests.

stdin : {"requests": ["...", "..."]}
stdout: {"groups": [{"label": "...", "members": [0, 2]}, ...], "model": "..."}
        or {"fallback": true, "reason": "..."} on any failure

The MODEL proposes the grouping; this CODE validates it (every index 0..n-1
appears exactly once, unknown indices are dropped, missing ones become singleton
groups). On any error it prints {"fallback": true} so the dashboard uses its
deterministic grouping instead. Read-only; one cheap OpenRouter call.
"""

import json
import os
import sys
import urllib.request

import envfile  # stdlib .env loader (secrets live in .env, never in code)

envfile.load_dotenv()

MODEL = os.environ.get("CMF_MODEL", "deepseek/deepseek-v4.1-flash")
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

SYSTEM = """You group a shopper's search-history requests into product clusters.
Return STRICT JSON only, no prose:
{"groups":[{"label":"<short shared product label>","members":[<index>, ...]}]}

Rules:
- `members` are 0-based indices into the input list.
- Every index MUST appear in exactly one group.
- `label` = the shortest shared product name (e.g. "iPhone 6s", "Apple Pencil 2").
- Group requests for the SAME product together, even when they differ by a form
  word (battery, screen, replacement, case, used/new).
- Keep genuinely different products APART: do NOT merge "Apple Pencil 2" with
  "Apple Pencil Pro", nor "iPhone 6s" with "iPhone 6s Plus".
- Prefer more groups over a wrong merge."""


def call_model(requests):
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("missing OPENROUTER_API_KEY")
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": json.dumps(
                         {"requests": requests}, ensure_ascii=False)}],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }).encode()
    req = urllib.request.Request(OPENROUTER_URL, data=body, headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode())
    return data["choices"][0]["message"]["content"]


def validate(raw, requests):
    """Turn the model's JSON into a safe grouping. Raises on unusable output."""
    obj = json.loads(raw)
    groups = obj.get("groups")
    if not isinstance(groups, list):
        raise ValueError("model returned no 'groups' list")
    n = len(requests)
    seen, out = set(), []
    for g in groups:
        if not isinstance(g, dict) or not isinstance(g.get("members"), list):
            continue
        members = []
        for i in g["members"]:
            if isinstance(i, int) and 0 <= i < n and i not in seen:
                seen.add(i)
                members.append(i)
        if members:
            label = str(g.get("label") or "").strip() or f"Group {len(out) + 1}"
            out.append({"label": label, "members": members})
    for i in range(n):                      # any index the model dropped -> own row
        if i not in seen:
            out.append({"label": requests[i], "members": [i]})
    if not out:
        raise ValueError("no usable groups")
    return out


def main():
    try:
        payload = json.load(sys.stdin)
        requests = payload["requests"]
        if not isinstance(requests, list) or not all(isinstance(r, str) for r in requests):
            raise ValueError("'requests' must be a list of strings")
        if len(requests) < 2:
            raise ValueError("need at least 2 requests")
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"fallback": True, "reason": f"bad input: {exc}"}))
        return
    try:
        groups = validate(call_model(requests), requests)
        print(json.dumps({"groups": groups, "model": MODEL}))
    except Exception as exc:  # noqa: BLE001 - honest fallback, never fabricate
        print(json.dumps({"fallback": True, "reason": str(exc)[:200]}))


if __name__ == "__main__":
    main()
