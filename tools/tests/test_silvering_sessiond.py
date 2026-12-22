"""silvering-sessiond: starts one fixed program for one user over a local socket."""
import os
import pathlib
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
SOURCE = REPO / "silvering" / "opt-in" / "session" / "silvering_sessiond.c"


class SessiondTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which("gcc") or shutil.which("clang")
        if not cc or not hasattr(socket, "SO_PEERCRED"):
            raise unittest.SkipTest("needs a C compiler on Linux")
        cls.cc = cc
        cls.build = pathlib.Path(tempfile.mkdtemp(prefix="sessiond-"))
        cls.addClassCleanup(shutil.rmtree, cls.build, ignore_errors=True)
        cls.flags = ["-std=gnu99", "-O2", "-Wall", "-Wextra", "-Werror", str(SOURCE)]
        subprocess.run([cc, "-DSILVERING_SESSIOND_TEST_MODE", *cls.flags, "-o", str(cls.build / "test")],
                       check=True, capture_output=True, text=True)

    def start(self, script, uid=None):
        tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        program = tmp / "session"
        program.write_text("#!/bin/sh\n" + script, encoding="utf-8")
        program.chmod(0o755)
        self.path = tmp / "socket"
        self.log = open(tmp / "log", "w+", encoding="utf-8")
        self.addCleanup(self.log.close)
        daemon = subprocess.Popen(
            [str(self.build / "test"), str(self.path), str(program), str(os.getuid() if uid is None else uid)],
            stderr=self.log, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        self.addCleanup(daemon.wait)
        self.addCleanup(daemon.kill)
        for _ in range(200):
            if "ready" in self.read_log():
                return
            time.sleep(0.02)
        self.fail("did not start: " + self.read_log())

    def read_log(self):
        self.log.seek(0)
        return self.log.read()

    def connect(self):
        client = socket.socket(socket.AF_UNIX)
        self.addCleanup(client.close)
        client.settimeout(10)
        client.connect(str(self.path))
        return client

    def read_all(self, client):
        data = b""
        while piece := client.recv(4096):
            data += piece
        return data

    def test_connection_is_the_sessions_input_and_output(self):
        self.start('read line; echo "got $line"; ls /proc/self/fd | wc -l\n')
        client = self.connect()
        client.sendall(b"hello\n")
        lines = self.read_all(client).decode().splitlines()
        self.assertEqual(lines[0], "got hello")
        self.assertLessEqual(int(lines[1]), 4, "a descriptor leaked into the session")

    def test_session_gets_the_clients_environment(self):
        self.start('echo "$SESSIOND_MARK"\n')
        code = ("import socket,sys;s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);"
                "print(s.makefile().read().strip())")
        done = subprocess.run(["python3", "-c", code, str(self.path)], capture_output=True, text=True,
                              timeout=20, env={**os.environ, "SESSIOND_MARK": "from-client"})
        self.assertEqual(done.stdout.strip(), "from-client", done.stderr)

    def test_refuses_any_other_user(self):
        self.start("echo started\n", uid=os.getuid() + 1)
        if os.getuid() == 0:
            self.skipTest("run as an ordinary user")
        self.assertEqual(self.read_all(self.connect()), b"")
        self.assertIn("refused a client", self.read_log())

    def test_limits_open_sessions_and_recovers(self):
        self.start("echo up; cat >/dev/null\n")
        first, second = self.connect(), self.connect()
        self.assertEqual(first.recv(3), b"up\n")
        self.assertEqual(second.recv(3), b"up\n")
        self.assertEqual(self.read_all(self.connect()), b"")
        first.close()  # Its program ends when its input ends.
        for _ in range(100):
            third = self.connect()
            if third.recv(3) == b"up\n":
                return
            time.sleep(0.05)
        self.fail("a finished session still counts: " + self.read_log())

    def test_production_build_takes_no_arguments_and_needs_root(self):
        binary = self.build / "production"
        subprocess.run([self.cc, *self.flags, "-o", str(binary)], check=True, capture_output=True, text=True)
        self.assertEqual(subprocess.run([str(binary), "/tmp/x", "/bin/sh", "0"], timeout=10).returncode, 2)
        if os.getuid() != 0:
            self.assertEqual(subprocess.run([str(binary)], timeout=10).returncode, 2)


if __name__ == "__main__":
    unittest.main()
