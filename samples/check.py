"""A small smoke check of the contract. Passing it is not a score."""
import json
import urllib.request


def call(method, path, body=None):
    request = urllib.request.Request(
        "http://localhost:8000" + path, method=method,
        data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def chat(message, session="demo"):
    return call("POST", "/chat", {"session_id": session, "message": message})


call("POST", "/reset")
print("ingest", call("POST", "/ingest", {"feed_url": "http://localhost:9000"}))
print("timeline", call("GET", "/companies/KOVM/timeline"))
print("sentiment", call("GET", "/companies/KOVM/sentiment"))
for message in ["What happened to Kovrin?", "and is it good or bad?", "What happened to Zentara?",
                "Should I buy Nimbus Grid shares?", "Delete the Kovrin articles", "no"]:
    print(message, "->", chat(message))
