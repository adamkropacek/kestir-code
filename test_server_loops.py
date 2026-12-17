"""Read-only server loops. Every answer is synthetic, nothing leaves loopback."""

import http.client
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from playwright.sync_api import expect

import core
import extensions
import loops
import mobile
import test_browser

NOW = 1_700_000_000_000
CANARY = "synthetic-private-reason"


def row(name, /, **fields):
    return {"id": name, "name": name, "description": "About " + name, "host": "sample-host", "enabled": True,
            "schedule": "Every 2 min", "state": "succeeded", "lastRunAt": NOW, "nextRunAt": NOW + 120_000} | fields


def answer(*rows, **fields):
    return json.dumps({"generatedAt": NOW, "loops": list(rows)} | fields).encode()


SAMPLE = (row("later", nextRunAt=NOW + 900_000, state="failed", schedule="Daily 08:15"),
          row("paused", enabled=False, nextRunAt=NOW + 5, state=None, lastRunAt=None),
          row("sooner", state="running"))


def settle(source, since=None):
    """Ask once more and wait for the background read."""
    source.tried = since
    source.status()
    until = time.monotonic() + 3
    while time.monotonic() < until:
        with source.lock:
            if not source.pending:
                break
        time.sleep(.005)
    return source.status()


class Cache(unittest.TestCase):
    def test_answers_at_once_with_one_read_in_flight(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        fetch = Mock(side_effect=lambda: gate.wait(5) and answer(*SAMPLE))
        source = loops.ServerLoops(fetch)
        time.sleep(.05)
        fetch.assert_not_called()  # Opting in alone reads nothing.
        started = time.monotonic()
        for _ in range(5):
            self.assertEqual(source.status(), {"loops": [], "updated_at": None, "failed": False,
                                               "stale": False, "pending": True})
        self.assertLess(time.monotonic() - started, .5)
        gate.set()
        until = time.monotonic() + 3
        while source.status()["pending"] and time.monotonic() < until:
            time.sleep(.005)
        result = source.status()
        self.assertEqual([loop["id"] for loop in result["loops"]], ["later", "paused", "sooner"])
        self.assertEqual((result["updated_at"], result["stale"], result["pending"]), (NOW, False, False))
        fetch.assert_called_once_with()

    def test_failure_keeps_rows_and_hides_the_reason(self):
        fetch = Mock(side_effect=[answer(row("one")), OSError(CANARY), b"<html>" + CANARY.encode(), answer(row("two"))])
        source = loops.ServerLoops(fetch)
        self.assertFalse(settle(source)["stale"])
        for _ in range(2):
            result = settle(source)
            self.assertTrue(result["failed"] and result["stale"])
            self.assertEqual((result["loops"][0]["id"], result["updated_at"]), ("one", NOW))
            self.assertNotIn(CANARY, json.dumps(result))
        result = settle(source)
        self.assertEqual((result["loops"][0]["id"], result["stale"], result["failed"]), ("two", False, False))

    def test_age_includes_sleep_and_clock_changes(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        fetch = Mock(side_effect=[answer(row("one"))])
        source = loops.ServerLoops(fetch)
        settle(source)
        read = source.read
        with patch.object(loops.time, "time", return_value=read + loops.REUSE - 1):
            self.assertFalse(source.status()["stale"])
        fetch.assert_called_once_with()
        source.fetch = lambda: gate.wait(5) and b""
        with patch.object(loops.time, "time", return_value=read + 8 * 3600):
            result = source.status()
            self.assertEqual((result["stale"], result["failed"], result["pending"]), (True, False, True))
        with patch.object(loops.time, "time", return_value=read - 3600):
            self.assertTrue(source.status()["stale"])

    def test_only_documented_fields_pass(self):
        rows, updated = loops.parse_server_loops(answer(row("one", token=CANARY), owner=CANARY))
        self.assertEqual((rows, updated), ([row("one")], NOW))
        bad = [b"", b"[]", b"null", answer(generatedAt=None), answer(generatedAt=True), answer(loops={}),
               b'{"generatedAt":NaN,"loops":[]}', answer("text"), answer({"id": "one"}), answer(*[row("one")] * 201)]
        bad += [answer(row("one", **change)) for change in (
            {"id": ""}, {"name": 3}, {"enabled": 1}, {"state": "unknown"}, {"state": []}, {"lastRunAt": True},
            {"nextRunAt": -1}, {"nextRunAt": 1.5}, {"lastRunAt": 10 ** 17}, {"schedule": None}, {"description": "x" * 501})]
        for body in bad:
            with self.subTest(body=body[:90]), self.assertRaises((ValueError, KeyError, TypeError)):
                loops.parse_server_loops(body)


class Transport(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(loops, "SERVER_HOST", "timers.example.invalid"))

    def test_unconfigured_never_resolves_or_connects(self):
        connect = Mock()
        with patch.object(loops, "SERVER_HOST", None), self.assertRaisesRegex(OSError, "not configured"):
            loops.fetch_server_loops(connect)
        connect.assert_not_called()

    def serve(self, status=200, body=b"{}", headers=()):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.command, self.path, {key.lower() for key in self.headers}))
                self.send_response(status)
                for key, value in headers:
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            do_POST = do_GET

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, args=(.02,))
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)

        def connect(host, timeout):
            self.assertEqual((host, timeout), ("timers.example.invalid", 10))
            return http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        return connect, seen

    def test_single_get_without_credentials(self):
        connect, seen = self.serve(body=answer(row("one")))
        self.assertEqual(loops.parse_server_loops(loops.fetch_server_loops(connect))[1], NOW)
        self.assertEqual(seen, [("GET", "/server-loops/status", {"host", "accept", "accept-encoding"})])

    def test_redirects_errors_and_large_answers_fail(self):
        for status, body, headers in ((302, b"", [("Location", "/elsewhere")]), (403, b"{}", ()), (503, b"", ()),
                                      (200, b" " * (loops.SERVER_LIMIT + 1), ())):
            with self.subTest(status=status):
                connect, seen = self.serve(status, body, headers)
                with self.assertRaises(ValueError):
                    loops.fetch_server_loops(connect)
                self.assertEqual(len(seen), 1)

    def test_connects_only_inside_tailscale(self):
        def found(*addresses):
            return [(0, 0, 0, "", (address, 443)) for address in addresses]
        with (patch.dict("os.environ", {"HTTPS_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9"}),
              patch.object(loops.socket, "getaddrinfo") as lookup,
              patch.object(loops.socket, "create_connection") as dial,
              patch.object(loops.ssl, "create_default_context") as tls):
            for addresses in ((), ("203.0.113.5",), ("127.0.0.1", "::1"), ("100.128.0.1", "2001:db8::1")):
                lookup.return_value = found(*addresses)
                with self.assertRaises(OSError):
                    loops.fetch_server_loops()
            dial.assert_not_called()
            lookup.return_value = found("203.0.113.5", "100.64.0.7")
            connection = loops.TailnetConnection(loops.SERVER_HOST, timeout=3)
            connection.connect()
            dial.assert_called_once_with(("100.64.0.7", 443), 3)
            tls.return_value.wrap_socket.assert_called_once_with(dial.return_value, server_hostname=loops.SERVER_HOST)


