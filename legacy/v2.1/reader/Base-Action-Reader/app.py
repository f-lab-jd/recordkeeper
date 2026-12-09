#!/usr/bin/env python3
import argparse
import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from evidence import Issue, action_id, collect, inspect

ROOT = Path(__file__).resolve().parent


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        files = {"/":("index.html","text/html"), "/style.css":("style.css","text/css"),
                 "/reader.js":("reader.js","text/javascript"), "/examples.json":("examples.json","application/json")}
        if url.path in files:
            name, kind = files[url.path]
            body = (ROOT/name).read_bytes()
        elif url.path == "/action":
            query = parse_qs(url.query)
            kind = "application/json"
            try:
                key = action_id(query.get("id",[""])[0])
                if query.get("source",["live"])[0]=="saved":
                    path = ROOT/"snapshots"/(key+".json")
                    if not path.is_file():
                        raise Issue("notfound","No saved copy of this ID. Choose Live lookup.")
                    raw = json.loads(path.read_text())
                else:
                    raw = collect(key)
                result = inspect(key,raw)
                result["receipts"] = {e["tx"]:raw["proofs"][e["tx"]]["receipt"] for e in result["events"]}
            except Issue as e:
                result = {"state":e.state,"message":str(e)}
            except (ValueError,KeyError,AttributeError,IndexError,TypeError,ArithmeticError,OSError):
                result = {"state":"unverified","message":"Incomplete or unreadable data. No calculation is available."}
            body = json.dumps(result).encode()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type",kind+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--port",type=int,default=0)
    args=parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1",args.port), Handler) as http:
        url=f"http://127.0.0.1:{http.server_port}/"
        print(url,flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
