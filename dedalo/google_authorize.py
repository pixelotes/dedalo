"""Authorizes a Google account for the tools of `agent_google` and leaves the result in the clipboard.

    python3 -m dedalo.google_authorize client_secret_xxx.json

It runs on the computer of the owner, from the folder of the repository, with nothing but the standard library: the file is the OAuth client of type
"Desktop app" downloaded from the Google Cloud console. It opens the browser, the owner accepts, and what has to be
pasted in the secret `agent-google` goes to the clipboard. It is never printed or written to disk.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
_AUTH = "https://www.googleapis.com/auth/"
# The same as agent_google.SCOPES (a test compares them): this file runs without the rest of Dédalo
SCOPES = tuple(_AUTH + s for s in (
    "gmail.messages.readonly", "gmail.drafts.create", "calendar.calendarlist.readonly", "calendar.events.readonly", "calendar.events.owned",
))
WAIT = 300


def client_of(path: str) -> dict[str, str]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    client = data.get("installed") if isinstance(data, dict) else None
    if not isinstance(client, dict) or not client.get("client_id") or not client.get("client_secret"):
        raise SystemExit("That file is not an OAuth client of type 'Desktop app'.")
    return client


def authorization_url(client_id: str, redirect: str, state: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": " ".join(SCOPES), "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent",
    })


def wait_for_code(server: http.server.HTTPServer, state: str, wait: float = WAIT) -> str:
    """The code that Google sends to this computer. Any other request is ignored."""
    until = time.monotonic() + wait
    while not server.answer and time.monotonic() < until:  # type: ignore[attr-defined]
        server.timeout = max(0.1, until - time.monotonic())
        server.handle_request()
    answer = server.answer  # type: ignore[attr-defined]
    if not answer:
        raise SystemExit("Nobody accepted in time. Run it again.")
    if "code" not in answer:
        raise SystemExit(f"Google did not authorize it: {answer.get('error', 'unknown')}")
    return answer["code"]


def listener(state: str) -> http.server.HTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
            ours = secrets.compare_digest(query.get("state", "").encode(), state.encode()) and ("code" in query or "error" in query)
            if ours:
                self.server.answer = query  # type: ignore[attr-defined]
            self.send_response(200 if ours else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. Close this tab and go back to the terminal." if ours else b"Not found")

        def log_message(self, *_args: object) -> None:
            """Nothing: the address holds the code."""

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server.answer = {}  # type: ignore[attr-defined]
    return server


def exchange(client: dict[str, str], code: str, redirect: str, verifier: str) -> dict[str, str]:
    form = urllib.parse.urlencode({
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "code_verifier": verifier,
        "client_id": client["client_id"], "client_secret": client["client_secret"],
    }).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(TOKEN_URL, data=form), timeout=20) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Google refused the exchange (HTTP {exc.code}).") from None
    except urllib.error.URLError as exc:
        raise SystemExit(f"Could not reach Google: {exc.reason}") from None
    if not data.get("refresh_token"):
        raise SystemExit("Google did not give a lasting authorization. Run it again.")
    return {
        "type": "authorized_user", "client_id": client["client_id"], "client_secret": client["client_secret"],
        "refresh_token": data["refresh_token"], "scope": str(data.get("scope") or ""),
    }


def copy(text: str) -> bool:
    for command in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["clip"]):
        if shutil.which(command[0]):
            return subprocess.run(command, input=text.encode(), check=False).returncode == 0
    return False


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: python3 -m dedalo.google_authorize client_secret_xxx.json")
        return 2
    client = client_of(argv[1])
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    with listener(state) as server:
        redirect = f"http://127.0.0.1:{server.server_port}"
        url = authorization_url(client["client_id"], redirect, state, verifier)
        print("Accept in the browser. If it does not open, go to:\n\n" + url + "\n")
        webbrowser.open(url)
        code = wait_for_code(server, state)
    account = exchange(client, code, redirect, verifier)
    missing = [s.removeprefix(_AUTH) for s in SCOPES if s not in account["scope"].split()]
    if missing:
        print("Not accepted, so some tools will be missing: " + ", ".join(missing))
    if not copy(json.dumps(account)):
        print("There is no clipboard to leave it in, so nothing was saved. Run it on a computer with a desktop.")
        return 1
    print("Copied. Paste it in Dédalo, in Secrets, with the name agent-google. Then copy anything else to empty the clipboard.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
