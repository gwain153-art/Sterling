"""A pretend Home Assistant for browser tests (Python stdlib only).

    python fake_ha.py PORT SCENARIO.json

The scenario file is re-read on every request, so a test can rewrite it to plug devices in or out
and watch Sterling follow without a restart. Format:
    {"areas": {"bedroom": ["light.desk", ...]}, "states": {"light.desk": {"state": "on", "attributes": {...}}}}
Service calls (light.turn_on etc.) update the scenario file, like a real device would.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT, SCENARIO = int(sys.argv[1]), Path(sys.argv[2])


def load():
    return json.loads(SCENARIO.read_text())


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        sc = load()
        p = self.path.split("?")[0]
        if p == "/api/":
            return self.reply(200, {"message": "API running."})
        if p == "/api/states":
            return self.reply(200, [{"entity_id": k, **v} for k, v in sc["states"].items()])
        if p.startswith("/api/calendars/"):
            return self.reply(200, sc.get("events", []))
        return self.reply(404, {"message": "not found"})

    def do_POST(self):
        sc = load()
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        p = self.path
        if p == "/api/template":
            area = json.loads(body["template"].split("area_entities(", 1)[1].split(")", 1)[0])
            return self.reply(200, json.dumps(sc["areas"].get(area, [])).encode(), "text/plain")
        if p.startswith("/api/services/"):
            _, _, _, domain, service = p.split("/")
            eid = body.get("entity_id")
            st = sc["states"].get(eid)
            if st is None and domain != "notify":
                return self.reply(400, {"message": "no such entity"})
            if domain == "light":
                st["state"] = "on" if service == "turn_on" else "off"
                if "brightness_pct" in body:
                    st.setdefault("attributes", {})["brightness"] = round(body["brightness_pct"] * 255 / 100)
            elif domain == "climate":
                st.setdefault("attributes", {})["temperature"] = body["temperature"]
            elif domain == "media_player" and service in ("media_play", "media_pause"):
                st["state"] = "playing" if service == "media_play" else "paused"
            SCENARIO.write_text(json.dumps(sc))
            with SCENARIO.with_suffix(".calls").open("a") as f:
                f.write(json.dumps([domain, service, eid]) + "\n")
            return self.reply(200, [])
        return self.reply(404, {"message": "not found"})


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
