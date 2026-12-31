"""The sandboxed provider program reaches its own login in the key store, not the owner's other passwords."""
import json
import os
from types import SimpleNamespace
import unittest
from unittest import mock

from yaver_linux.providers import secret_bus as B

ITEM = "/org/freedesktop/secrets/collection/login/7"


class Rules(unittest.TestCase):
    def test_contents_only_of_the_own_entry(self):
        rules = B.rules((ITEM,))
        reading = [r for r in rules if ".Item." in r]
        self.assertEqual({r.rpartition("@")[2] for r in reading}, {ITEM})
        self.assertFalse([r for r in rules if "--talk" in r or "GetSecrets" in r or ".Item.*" in r or r.endswith("Secret.*")])
        self.assertEqual(rules[0], "--filter")

    def test_without_a_login_nothing_can_be_read(self):
        self.assertFalse([r for r in B.rules(()) if ".Item." in r])


class Lookup(unittest.TestCase):
    def ask(self, data, code=0):
        with mock.patch.object(B.Path, "is_file", return_value=True), mock.patch.object(
                B.subprocess, "run", return_value=SimpleNamespace(returncode=code, stdout=data)) as run:
            return B.login_items("unix:path=/x"), run.call_args[0][0]

    def test_locked_and_unlocked_places_are_found_and_only_addresses_are_asked_for(self):
        found, argv = self.ask(json.dumps({"type": "aoao", "data": [[ITEM], [ITEM[:-1] + "8"]]}))
        self.assertEqual(found, (ITEM, ITEM[:-1] + "8"))
        self.assertIn("SearchItems", argv)
        self.assertEqual(argv[-4:], ["service", "gemini", "username", "antigravity-unified"])

    def test_old_and_new_login_names_are_asked_for_by_their_whole_name(self):
        """agy 1.6.7 renamed its entry; with only the old name Yaver said the owner was signed out (2026-12-31)."""
        new = ITEM[:-1] + "9"

        def answer(argv, **_):
            if argv[-1] == "antigravity":
                raise B.subprocess.TimeoutExpired(argv, 5)  # one name without an answer does not hide the other
            return SimpleNamespace(returncode=0, stdout=json.dumps({"data": [[new], []]}))
        with mock.patch.object(B.Path, "is_file", return_value=True), mock.patch.object(B.subprocess, "run", side_effect=answer) as run:
            self.assertEqual(B.login_items("unix:path=/x"), (new,))
        self.assertEqual([call[0][0][-5:] for call in run.call_args_list],
                         [["2", "service", "gemini", "username", name] for name in ("antigravity", "antigravity-unified")])

    def test_a_strange_answer_opens_nothing(self):
        for data in ("", "[]", '{"data": null}', json.dumps({"data": [["/org/freedesktop/secrets/collection/*"], [ITEM + " --talk=x", 5], "x"]})):
            self.assertEqual(self.ask(data)[0], (), data)
        self.assertEqual(self.ask(json.dumps({"data": [[ITEM], []]}), code=1)[0], ())


class Door(unittest.TestCase):
    """A login made while Yaver runs: the next program gets a door that knows it, the running one keeps its own."""

    def setUp(self):
        self.bus, self.started = B.SecretBus(), []
        self.addCleanup(self.bus.close)

        def start(argv, pass_fds, **_):
            open(argv[3], "w").close()
            os.write(pass_fds[0], b"x")
            proc = mock.Mock(argv=argv)
            proc.poll.return_value = None
            self.started.append(proc)
            return proc
        self.items = ()
        for patch in (mock.patch.object(B.subprocess, "Popen", side_effect=start), mock.patch.object(B, "login_items", side_effect=lambda _a: self.items),
                      mock.patch.object(B.SecretBus, "_program", return_value="/usr/bin/xdg-dbus-proxy"),
                      mock.patch.dict(os.environ, DBUS_SESSION_BUS_ADDRESS="unix:path=/x")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_new_login_opens_a_new_door_and_the_old_one_stays(self):
        first = self.bus.socket()
        self.assertEqual(self.bus.socket(), first)
        self.items = (ITEM,)
        second = self.bus.socket()
        self.assertNotEqual(first, second)
        self.assertTrue(first.exists())
        self.started[0].terminate.assert_not_called()
        self.assertIn(f"--call=org.freedesktop.secrets=org.freedesktop.Secret.Item.GetSecret@{ITEM}", self.started[1].argv)
        self.items = ()  # the store did not answer: no reason to change anything
        self.assertEqual(self.bus.socket(), second)
        self.bus.close()
        self.assertFalse(first.exists() or second.exists())
        for proc in self.started:
            proc.terminate.assert_called()


if __name__ == "__main__":
    unittest.main()