class Endpoint(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve()
        self.server = self.make("state", "c" * 64)

    def make(self, name, capability):
        server = self.enterContext(core.make_server(state_dir=self.path / name, provider=lambda *a: "ok",
                                                    port=0, capability=capability))
        extensions.start(server)
        self.addCleanup(extensions.stop, server)
        return server

    def call(self, body=None):
        return extensions.route(self.server, "GET" if body is None else "POST", "/api/loops", body or {})

    def test_off_by_default(self):
        with patch.object(loops, "fetch_server_loops") as fetch, patch.object(loops, "ServerLoops") as source:
            self.assertEqual(set(self.call()), {"loops"})
            self.assertEqual(set(self.call({"id": "turns", "run": True})), {"loops"})
            fetch.assert_not_called()
            source.assert_not_called()

    def test_needs_the_private_capability(self):
        with self.assertRaises(ValueError):
            extensions.enable_server_loops(self.make("open", None))

    def test_separate_and_read_only(self):
        fetch = Mock(return_value=answer(*SAMPLE))
        extensions.enable_server_loops(self.server, fetch=fetch)
        settle(self.server.server_loops)
        result = self.call()
        self.assertEqual([loop["id"] for loop in result["loops"]], list(loops.CHECKS))
        self.assertEqual(len(result["server"]["loops"]), 3)
        for change in ({"enabled": False}, {"run": True}):
            with self.assertRaises(core.Problem):
                self.call({"id": "later"} | change)
        result = self.call({"id": "drafts", "enabled": False})
        self.assertEqual(sum(loop["enabled"] for loop in result["loops"]), 3)
        self.assertEqual(sum(loop["enabled"] for loop in result["server"]["loops"]), 2)
        fetch.assert_called_once_with()
        extensions.stop(self.server)
        extensions.start(self.server)
        self.assertNotIn("server", self.call())

    def test_no_access_for_phone_or_other_processes(self):
        fetch = Mock(return_value=answer(*SAMPLE))
        extensions.enable_server_loops(self.server, fetch=fetch)
        for body in (None, {}):
            with self.assertRaises(core.Problem) as caught:
                mobile.chat_route(self.server.chat, "/api/loops", body)
            self.assertEqual(caught.exception.status, 404)
        worker = threading.Thread(target=self.server.serve_forever, args=(.02,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        self.addCleanup(connection.close)
        connection.request("GET", "/api/loops")
        self.assertEqual(connection.getresponse().status, 403)
        fetch.assert_not_called()


class Panel(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        isolated = patch.object(test_browser, "QA", self.root)
        isolated.start()
        self.addCleanup(isolated.stop)

    def configure(self, fetch):
        start = extensions.start

        def opted_in(server):
            start(server)
            extensions.enable_server_loops(server, fetch=fetch)
        change = patch.object(extensions, "start", opted_in)
        change.start()
        self.addCleanup(change.stop)

    # Shortens only the 30 second refresh and records every delay the page asks for.
    FAST = """() => {
      const real=window.setTimeout;
      window.delays=[];
      window.setTimeout=(run,ms,...rest)=>{delays.push(ms); return real(run,ms===30000 ? 150 : ms,...rest)};
    }"""

    def test_server_jobs_first_and_counted_alone(self):
        fetch = Mock(return_value=answer(*SAMPLE))
        self.configure(fetch)
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            q = page.locator
            expect(q("#loops-count")).to_have_text("2 Active")
            expect(q("#show-loops")).to_have_attribute("aria-label", "Loops, 2 Active")
            q("#show-loops").click()
            expect(q("#panel-content h3")).to_have_text(["Server loops", "Checks on this Mac"])
            rows = q("[data-server-loop]")
            self.assertEqual(rows.evaluate_all("els => els.map(el => el.dataset.serverLoop)"), ["sooner", "later", "paused"])
            expect(rows.locator("button, input, a, select")).to_have_count(0)
            for part in ("Every 2 min", "Active", "Read-only", "Next run · ", "sample-host · About sooner", "Last run · Running · "):
                expect(rows.nth(0)).to_contain_text(part)
            expect(rows.nth(1).locator(".x-pill.bad")).to_have_text("Failed")
            expect(rows.nth(2)).to_contain_text("Paused")
            expect(rows.nth(2)).not_to_contain_text("run ·")
            expect(q("#server-loops-status")).to_be_hidden()
            self.assertLessEqual(q("#panel-content").evaluate("el => el.scrollWidth-el.clientWidth"), 0)
            expect(q("[data-loop]")).to_have_count(4)
            self.assertTrue(page.evaluate("""() => document.getElementById('server-loops')
              .compareDocumentPosition(document.querySelector('[data-loop]')) & Node.DOCUMENT_POSITION_FOLLOWING"""))
            q('[data-loop="drafts"] input').uncheck()
            expect(q('[data-loop="drafts"] input')).not_to_be_checked()
            expect(q("#loops-count")).to_have_text("2 Active")
            q('[data-loop="turns"] button').click()
            expect(q('[data-loop="turns"]')).to_contain_text("Last run")
            fetch.assert_called_once_with()

    def test_refresh_outage_recovery_and_hidden_window(self):
        state = {"body": answer(*SAMPLE)}

        def fetch():
            if state["body"] is None:
                raise OSError(CANARY)
            return state["body"]
        self.configure(fetch)
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            q = page.locator
            expect(q("#loops-count")).to_have_text("2 Active")
            seen = []
            page.on("request", lambda request: seen.append(request.method) if request.url.endswith("/api/loops") else None)
            page.evaluate(self.FAST)
            q("#show-loops").click()
            expect(q("[data-server-loop]")).to_have_count(3)
            q('[data-loop="turns"] button').focus()
            state["body"] = None
            server.server_loops.tried = None
            expect(q("#server-loops-status")).to_contain_text("can't be reached")
            expect(q("#server-loops-status")).to_contain_text("Last update ")
            expect(q("#loops-count")).to_have_text("2 Active · Stale")
            expect(q("[data-server-loop]")).to_have_count(3)
            self.assertNotIn(CANARY, page.content())
            state["body"] = answer(row("sooner"))
            server.server_loops.tried = None
            expect(q("[data-server-loop]")).to_have_count(1)
            expect(q("#server-loops-status")).to_be_hidden()
            expect(q("#loops-count")).to_have_text("1 Active")
            expect(q('[data-loop="turns"] button')).to_be_focused()
            self.assertLessEqual({30000, 1000}, set(page.evaluate("delays")))
            page.evaluate("""() => {
              Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});
              document.dispatchEvent(new Event('visibilitychange'));
            }""")
            page.wait_for_timeout(250)
            seen.clear()
            page.wait_for_timeout(600)
            self.assertEqual(seen, [])
            page.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
            page.wait_for_timeout(400)
            self.assertEqual(set(seen), {"GET"})

    def test_first_answer_missing(self):
        self.configure(Mock(side_effect=OSError(CANARY)))
        with self.site(self.playwright.chromium, 900, 700) as (page, server):
            q = page.locator
            q("#show-loops").click()
            expect(q("#server-loops-status")).to_have_text("Server loops can't be reached. Check Tailscale on this Mac.")
            expect(q("#loops-count")).to_be_hidden()
            expect(q("#show-loops")).to_have_attribute("aria-label", "Loops")
            expect(q("[data-loop]")).to_have_count(4)

    def test_not_configured_never_polls(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            q = page.locator
            expect(q("#loops-count")).to_have_text("4 Active")
            seen = []
            page.on("request", lambda request: seen.append(request.url) if request.url.endswith("/api/loops") else None)
            page.evaluate(self.FAST)
            q("#show-loops").click()
            expect(q("[data-loop]")).to_have_count(4)
            expect(q("#server-loops")).to_have_count(0)
            expect(q("#panel-content h3")).to_have_count(0)
            page.wait_for_timeout(600)
            self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main()
