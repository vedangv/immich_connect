"""The default transport and the multipart body, against a throwaway HTTP server on 127.0.0.1 (not Immich)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from helpers import FAKE_KEY, jpeg, sha1
from ready_to_post.immich import ImmichClient


def serve(handler_cls):
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_upload_over_real_http_and_no_redirect_following():
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.update(path=self.path, key=self.headers["x-api-key"], checksum=self.headers["x-immich-checksum"],
                        ctype=self.headers["Content-Type"], body=body)
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"id": "11111111-1111-4111-8111-111111111111", "status": "created"}).encode())

        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/steal")
            self.end_headers()

    server = serve(H)
    try:
        client = ImmichClient(f"http://127.0.0.1:{server.server_port}/api", FAKE_KEY, timeout=5)
        data = jpeg(1)
        out = client.upload("01.jpg", data, sha1(data))
        assert out["status"] == "created"
        assert seen["path"] == "/api/assets" and seen["key"] == FAKE_KEY and seen["checksum"] == sha1(data)
        assert seen["ctype"].startswith("multipart/form-data; boundary=")
        assert b'name="assetData"; filename="01.jpg"' in seen["body"] and data in seen["body"]
        assert b'name="fileCreatedAt"' in seen["body"] and b'name="fileModifiedAt"' in seen["body"]
        import pytest
        from ready_to_post.immich import ImmichError
        with pytest.raises(ImmichError) as exc:
            client.find_album("x")                      # the 302 is not followed: the key goes nowhere else
        assert "302" in str(exc.value) or "failed" in str(exc.value)
        assert FAKE_KEY not in str(exc.value)
    finally:
        server.shutdown()
