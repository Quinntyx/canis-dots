"""Offline OAuth regression tests; never read real credentials or call Google.

Run: python3 -B -m unittest discover -s docs/host/tests -p test_gcal_sync.py -v
Set GCAL_SYNC_UNDER_TEST to test the deployed script instead of its source.
"""

import base64
import contextlib
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request


SOURCE = Path(__file__).resolve().parents[3] / (
    "dot_config/pi/profiles/omn-assistant/skills/gcal-sync/bin/executable_gcal-sync"
)
SCRIPT = Path(os.environ.get("GCAL_SYNC_UNDER_TEST", SOURCE))
LOADER = importlib.machinery.SourceFileLoader("gcal_sync_test_target", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
gcal = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(gcal)


class CallbackTests(unittest.TestCase):
    redirect = "http://127.0.0.1:43210/oauth2callback"
    state = "this-login-attempt"

    def response(self, **params):
        return self.redirect + "?" + urllib.parse.urlencode(params)

    def test_valid_full_url_decodes_code(self):
        result = gcal.parse_authorization_response(
            self.response(code="code/with+symbols", state=self.state),
            self.redirect, self.state,
        )
        self.assertEqual(result, {"code": "code/with+symbols"})

    def test_surrounding_whitespace_and_extra_google_fields(self):
        response = self.response(code="valid", state=self.state, scope="calendar")
        self.assertEqual(
            gcal.parse_authorization_response(" \n" + response + "\n ", self.redirect, self.state),
            {"code": "valid"},
        )

    def test_declined_consent(self):
        self.assertEqual(
            gcal.parse_authorization_response(
                self.response(error="access_denied", state=self.state), self.redirect, self.state,
            ),
            {"error": "access_denied"},
        )

    def test_rejects_other_redirects_and_bare_codes(self):
        valid_query = "?code=secret-code&state=" + self.state
        invalid = [
            "secret-code",
            "https://accounts.google.com/signin" + valid_query,
            "http://evil.example:43210/oauth2callback" + valid_query,
            "http://127.0.0.1:43211/oauth2callback" + valid_query,
            "https://127.0.0.1:43210/oauth2callback" + valid_query,
            "http://127.0.0.1:43210/wrong-path" + valid_query,
            "http://user@127.0.0.1:43210/oauth2callback" + valid_query,
            "http://127.0.0.1:notaport/oauth2callback" + valid_query,
            self.redirect + valid_query + "#fragment",
        ]
        for response in invalid:
            with self.subTest(response=response):
                with self.assertRaises(ValueError) as caught:
                    gcal.parse_authorization_response(response, self.redirect, self.state)
                self.assertNotIn("secret-code", str(caught.exception))

    def test_rejects_missing_wrong_or_duplicate_states(self):
        queries = ["code=secret-code", "code=secret-code&state=wrong",
                   "code=secret-code&state=", "code=secret-code&state=%E2%98%83",
                   "code=secret-code&state=" + self.state + "&state=" + self.state]
        for query in queries:
            with self.subTest(query=query), self.assertRaises(ValueError):
                gcal.parse_authorization_response(self.redirect + "?" + query, self.redirect, self.state)

    def test_rejects_missing_empty_duplicate_or_conflicting_codes(self):
        queries = ["", "&code=", "&code=one&code=two", "&code=one&error=access_denied",
                   "&error=", "&error=one&error=two"]
        for query in queries:
            with self.subTest(query=query), self.assertRaises(ValueError):
                gcal.parse_authorization_response(
                    self.redirect + "?state=" + self.state + query, self.redirect, self.state,
                )

    def test_bad_paste_can_be_retried_without_echoing_secrets(self):
        output = io.StringIO()
        with mock.patch.object(gcal.sys.stdin, "isatty", return_value=False), \
                mock.patch("builtins.input", side_effect=[
                    self.response(code="secret-bad", state="wrong"),
                    self.response(code="valid", state=self.state),
                ]), contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = gcal.read_authorization_response(self.redirect, self.state)
        self.assertEqual(result, {"code": "valid"})
        self.assertIn("State mismatch", output.getvalue())
        self.assertNotIn("secret-bad", output.getvalue())

    def test_terminal_paste_is_hidden(self):
        with mock.patch.object(gcal.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(gcal.getpass, "getpass", return_value=self.response(
                    code="valid", state=self.state,
                )) as hidden, mock.patch("builtins.input") as plain, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(gcal.read_authorization_response(self.redirect, self.state), {"code": "valid"})
        hidden.assert_called_once()
        plain.assert_not_called()

    def test_eof_and_interrupt_abort_cleanly(self):
        for error in (EOFError, KeyboardInterrupt):
            with self.subTest(error=error), \
                    mock.patch.object(gcal.sys.stdin, "isatty", return_value=False), \
                    mock.patch("builtins.input", side_effect=error), \
                    mock.patch.object(gcal, "log_failure"), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                gcal.read_authorization_response(self.redirect, self.state)


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.out = io.StringIO()
        self.stack.enter_context(contextlib.redirect_stdout(self.out))
        self.stack.enter_context(contextlib.redirect_stderr(self.out))
        self.stack.enter_context(mock.patch.object(gcal, "load_client", return_value=(
            "fake-client", "fake-secret", [],
        )))
        self.exchange = self.stack.enter_context(mock.patch.object(gcal, "token_request", return_value={
            "access_token": "fake-access", "refresh_token": "fake-refresh", "expires_in": 3600,
        }))
        self.save = self.stack.enter_context(mock.patch.object(gcal, "save_token"))
        self.stack.enter_context(mock.patch.object(gcal, "log_failure"))
        self.browser = self.stack.enter_context(mock.patch.object(gcal.webbrowser, "open"))
        self.stack.enter_context(mock.patch.object(gcal.sys.stdin, "isatty", return_value=False))

    def printed_parameters(self):
        url = next(line for line in self.out.getvalue().splitlines() if line.startswith("https://accounts.google.com/"))
        return {key: values[0] for key, values in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}

    def pasted_redirect(self, prompt):
        params = self.printed_parameters()
        # Manual mode closes its callback socket; no SSH tunnel is needed.
        port = urllib.parse.urlsplit(params["redirect_uri"]).port
        with self.assertRaises(OSError):
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                pass
        return params["redirect_uri"] + "?" + urllib.parse.urlencode({
            "state": params["state"], "code": "fake-authorization-code",
        })

    def test_headless_flow_uses_pkce_and_never_opens_browser(self):
        with mock.patch("builtins.input", side_effect=self.pasted_redirect):
            gcal.authorize_interactive(no_browser=True)
        self.browser.assert_not_called()
        self.exchange.assert_called_once()
        self.save.assert_called_once()
        params = self.printed_parameters()
        exchange = self.exchange.call_args.args[0]
        expected = base64.urlsafe_b64encode(hashlib.sha256(exchange["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(params["code_challenge"], expected)
        self.assertEqual(params["code_challenge_method"], "S256")
        self.assertEqual(params["access_type"], "offline")
        self.assertEqual(exchange["redirect_uri"], params["redirect_uri"])
        self.assertEqual(exchange["code"], "fake-authorization-code")
        self.assertIn("obtained_at", self.save.call_args.args[0])
        self.assertNotIn("fake-authorization-code", self.out.getvalue())
        self.assertNotIn("fake-access", self.out.getvalue())
        self.assertNotIn("fake-secret", self.out.getvalue())

    def test_browser_launch_failure_falls_back_to_paste(self):
        self.browser.return_value = False
        with mock.patch("builtins.input", side_effect=self.pasted_redirect):
            gcal.authorize_interactive()
        self.browser.assert_called_once()
        self.save.assert_called_once()

    def test_browser_launch_error_falls_back_to_paste(self):
        self.browser.side_effect = gcal.webbrowser.Error("no browser")
        with mock.patch("builtins.input", side_effect=self.pasted_redirect):
            gcal.authorize_interactive()
        self.save.assert_called_once()

    def test_denied_consent_does_not_overwrite_credentials(self):
        def declined(prompt):
            params = self.printed_parameters()
            return params["redirect_uri"] + "?" + urllib.parse.urlencode({
                "state": params["state"], "error": "access_denied",
            })
        with mock.patch("builtins.input", side_effect=declined), self.assertRaises(SystemExit):
            gcal.authorize_interactive(no_browser=True)
        self.exchange.assert_not_called()
        self.save.assert_not_called()

    def test_aborted_paste_does_not_overwrite_credentials(self):
        with mock.patch("builtins.input", side_effect=EOFError), self.assertRaises(SystemExit):
            gcal.authorize_interactive(no_browser=True)
        self.exchange.assert_not_called()
        self.save.assert_not_called()

    def test_desktop_callback_still_works_after_invalid_request(self):
        failures = []
        threads = []

        def open_browser(url):
            params = self.printed_parameters()

            def send_callback():
                try:
                    with self.assertRaises(urllib.error.HTTPError) as caught:
                        urllib.request.urlopen(params["redirect_uri"] + "?state=wrong&code=secret", timeout=3)
                    self.assertEqual(caught.exception.code, 400)
                    callback = params["redirect_uri"] + "?" + urllib.parse.urlencode({
                        "state": params["state"], "code": "desktop-code",
                    })
                    with urllib.request.urlopen(callback, timeout=3) as response:
                        self.assertEqual(response.status, 200)
                except BaseException as exc:
                    failures.append(exc)
            thread = threading.Thread(target=send_callback, daemon=True)
            threads.append(thread)
            thread.start()
            return True

        self.browser.side_effect = open_browser
        with mock.patch("builtins.input") as paste:
            gcal.authorize_interactive()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertFalse(failures, failures)
        paste.assert_not_called()
        self.assertEqual(self.exchange.call_args.args[0]["code"], "desktop-code")
        self.save.assert_called_once()

    def test_desktop_timeout_does_not_overwrite_credentials(self):
        self.browser.return_value = True
        with mock.patch.object(gcal.time, "monotonic", side_effect=[0, 301]), self.assertRaises(SystemExit):
            gcal.authorize_interactive()
        self.exchange.assert_not_called()
        self.save.assert_not_called()
        self.assertIn("--no-browser", self.out.getvalue())


class CommandLineTests(unittest.TestCase):
    def test_auth_mode_selection_never_syncs(self):
        cases = [(["--auth"], {}, False), (["--auth", "--no-browser"], {}, True)]
        for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
            cases.append((["--auth"], {key: "ssh-session"}, True))
        for args, env, manual in cases:
            with self.subTest(args=args, env=env), \
                    mock.patch.dict(gcal.os.environ, env, clear=True), \
                    mock.patch.object(gcal.sys, "argv", ["gcal-sync"] + args), \
                    mock.patch.object(gcal, "authorize_interactive") as auth, \
                    mock.patch.object(gcal, "read_tasks") as tasks, \
                    mock.patch.object(gcal, "Api") as api:
                gcal.main()
                auth.assert_called_once_with(no_browser=manual)
                tasks.assert_not_called()
                api.assert_not_called()

    def test_invalid_flags_fail_without_sync_or_auth(self):
        for args in (["--no-browser"], ["--typo"]):
            with self.subTest(args=args), \
                    mock.patch.object(gcal.sys, "argv", ["gcal-sync"] + args), \
                    mock.patch.object(gcal, "authorize_interactive") as auth, \
                    mock.patch.object(gcal, "read_tasks") as tasks, \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                gcal.main()
            self.assertEqual(caught.exception.code, 2)
            auth.assert_not_called()
            tasks.assert_not_called()

    def test_token_cache_remains_private(self):
        with tempfile.TemporaryDirectory() as temp:
            token_path = os.path.join(temp, "token.json")
            with mock.patch.object(gcal, "CONFIG_DIR", temp), mock.patch.object(gcal, "TOKEN_PATH", token_path):
                gcal.save_token({"refresh_token": "test-only"})
            self.assertEqual(os.stat(token_path).st_mode & 0o777, 0o600)
            with open(token_path) as token:
                self.assertEqual(json.load(token), {"refresh_token": "test-only"})


if __name__ == "__main__":
    unittest.main()
