"""Protocol, deadline, memory-bound, proxy-isolation, and fallback tests for local Gradio TTS."""
from __future__ import annotations

import http.server
import json
import os
import socket
import socketserver
import threading
import time
import unittest
import urllib.request
from unittest.mock import patch

from ainotepro.services.audio import _gradio_transport as gt
from ainotepro.services.audio.breeze_gradio import (
    BreezeGradioProvider,
    BreezeProbeError,
    BreezeValidationError,
)
from ainotepro.services.audio.kokoro_gradio import (
    KokoroDownloadError,
    KokoroError,
    KokoroGradioProvider,
    KokoroProbeError,
    KokoroQueueError,
    KokoroValidationError,
)
from ainotepro.services.provider_factory import create_provider


def _valid_mp3(extra_bytes=0):
    # MPEG-1 Layer III 128 kbps @ 44100 Hz: frame header 0xFFFB9004 -> frame_len = 417 bytes.
    hdr = bytes([0xFF, 0xFB, 0x90, 0x04])
    frame = hdr + b"\x00" * (417 - 4)
    return frame + hdr + b"\x00" * (max(128, 417 - 4) + extra_bytes)


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _start_server(handler_cls):
    server = _ThreadedHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


class LocalGradioTransportTests(unittest.TestCase):
    def test_provider_factory_registers_breeze_and_kokoro(self):
        self.assertIsInstance(create_provider("audio", "breeze_gradio", {}), BreezeGradioProvider)
        self.assertIsInstance(create_provider("audio", "kokoro_gradio", {}), KokoroGradioProvider)

    def test_breeze_synthesize_sends_fixed_d02_and_only_reads_first_output(self):
        mp3 = _valid_mp3()
        seen_posts = []
        file_hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                seen_posts.append(json.loads(self.rfile.read(length)))
                body = json.dumps({"event_id": "evt1"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/gradio_api/call/synthesize/evt1"):
                    # Second output deliberately points to an invalid cross-origin URL;
                    # B02 requires Breeze to never parse, request, or compare the second output.
                    payload = [
                        {"url": "/gradio_api/file=/tmp/first.mp3"},
                        {"url": "http://evil.example/second.mp3"},
                        "Done",
                    ]
                    body = f"event: complete\ndata: {json.dumps(payload)}\n\n".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/gradio_api/file="):
                    file_hits.append(self.path)
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/mpeg")
                    self.send_header("Content-Length", str(len(mp3)))
                    self.end_headers()
                    self.wfile.write(mp3)
                else:
                    self.send_response(404)
                    self.end_headers()

        server, base = _start_server(Handler)
        try:
            out = BreezeGradioProvider().generate(
                "Hello studio",
                {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.1},
            )
            self.assertEqual(out, mp3)
            self.assertEqual(seen_posts, [{"data": ["Hello studio", "registered:us_female__Emma", 1.1, "", 42, 1]}])
            self.assertEqual(file_hits, ["/gradio_api/file=/tmp/first.mp3"])
        finally:
            server.shutdown()
            server.server_close()

    def test_breeze_first_output_failure_never_falls_back_to_second(self):
        mp3 = _valid_mp3()
        file_hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.dumps({"event_id": "evt1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/gradio_api/call/synthesize/evt1"):
                    payload = [
                        {"url": "/gradio_api/file=/tmp/corrupt.mp3"},
                        {"url": "/gradio_api/file=/tmp/valid.mp3"},
                        "Done",
                    ]
                    body = f"event: complete\ndata: {json.dumps(payload)}\n\n".encode()
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.endswith("corrupt.mp3"):
                    file_hits.append(self.path)
                    bad = b"not-an-mp3" * 30
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(bad)))
                    self.end_headers()
                    self.wfile.write(bad)
                elif self.path.endswith("valid.mp3"):
                    file_hits.append(self.path)
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(mp3)))
                    self.end_headers()
                    self.wfile.write(mp3)

        server, base = _start_server(Handler)
        try:
            with self.assertRaises(BreezeValidationError):
                BreezeGradioProvider().generate(
                    "Hello", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0}
                )
            self.assertEqual(file_hits, ["/gradio_api/file=/tmp/corrupt.mp3"])
        finally:
            server.shutdown()
            server.server_close()

    def test_kokoro_ignores_second_output_and_downloads_only_first(self):
        mp3_a = _valid_mp3(extra_bytes=1)
        hits = []
        second_payloads = [
            {"url": "/gradio_api/file=/tmp/b.mp3"},
            None,
            "",
            "https://untrusted.example/other.mp3",
            12345,
        ]
        current = {"idx": 0}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.dumps({"event_id": "evt1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                hits.append(self.path)
                if self.path.startswith("/gradio_api/call/synthesize/evt1"):
                    payload = [
                        {"url": "/gradio_api/file=/tmp/a.mp3"},
                        second_payloads[current["idx"]],
                        "Done",
                    ]
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(f"event: complete\ndata: {json.dumps(payload)}\n\n".encode())
                elif self.path.endswith("a.mp3"):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(mp3_a)))
                    self.end_headers()
                    self.wfile.write(mp3_a)
                else:
                    raise AssertionError(f"Unexpected request to second output: {self.path}")

        server, base = _start_server(Handler)
        try:
            for idx in range(len(second_payloads)):
                current["idx"] = idx
                hits.clear()
                data = KokoroGradioProvider().generate("Hello", {"base_url": base, "voice": "af_heart", "speed": 1.0})
                self.assertEqual(data, mp3_a)
                file_hits = [p for p in hits if p.startswith("/gradio_api/file=")]
                self.assertEqual(file_hits, ["/gradio_api/file=/tmp/a.mp3"])
        finally:
            server.shutdown()
            server.server_close()

    def test_t02a_heartbeat_only_sse_and_stage_independence(self):
        mp3 = _valid_mp3()

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.dumps({"event_id": "hb1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/gradio_api/call/synthesize/hb1"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for _ in range(3):
                        self.wfile.write(b"event: heartbeat\ndata: null\n\n")
                        self.wfile.flush()
                        time.sleep(0.05)
                    payload = [{"url": "/gradio_api/file=/tmp/out.mp3"}, {"url": "/gradio_api/file=/tmp/out.mp3"}, "ok"]
                    self.wfile.write(f"event: complete\ndata: {json.dumps(payload)}\n\n".encode())
                    self.wfile.flush()
                elif self.path.startswith("/gradio_api/file="):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(mp3)))
                    self.end_headers()
                    self.wfile.write(mp3)

        server, base = _start_server(Handler)
        try:
            # Verify heartbeat-only SSE completes well within injected timeout even without generating/started events.
            out = KokoroGradioProvider().generate(
                "Hello", {"base_url": base, "voice": "zf_xiaobei", "speed": 1.0}, timeout=2.0
            )
            self.assertEqual(out, mp3)
        finally:
            server.shutdown()
            server.server_close()

    def test_t02b_slow_drip_headers_sse_and_mp3_abort_within_wall_clock_deadline(self):
        mp3 = _valid_mp3()

        class SlowHandler(http.server.BaseHTTPRequestHandler):
            mode = "headers"
            active_handlers = 0

            def log_message(self, *_):
                pass

            def do_POST(self):
                if self.mode == "headers":
                    time.sleep(1.0)
                    return
                body = json.dumps({"event_id": "slow1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                SlowHandler.active_handlers += 1
                try:
                    if self.path.startswith("/gradio_api/call/synthesize/slow1"):
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()
                        if self.mode == "sse_drip":
                            # Send partial line without newline every 0.05s; must still fail at total deadline!
                            for _ in range(40):
                                self.wfile.write(b"data: x")
                                self.wfile.flush()
                                time.sleep(0.05)
                        elif self.mode == "heartbeat_drip":
                            for _ in range(40):
                                self.wfile.write(b"event: heartbeat\ndata: null\n\n")
                                self.wfile.flush()
                                time.sleep(0.05)
                        else:
                            payload = [
                                {"url": "/gradio_api/file=/tmp/slow.mp3"},
                                {"url": "/gradio_api/file=/tmp/slow.mp3"},
                                "ok",
                            ]
                            self.wfile.write(f"event: complete\ndata: {json.dumps(payload)}\n\n".encode())
                            self.wfile.flush()
                    elif self.path.startswith("/gradio_api/file="):
                        self.send_response(200)
                        self.send_header("Content-Type", "audio/mpeg")
                        self.send_header("Content-Length", str(len(mp3)))
                        self.end_headers()
                        for i in range(0, len(mp3), 32):
                            self.wfile.write(mp3[i : i + 32])
                            self.wfile.flush()
                            time.sleep(0.05)
                except OSError:
                    pass
                finally:
                    SlowHandler.active_handlers -= 1

        server, base = _start_server(SlowHandler)
        try:
            for mode, err_cls in (
                ("headers", KokoroQueueError),
                ("sse_drip", KokoroQueueError),
                ("heartbeat_drip", KokoroQueueError),
                ("mp3_drip", KokoroDownloadError),
            ):
                SlowHandler.mode = mode
                t0 = time.monotonic()
                with self.assertRaises(err_cls):
                    BreezeGradioProvider().generate(
                        "Hello",
                        {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0},
                        timeout=0.25,
                    )
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 1.0, f"mode={mode} took {elapsed:.3f}s")
            # Give server threads a moment to observe closed socket.
            time.sleep(0.1)
        finally:
            server.shutdown()
            server.server_close()

    def test_t02b_probe_and_kokoro_download_share_single_deadline_and_cleanup(self):
        mp3 = _valid_mp3()

        class SlowSharedHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/gradio_api/info":
                    info = {
                        "named_endpoints": {
                            "/synthesize": {
                                "parameters": [
                                    {"parameter_name": n}
                                    for n in ("text", "voice", "speed", "instruction", "seed", "cfg_scale")
                                ],
                                "returns": [{}, {}, {}],
                            },
                            "/list_voices": {"parameters": [], "returns": [{"component": "Json"}]},
                        }
                    }
                    body = json.dumps(info).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/gradio_api/call/list_voices/lv_slow"):
                    time.sleep(0.35)
                elif self.path.startswith("/gradio_api/call/synthesize/k_slow"):
                    payload = [
                        {"url": "/gradio_api/file=/tmp/first.mp3"},
                        None,
                        "ok",
                    ]
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(f"event: complete\ndata: {json.dumps(payload)}\n\n".encode())
                elif self.path.endswith("first.mp3"):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(mp3)))
                    self.end_headers()
                    try:
                        for i in range(0, len(mp3), 32):
                            self.wfile.write(mp3[i : i + 32])
                            self.wfile.flush()
                            time.sleep(0.05)
                    except OSError:
                        pass

            def do_POST(self):
                eid = "lv_slow" if "list_voices" in self.path else "k_slow"
                time.sleep(0.12)
                body = json.dumps({"event_id": eid}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server, base = _start_server(SlowSharedHandler)
        try:
            t0 = time.monotonic()
            with self.assertRaises(BreezeProbeError):
                BreezeGradioProvider().probe({"base_url": base}, timeout=0.25)
            self.assertLess(time.monotonic() - t0, 1.0)

            t1 = time.monotonic()
            with self.assertRaises(KokoroDownloadError):
                KokoroGradioProvider().generate("hi", {"base_url": base, "voice": "af_heart", "speed": 1.0}, timeout=0.3)
            self.assertLess(time.monotonic() - t1, 1.0)
            # No leaked Timer threads from _DeadlineWatchdog.
            time.sleep(0.05)
            timer_threads = [t for t in threading.enumerate() if isinstance(t, threading.Timer) and t.is_alive()]
            self.assertEqual(timer_threads, [])
        finally:
            server.shutdown()
            server.server_close()

    def test_t02c_incremental_memory_bounds_json_sse_and_mp3(self):
        post_count = 0

        class OversizeHandler(http.server.BaseHTTPRequestHandler):
            mode = "json"

            def log_message(self, *_):
                pass

            def do_POST(self):
                nonlocal post_count
                post_count += 1
                body = json.dumps({"event_id": "ov1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/gradio_api/info":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{" + b" " * 1024)
                    # Exceed MAX_JSON without terminating.
                    for _ in range(60):
                        try:
                            self.wfile.write(b" " * (64 * 1024))
                            self.wfile.flush()
                        except OSError:
                            break
                elif self.path.startswith("/gradio_api/call/synthesize/ov1"):
                    self.send_response(200)
                    self.end_headers()
                    try:
                        if self.mode == "sse_line":
                            self.wfile.write(b"data: " + b"a" * (gt.MAX_SSE_LINE + 100) + b"\n\n")
                        elif self.mode == "sse_event":
                            chunk = b"data: " + b"a" * (256 * 1024) + b"\n"
                            for _ in range(10):
                                self.wfile.write(chunk)
                        elif self.mode == "sse_stream":
                            hb = b"event: heartbeat\ndata: " + b"x" * (256 * 1024) + b"\n\n"
                            for _ in range(40):
                                self.wfile.write(hb)
                        elif self.mode == "mp3_size":
                            payload = [{"url": "/gradio_api/file=/tmp/big.mp3"}, {"url": "/gradio_api/file=/tmp/big.mp3"}, "ok"]
                            self.wfile.write(f"event: complete\ndata: {json.dumps(payload)}\n\n".encode())
                    except OSError:
                        pass
                elif self.path.startswith("/gradio_api/file="):
                    self.send_response(200)
                    # Lie about Content-Length (omit or underreport) to verify incremental byte counter!
                    self.end_headers()
                    block = b"\xff\xfb\x90\x04" + b"\x00" * (64 * 1024 - 4)
                    for _ in range(400):
                        try:
                            self.wfile.write(block)
                            self.wfile.flush()
                        except OSError:
                            break

        server, base = _start_server(OversizeHandler)
        try:
            with self.assertRaises(BreezeProbeError):
                BreezeGradioProvider().probe({"base_url": base}, timeout=3.0)
            for mode in ("sse_line", "sse_event", "sse_stream", "mp3_size"):
                post_count = 0
                OversizeHandler.mode = mode
                with self.assertRaises(BreezeValidationError):
                    BreezeGradioProvider().generate(
                        "Hello",
                        {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0},
                        timeout=5.0,
                    )
                # Never retry POST after failure.
                self.assertEqual(post_count, 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_t02d_proxy_isolation_redirect_rejection_and_localhost_pinning(self):
        proxy_hits = []
        mp3 = _valid_mp3()

        class ProxyHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                proxy_hits.append(("GET", self.path))
                self.send_response(500)
                self.end_headers()

            def do_POST(self):
                proxy_hits.append(("POST", self.path))
                self.send_response(500)
                self.end_headers()

        class TargetHandler(http.server.BaseHTTPRequestHandler):
            redirect = False

            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.redirect:
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:9999/other")
                    self.end_headers()
                    return
                if self.path == "/gradio_api/info":
                    info = {
                        "named_endpoints": {
                            "/synthesize": {
                                "parameters": [
                                    {"parameter_name": "text"},
                                    {"parameter_name": "voice", "type": {"enum": ["af_heart", "zf_xiaobei"]}},
                                    {"parameter_name": "speed"},
                                ],
                                "returns": [{}, {}, {}],
                            }
                        }
                    }
                    body = json.dumps(info).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/gradio_api/call/synthesize/p1"):
                    payload = [{"url": "/gradio_api/file=/tmp/ok.mp3"}, {"url": "/gradio_api/file=/tmp/ok.mp3"}, "ok"]
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(f"event: complete\ndata: {json.dumps(payload)}\n\n".encode())
                elif self.path.startswith("/gradio_api/file="):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(mp3)))
                    self.end_headers()
                    self.wfile.write(mp3)

            def do_POST(self):
                body = json.dumps({"event_id": "p1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        proxy_srv, proxy_url = _start_server(ProxyHandler)
        target_srv, target_url = _start_server(TargetHandler)
        port = target_srv.server_address[1]
        localhost_url = f"http://localhost:{port}"
        try:
            env = {
                "HTTP_PROXY": proxy_url,
                "http_proxy": proxy_url,
                "ALL_PROXY": proxy_url,
                "all_proxy": proxy_url,
                "NO_PROXY": "",
                "no_proxy": "",
            }
            with patch.dict(os.environ, env), patch.object(urllib.request, "getproxies", return_value={"http": proxy_url}):
                voices = KokoroGradioProvider().probe({"base_url": localhost_url})
                self.assertEqual(voices, ["af_heart", "zf_xiaobei"])
                out = KokoroGradioProvider().generate("你好", {"base_url": localhost_url, "voice": "zf_xiaobei", "speed": 1.0})
                self.assertEqual(out, mp3)
                self.assertEqual(proxy_hits, [])

                TargetHandler.redirect = True
                with self.assertRaises(KokoroProbeError):
                    KokoroGradioProvider().probe({"base_url": target_url})
                TargetHandler.redirect = False

            # Non-loopback hostnames/IPs rejected; localhost never invokes blocking OS getaddrinfo.
            with patch.object(gt.socket, "getaddrinfo", side_effect=AssertionError("must not call getaddrinfo")):
                self.assertEqual(KokoroGradioProvider().probe({"base_url": localhost_url}), ["af_heart", "zf_xiaobei"])
            for bad_url in (
                "http://192.168.1.5:7860",
                "https://127.0.0.1:7860",
                "http://user@127.0.0.1:7860",
                "http://127.0.0.1:7860/sub",
                "http://[::2]:7860",
            ):
                with self.assertRaises(KokoroValidationError):
                    KokoroGradioProvider().generate("hi", {"base_url": bad_url, "voice": "af_heart", "speed": 1.0})
        finally:
            proxy_srv.shutdown()
            proxy_srv.server_close()
            target_srv.shutdown()
            target_srv.server_close()

    def test_t06a_t06b_kokoro_multilingual_prefixes_and_endpoint_bound_fallback(self):
        all_prefixes = [
            f"{p}_sample" for p in gt.KOKORO_PREFIX_MAP
        ]

        class Handler(http.server.BaseHTTPRequestHandler):
            info_payload = {}
            config_payload = {}

            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/gradio_api/info":
                    body = json.dumps(self.info_payload).encode()
                elif self.path == "/config":
                    body = json.dumps(self.config_payload).encode()
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server, base = _start_server(Handler)
        try:
            # 1. Authoritative enum covering all 18 prefixes + rejecting unsupported prefix & ignoring extra dropdowns.
            Handler.info_payload = {
                "named_endpoints": {
                    "/synthesize": {
                        "parameters": [
                            {"parameter_name": "text"},
                            {"parameter_name": "voice", "type": {"enum": all_prefixes + ["xx_unknown"]}},
                            {"parameter_name": "speed"},
                        ],
                        "returns": [{}, {}, {}],
                    }
                }
            }
            Handler.config_payload = {
                "dependencies": [],
                "components": [{"id": 99, "type": "dropdown", "props": {"choices": ["af_extra_not_in_enum"]}}],
            }
            voices = KokoroGradioProvider().probe({"base_url": base})
            self.assertEqual(voices, sorted(all_prefixes))
            self.assertNotIn("xx_unknown", voices)
            self.assertNotIn("af_extra_not_in_enum", voices)

            # 2. Empty/invalid authoritative enum fails WITHOUT falling back to /config.
            Handler.info_payload["named_endpoints"]["/synthesize"]["parameters"][1]["type"]["enum"] = ["xx_only"]
            with self.assertRaises(KokoroProbeError):
                KokoroGradioProvider().probe({"base_url": base})

            # 3. No enum -> /config fallback binds strictly to unique public synthesize dependency's second input (including hidden dropdown).
            Handler.info_payload["named_endpoints"]["/synthesize"]["parameters"][1] = {"parameter_name": "voice"}
            Handler.config_payload = {
                "dependencies": [
                    {"api_name": False, "inputs": [1, 10, 3]},
                    {"api_name": "synthesize", "api_visibility": "private", "inputs": [1, 10, 3]},
                    {"api_name": "/synthesize", "show_api": True, "inputs": [1, 20, 3]},
                ],
                "components": [
                    {"id": 10, "type": "dropdown", "props": {"choices": ["bf_wrong_ui_only"]}},
                    {"id": 20, "type": "dropdown", "props": {"visible": False, "choices": [["Heart", "af_heart"], "jf_alpha"]}},
                ],
            }
            voices2 = KokoroGradioProvider().probe({"base_url": base})
            self.assertEqual(voices2, ["af_heart", "jf_alpha"])

            # 4. Ambiguous/invalid /config cases fail closed (T06b).
            bad_configs = [
                # No public synthesize dependency
                {"dependencies": [{"api_name": "synthesize", "show_api": False, "inputs": [1, 20, 3]}],
                 "components": [{"id": 20, "type": "dropdown", "props": {"choices": ["af_heart"]}}]},
                # Duplicate public synthesize dependencies
                {"dependencies": [{"api_name": "synthesize", "inputs": [1, 20, 3]},
                                  {"api_name": "/synthesize", "inputs": [1, 20, 3]}],
                 "components": [{"id": 20, "type": "dropdown", "props": {"choices": ["af_heart"]}}]},
                # Wrong input count
                {"dependencies": [{"api_name": "synthesize", "inputs": [1, 20]}],
                 "components": [{"id": 20, "type": "dropdown", "props": {"choices": ["af_heart"]}}]},
                # Duplicate component ID
                {"dependencies": [{"api_name": "synthesize", "inputs": [1, 20, 3]}],
                 "components": [{"id": 20, "type": "dropdown", "props": {"choices": ["af_heart"]}},
                                {"id": 20, "type": "dropdown", "props": {"choices": ["af_bella"]}}]},
                # Wrong component type
                {"dependencies": [{"api_name": "synthesize", "inputs": [1, 20, 3]}],
                 "components": [{"id": 20, "type": "textbox", "props": {"choices": ["af_heart"]}}]},
            ]
            for bad_cfg in bad_configs:
                Handler.config_payload = bad_cfg
                with self.assertRaises(KokoroProbeError):
                    KokoroGradioProvider().probe({"base_url": base})
        finally:
            server.shutdown()
            server.server_close()

    def test_breeze_probe_validates_schema_limits_and_metadata(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            payload = {"schema_version": 1, "voices": []}

            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/gradio_api/info":
                    info = {
                        "named_endpoints": {
                            "/synthesize": {
                                "parameters": [
                                    {"parameter_name": n}
                                    for n in ("text", "voice", "speed", "instruction", "seed", "cfg_scale")
                                ],
                                "returns": [{}, {}, {}],
                            },
                            "/list_voices": {
                                "parameters": [],
                                "returns": [{"component": "Json"}],
                            },
                        }
                    }
                    body = json.dumps(info).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/gradio_api/call/list_voices/lv1"):
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(f"event: complete\ndata: {json.dumps([self.payload])}\n\n".encode())

            def do_POST(self):
                body = json.dumps({"event_id": "lv1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server, base = _start_server(Handler)
        try:
            # Empty saved voice list is valid!
            self.assertEqual(BreezeGradioProvider().probe({"base_url": base}), [])

            Handler.payload = {
                "schema_version": 1,
                "voices": [
                    {
                        "id": "registered:us_female__Emma",
                        "name": "Warm — Emma",
                        "language": "en",
                        "category": "us_female",
                        "accent": "American",
                        "gender": "Female",
                    },
                    {
                        "id": "registered:legacy_id",
                        "name": "legacy_id",
                        "language": None,
                        "category": "registered",
                        "accent": None,
                        "gender": None,
                    },
                ],
            }
            voices = BreezeGradioProvider().probe({"base_url": base})
            self.assertEqual(len(voices), 2)

            # Reject bad schema_version, duplicate ID, category mismatch, multiline name, over 1000 voices.
            bad_payloads = [
                {"schema_version": 2, "voices": []},
                {"schema_version": 1, "voices": [
                    {"id": "registered:us_female__A", "name": "A", "language": "en", "category": "us_female", "accent": "American", "gender": "Female"},
                    {"id": "registered:us_female__A", "name": "B", "language": "en", "category": "us_female", "accent": "American", "gender": "Female"},
                ]},
                {"schema_version": 1, "voices": [
                    {"id": "registered:uk_male__A", "name": "A", "language": "en", "category": "us_female", "accent": "American", "gender": "Female"},
                ]},
                {"schema_version": 1, "voices": [
                    {"id": "registered:us_female__A", "name": "Line1\nLine2", "language": "en", "category": "us_female", "accent": "American", "gender": "Female"},
                ]},
                {"schema_version": 1, "voices": [
                    {"id": f"registered:us_female__v{i}", "name": f"V{i}", "language": "en", "category": "us_female", "accent": "American", "gender": "Female"}
                    for i in range(1001)
                ]},
            ]
            for bad in bad_payloads:
                Handler.payload = bad
                with self.assertRaises(BreezeProbeError):
                    BreezeGradioProvider().probe({"base_url": base})
        finally:
            server.shutdown()
            server.server_close()

    def test_f13_ipv6_loopback_and_slow_connect_bounded_by_deadline(self):
        # 1. Slow socket.connect() is interrupted by the wall-clock deadline with zero leaked threads.
        aborted = threading.Event()
        orig_close = gt.socket.socket.close

        def slow_connect(self_sock, _addr):
            if not aborted.wait(timeout=2.0):
                raise TimeoutError("real connect waited 2s")
            raise OSError("socket aborted")

        def tracked_close(self_sock):
            aborted.set()
            return orig_close(self_sock)

        with patch.object(gt.socket, "getaddrinfo", side_effect=AssertionError("must not call getaddrinfo")), \
             patch.object(gt.socket.socket, "connect", slow_connect), \
             patch.object(gt.socket.socket, "close", tracked_close):
            t0 = time.monotonic()
            with self.assertRaises(BreezeProbeError):
                BreezeGradioProvider().probe({"base_url": "http://localhost:7861"}, timeout=0.2)
            self.assertLess(time.monotonic() - t0, 1.0)
        self.assertTrue(aborted.is_set())
        time.sleep(0.05)
        self.assertEqual([t for t in threading.enumerate() if isinstance(t, threading.Timer) and t.is_alive()], [])

        # 2. IPv6 [::1] loopback works if supported by host stack.
        try:
            srv6 = socketserver.TCPServer(("::1", 0), type(
                "V6Handler", (http.server.BaseHTTPRequestHandler,), {
                    "log_message": lambda *_: None,
                    "do_GET": lambda h: (
                        h.send_response(200),
                        h.send_header("Content-Length", str(len(b'{"named_endpoints":{"/synthesize":{"parameters":[{"parameter_name":"text"},{"parameter_name":"voice","type":{"enum":["af_heart"]}},{"parameter_name":"speed"}],"returns":[{},{},{}]}}}') )),
                        h.end_headers(),
                        h.wfile.write(b'{"named_endpoints":{"/synthesize":{"parameters":[{"parameter_name":"text"},{"parameter_name":"voice","type":{"enum":["af_heart"]}},{"parameter_name":"speed"}],"returns":[{},{},{}]}}}')
                    ),
                }
            ))
        except OSError:
            return
        srv6.address_family = socket.AF_INET6
        t = threading.Thread(target=srv6.serve_forever, daemon=True)
        t.start()
        try:
            port6 = srv6.server_address[1]
            self.assertEqual(KokoroGradioProvider().probe({"base_url": f"http://[::1]:{port6}"}), ["af_heart"])
        finally:
            srv6.shutdown()
            srv6.server_close()

    def test_f14_truncated_content_length_chunked_eof_and_invalid_utf8_sse_rejected(self):
        mp3 = _valid_mp3()
        valid_json = json.dumps({"event_id": "e1"}).encode("utf-8")

        class RawTruncHandler(socketserver.BaseRequestHandler):
            mode = "trunc_mp3"

            def handle(self):
                req = self.request.recv(4096)
                first_line = req.split(b"\r\n", 1)[0].decode("ascii", "replace")
                if self.mode == "trunc_json" and "/gradio_api/info" in first_line:
                    # Declares 100 bytes, sends valid-looking 2-byte JSON "{}" then closes!
                    self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{}")
                    return
                if self.mode == "chunked_eof" and "/gradio_api/info" in first_line:
                    self.request.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n")
                    return
                if "POST /gradio_api/call/synthesize" in first_line:
                    self.request.sendall(
                        f"HTTP/1.1 200 OK\r\nContent-Length: {len(valid_json)}\r\n\r\n".encode() + valid_json
                    )
                    return
                if "GET /gradio_api/call/synthesize/e1" in first_line:
                    if self.mode == "sse_bad_utf8":
                        self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\nevent: complete\ndata: \xff\xfe\n\n")
                        return
                    if self.mode == "sse_unterminated":
                        payload = json.dumps([{"url": "/gradio_api/file=/a.mp3"}, {"url": "/gradio_api/file=/a.mp3"}, "ok"]).encode()
                        # Complete JSON data line WITHOUT terminating blank line before EOF!
                        self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\nevent: complete\ndata: " + payload + b"\n")
                        return
                    payload = json.dumps([{"url": "/gradio_api/file=/a.mp3"}, {"url": "/gradio_api/file=/a.mp3"}, "ok"]).encode()
                    body = b"event: complete\ndata: " + payload + b"\n\n"
                    self.request.sendall(
                        f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body
                    )
                    return
                if "/gradio_api/file=" in first_line:
                    # Send complete, valid MP3 frames whose byte length is shorter than declared Content-Length!
                    declared = len(mp3) + 500
                    self.request.sendall(
                        f"HTTP/1.1 200 OK\r\nContent-Length: {declared}\r\n\r\n".encode() + mp3
                    )

        class ReuseTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
            allow_reuse_address = True
            daemon_threads = True

        srv = ReuseTCPServer(("127.0.0.1", 0), RawTruncHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            RawTruncHandler.mode = "trunc_json"
            with self.assertRaises(BreezeProbeError):
                BreezeGradioProvider().probe({"base_url": base})

            RawTruncHandler.mode = "chunked_eof"
            with self.assertRaises(BreezeProbeError):
                BreezeGradioProvider().probe({"base_url": base})

            RawTruncHandler.mode = "sse_bad_utf8"
            with self.assertRaisesRegex(BreezeValidationError, "UTF-8"):
                BreezeGradioProvider().generate("hi", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0})

            RawTruncHandler.mode = "sse_unterminated"
            with self.assertRaises(KokoroQueueError):
                KokoroGradioProvider().generate("hi", {"base_url": base, "voice": "af_heart", "speed": 1.0})

            RawTruncHandler.mode = "trunc_mp3"
            with self.assertRaisesRegex(KokoroDownloadError, "Incomplete"):
                BreezeGradioProvider().generate("hi", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0})
        finally:
            srv.shutdown()
            srv.server_close()

    def test_f15_upstream_sensitive_error_payload_never_leaks(self):
        secret_marker = "SENSITIVE-NOTE-FRAGMENT-XYZ-99123"

        class LeakyHandler(http.server.BaseHTTPRequestHandler):
            mode = "sse_error"

            def log_message(self, *_):
                pass

            def do_POST(self):
                if self.mode == "http_500":
                    body = json.dumps({"detail": secret_marker}).encode()
                    self.send_response(500, message=f"Internal {secret_marker}")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = json.dumps({"event_id": "leak1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/gradio_api/info":
                    self.send_response(500, message=secret_marker)
                    self.end_headers()
                    self.wfile.write(secret_marker.encode())
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                ev = "error" if self.mode == "sse_error" else "failed"
                self.wfile.write(f"event: {ev}\ndata: {json.dumps({'error': secret_marker})}\n\n".encode())

        server, base = _start_server(LeakyHandler)
        try:
            for mode in ("sse_error", "sse_failed", "http_500"):
                LeakyHandler.mode = mode
                with self.assertRaises(KokoroError) as ctx:
                    BreezeGradioProvider().generate("hi", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0})
                self.assertNotIn(secret_marker, str(ctx.exception))
            with self.assertRaises(BreezeProbeError) as pctx:
                BreezeGradioProvider().probe({"base_url": base})
            self.assertNotIn(secret_marker, str(pctx.exception))
        finally:
            server.shutdown()
            server.server_close()

    def test_f14_fixed_length_sse_truncation_and_streaming_completion(self):
        mp3 = _valid_mp3()
        keep_open = threading.Event()
        complete_line = f"event: complete\ndata: {json.dumps(['/gradio_api/file=ok.mp3', '/gradio_api/file=ok.mp3', 'ok'])}\n\n".encode()

        class SseLengthHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            mode = "trunc_fixed"

            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.dumps({"event_id": "sse1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/gradio_api/file="):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(mp3)))
                    self.end_headers()
                    self.wfile.write(mp3)
                    return
                if self.mode == "trunc_fixed":
                    # Valid complete event, declared Content-Length misses 100 trailing bytes at EOF.
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(complete_line) + 100))
                    self.end_headers()
                    self.wfile.write(complete_line)
                    self.wfile.flush()
                    self.close_connection = True
                    return
                if self.mode == "exact_fixed":
                    body = complete_line + b": padding\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(complete_line)
                    self.wfile.flush()
                    time.sleep(0.02)
                    self.wfile.write(b": padding\n")
                    self.wfile.flush()
                    return
                if self.mode == "oversize_cl":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(gt.MAX_SSE_STREAM + 1))
                    self.end_headers()
                    self.close_connection = True
                    return
                # Streaming chunked Gradio SSE returns immediately on complete without waiting for EOF.
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(f"{len(complete_line):x}\r\n".encode() + complete_line + b"\r\n")
                self.wfile.flush()
                keep_open.wait(timeout=3.0)
                self.wfile.write(b"0\r\n\r\n")

        server, base = _start_server(SseLengthHandler)
        try:
            SseLengthHandler.mode = "trunc_fixed"
            with self.assertRaisesRegex(KokoroQueueError, "Incomplete"):
                BreezeGradioProvider().generate("hi", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0})

            SseLengthHandler.mode = "oversize_cl"
            with self.assertRaisesRegex(BreezeValidationError, "size limit"):
                BreezeGradioProvider().generate("hi", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0})

            SseLengthHandler.mode = "exact_fixed"
            self.assertEqual(
                BreezeGradioProvider().generate("hi", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0}),
                mp3,
            )

            SseLengthHandler.mode = "chunked_stream"
            t0 = time.monotonic()
            out = BreezeGradioProvider().generate(
                "hi", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0}, timeout=2.0
            )
            self.assertEqual(out, mp3)
            self.assertLess(time.monotonic() - t0, 1.0)
        finally:
            keep_open.set()
            server.shutdown()
            server.server_close()

    def test_f15_malformed_url_and_base_url_never_leak_sensitive_markers(self):
        base_secret = "SECRET-BASE-TOKEN-9911"
        dl_secret = "SECRET-DOWNLOAD-TOKEN-8822"
        with self.assertRaises(BreezeProbeError) as pctx:
            BreezeGradioProvider().probe({"base_url": f"http://[{base_secret}/"})
        self.assertNotIn(base_secret, str(pctx.exception))

        with self.assertRaises(KokoroValidationError) as gctx:
            KokoroGradioProvider().generate("hi", {"base_url": f"http://127.0.0.1:badport/{base_secret}", "voice": "af_heart", "speed": 1.0})
        self.assertNotIn(base_secret, str(gctx.exception))

        class BadDownloadHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.dumps({"event_id": "dl1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                malicious = f"http://[{dl_secret}/gradio_api/file=evil.mp3"
                ev = f"event: complete\ndata: {json.dumps([{'url': malicious}, {'url': malicious}, 'ok'])}\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(ev)

        server, base = _start_server(BadDownloadHandler)
        try:
            with self.assertRaises(BreezeValidationError) as dctx:
                BreezeGradioProvider().generate("hi", {"base_url": base, "voice": "registered:us_female__Emma", "speed": 1.0})
            self.assertNotIn(dl_secret, str(dctx.exception))
        finally:
            server.shutdown()
            server.server_close()

    def test_f20_strict_provider_schema_and_voice_bounds(self):
        too_many_voices = [f"af_v{i}" for i in range(gt.MAX_VOICES + 1)]

        class SchemaHandler(http.server.BaseHTTPRequestHandler):
            info_payload = {}
            lv_payload = []
            cfg_payload = {}

            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.dumps({"event_id": "s1"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/gradio_api/info":
                    body = json.dumps(self.info_payload).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/config":
                    body = json.dumps(self.cfg_payload).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    body = f"event: complete\ndata: {json.dumps([self.lv_payload])}\n\n".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(body)

        server, base = _start_server(SchemaHandler)
        valid_breeze_synth = {
            "parameters": [{"parameter_name": n} for n in ("text", "voice", "speed", "instruction", "seed", "cfg_scale")],
            "returns": [{}, {}, {}],
        }
        try:
            # 1. Extra non-dict item in /synthesize parameters must fail both providers.
            SchemaHandler.info_payload = {
                "named_endpoints": {
                    "/synthesize": {
                        "parameters": ["junk", *valid_breeze_synth["parameters"]],
                        "returns": [{}, {}, {}],
                    },
                    "/list_voices": {"parameters": [], "returns": [{"component": "Json"}]},
                }
            }
            with self.assertRaises(BreezeProbeError):
                BreezeGradioProvider().probe({"base_url": base})

            SchemaHandler.info_payload = {
                "named_endpoints": {
                    "/synthesize": {
                        "parameters": [{"parameter_name": "text"}, None, {"parameter_name": "voice"}, {"parameter_name": "speed"}],
                        "returns": [{}, {}, {}],
                    }
                }
            }
            with self.assertRaises(KokoroProbeError):
                KokoroGradioProvider().probe({"base_url": base})

            # 2. Studio /list_voices return schema must unambiguously identify Json and tolerate malformed types cleanly.
            for bad_ret in ({}, {"component": "Textbox"}, {"component": "Json", "python_type": ["not-dict"]}, {"type": "not-dict"}):
                SchemaHandler.info_payload = {
                    "named_endpoints": {
                        "/synthesize": valid_breeze_synth,
                        "/list_voices": {"parameters": [], "returns": [bad_ret]},
                    }
                }
                with self.assertRaises(BreezeProbeError):
                    BreezeGradioProvider().probe({"base_url": base})

            # 3. Unhashable category type in Studio /list_voices payload must raise BreezeProbeError, not TypeError.
            SchemaHandler.info_payload = {
                "named_endpoints": {
                    "/synthesize": valid_breeze_synth,
                    "/list_voices": {"parameters": [], "returns": [{"component": "Json"}]},
                }
            }
            for bad_cat in ([], {"category": "us_female"}, 123):
                SchemaHandler.lv_payload = {
                    "schema_version": 1,
                    "voices": [{
                        "id": "registered:us_female__Emma",
                        "name": "Emma",
                        "language": "en",
                        "category": bad_cat,
                        "accent": "American",
                        "gender": "Female",
                    }],
                }
                with self.assertRaises(BreezeProbeError):
                    BreezeGradioProvider().probe({"base_url": base})

            # 4. Kokoro MAX_VOICES enforced on enum, component props, and /config fallback.
            SchemaHandler.info_payload = {
                "named_endpoints": {
                    "/synthesize": {
                        "parameters": [
                            {"parameter_name": "text"},
                            {"parameter_name": "voice", "type": {"enum": too_many_voices}},
                            {"parameter_name": "speed"},
                        ],
                        "returns": [{}, {}, {}],
                    }
                }
            }
            with self.assertRaisesRegex(KokoroProbeError, str(gt.MAX_VOICES)):
                KokoroGradioProvider().probe({"base_url": base})

            SchemaHandler.info_payload = {
                "named_endpoints": {
                    "/synthesize": {
                        "parameters": [
                            {"parameter_name": "text"},
                            {"parameter_name": "voice", "component": {"props": {"choices": too_many_voices}}},
                            {"parameter_name": "speed"},
                        ],
                        "returns": [{}, {}, {}],
                    }
                }
            }
            with self.assertRaisesRegex(KokoroProbeError, str(gt.MAX_VOICES)):
                KokoroGradioProvider().probe({"base_url": base})

            SchemaHandler.info_payload = {
                "named_endpoints": {
                    "/synthesize": {
                        "parameters": [
                            {"parameter_name": "text"},
                            {"parameter_name": "voice"},
                            {"parameter_name": "speed"},
                        ],
                        "returns": [{}, {}, {}],
                    }
                }
            }
            SchemaHandler.cfg_payload = {
                "dependencies": [{"api_name": "synthesize", "inputs": [1, 2, 3]}],
                "components": [{"id": 2, "type": "dropdown", "props": {"choices": too_many_voices}}],
            }
            with self.assertRaisesRegex(KokoroProbeError, str(gt.MAX_VOICES)):
                KokoroGradioProvider().probe({"base_url": base})
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
