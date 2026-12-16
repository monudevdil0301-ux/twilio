"""Small deployment smoke test for a running BIZORA instance."""
import argparse
import base64
import json
import sys
import urllib.error
import urllib.request


def get(url, auth=None):
    request = urllib.request.Request(url)
    if auth:
        raw = f"{auth[0]}:{auth[1]}".encode()
        request.add_header("Authorization", "Basic " + base64.b64encode(raw).decode())
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.status, response.read().decode("utf-8", "replace")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base_url", help="e.g. https://bizora.example.com")
    parser.add_argument("--user")
    parser.add_argument("--password")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    failed = False
    try:
        status, body = get(base + "/health")
        payload = json.loads(body)
        ok = status == 200 and payload.get("status") == "ok"
        print(("PASS" if ok else "FAIL") + " /health " + body)
        failed |= not ok
    except Exception as exc:
        print(f"FAIL /health: {exc}")
        failed = True
    try:
        auth = (args.user, args.password) if args.user and args.password else None
        status, body = get(base + "/api/overview", auth)
        ok = status == 200
        print(("PASS" if ok else "FAIL") + " /api/overview (authenticated if credentials supplied)")
        failed |= not ok
    except urllib.error.HTTPError as exc:
        print(f"FAIL /api/overview: HTTP {exc.code}; provide --user and --password for production")
        failed = True
    except Exception as exc:
        print(f"FAIL /api/overview: {exc}")
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
