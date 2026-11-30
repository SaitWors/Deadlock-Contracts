import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from relay import recovery


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.collector = self.root / "collector"
        self.scheduler = self.root / "scheduler"
        self.volume = self.root / "volume"
        for path in (self.collector, self.scheduler, self.volume):
            path.mkdir()
        self.journal = self.volume / ".local/share/deadlock-api-ingest/gc-quota.json"
        self.journal.parent.mkdir(parents=True)
        self.journal.write_text('{"accounts":{}}')
        for name, value in (("COLLECTOR", str(self.collector)), ("SCHEDULER", str(self.scheduler)),
                            ("VOLATILE", (Path("/run"),))):
            patched = patch.object(recovery, name, value)
            patched.start()
            self.addCleanup(patched.stop)
        self.id = "a" * 64
        self.inspection = [self.id, "/contract-relay-ingest", "exited", "/usr/local/bin/deadlock-api-ingest",
                           ["--no-memory"], ["HOME=/var/lib/ingest", "RELAY_SCHEDULER_MODE=active",
                            f"RELAY_COLLECTOR_ALLOWLIST={self.collector}/participants.json",
                            f"RELAY_COLLECTOR_QUEUE={self.collector}/queue.json",
                            f"RELAY_SCHEDULER_STATUS={self.scheduler}/status.json"], [
            {"Type": "bind", "Source": str(self.collector), "Destination": str(self.collector), "RW": False},
            {"Type": "bind", "Source": str(self.scheduler), "Destination": str(self.scheduler), "RW": True},
            {"Type": "volume", "Source": str(self.volume), "Destination": "/var/lib/ingest", "RW": True},
        ]]
        self.runner = Mock(side_effect=self.docker)

    def docker(self, *args):
        if args[0] == "inspect":
            return subprocess.CompletedProcess(args, 0, json.dumps(self.inspection))
        return subprocess.CompletedProcess(args, 0, "")

    def recover(self, **kwargs):
        return recovery.recover("contract-relay-ingest", runner=self.runner, **kwargs)

    def test_only_starts_existing_container_by_verified_id(self):
        self.assertEqual(self.recover(), "start_requested")
        self.runner.assert_called_with("start", "--", self.id)
        self.assertEqual(self.runner.call_count, 2)
        self.assertEqual(self.journal.read_text(), '{"accounts":{}}')

    def test_running_container_is_not_restarted(self):
        self.inspection[2] = "running"
        self.assertEqual(self.recover(), "already_running")
        self.runner.assert_called_once()

    def test_preflight_validates_without_starting(self):
        self.inspection[2] = "running"
        self.assertEqual(self.recover(check_only=True), "preflight_ok")
        self.runner.assert_called_once()

    def test_refuses_missing_or_corrupt_quota_journal(self):
        for contents in (None, "{}", "invalid"):
            with self.subTest(contents=contents):
                self.journal.unlink(missing_ok=True)
                if contents is not None:
                    self.journal.write_text(contents)
                self.runner.reset_mock()
                with self.assertRaises(recovery.RecoveryError):
                    self.recover()
                self.runner.assert_called_once()

    def test_refuses_wrong_mount_or_unsafe_command(self):
        self.inspection[6][0]["RW"] = True
        with self.assertRaises(recovery.RecoveryError):
            self.recover()
        self.runner.assert_called_once()
        self.inspection[6][0]["RW"] = False
        self.inspection[4].append("--once")
        self.runner.reset_mock()
        with self.assertRaises(recovery.RecoveryError):
            self.recover()
        self.runner.assert_called_once()

    def test_refuses_missing_runtime_directory_and_shadowed_journal(self):
        self.collector.rmdir()
        with self.assertRaises(recovery.RecoveryError):
            self.recover()
        self.runner.assert_called_once()
        self.collector.mkdir()
        self.inspection[6].append({"Type": "tmpfs", "Source": "", "Destination": "/var/lib/ingest/.local", "RW": True})
        self.runner.reset_mock()
        with self.assertRaises(recovery.RecoveryError):
            self.recover()
        self.runner.assert_called_once()

    def test_refuses_missing_scheduler_path(self):
        self.inspection[5].pop()
        with self.assertRaisesRegex(recovery.RecoveryError, "scheduler_paths_invalid"):
            self.recover()
        self.runner.assert_called_once()

    def test_refuses_paused_container_or_failed_inspect(self):
        self.inspection[2] = "paused"
        with self.assertRaises(recovery.RecoveryError):
            self.recover()
        self.runner.assert_called_once()
        self.runner.reset_mock(side_effect=True)
        self.runner.return_value = subprocess.CompletedProcess([], 1, "private output")
        with self.assertRaisesRegex(recovery.RecoveryError, "inspect_failed"):
            self.recover()
        self.runner.assert_called_once()


class SystemdCollectorMountTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        self.collector = self.root / "contract-relay-collector"
        self.actual = self.private / self.collector.name
        self.actual.mkdir()
        self.collector.symlink_to(Path("private") / self.collector.name)
        self.mount = {"Type": "bind", "Source": str(self.collector),
                      "Destination": str(self.collector), "RW": False}
        patched = patch.object(recovery, "COLLECTOR", str(self.collector))
        patched.start()
        self.addCleanup(patched.stop)
        original = Path.lstat

        def root_owned(path):
            info = original(path)
            if path in (self.root, self.private, self.collector):
                values = list(info)
                values[4] = 0
                return os.stat_result(values)
            return info

        patched = patch.object(Path, "lstat", root_owned)
        patched.start()
        self.addCleanup(patched.stop)

    def test_accepts_systemd_dynamic_user_runtime_link(self):
        recovery.verify_mount([self.mount], str(self.collector), False)

    def test_refuses_arbitrary_link(self):
        self.collector.unlink()
        self.collector.symlink_to(self.root)
        with self.assertRaises(recovery.RecoveryError):
            recovery.verify_mount([self.mount], str(self.collector), False)

    def test_refuses_writable_private_parent(self):
        self.private.chmod(0o777)
        with self.assertRaises(recovery.RecoveryError):
            recovery.verify_mount([self.mount], str(self.collector), False)

    def test_refuses_nested_link(self):
        self.actual.rmdir()
        self.actual.symlink_to(self.root)
        with self.assertRaises(recovery.RecoveryError):
            recovery.verify_mount([self.mount], str(self.collector), False)

    def test_refuses_writable_collector_mount(self):
        self.mount["RW"] = True
        with self.assertRaises(recovery.RecoveryError):
            recovery.verify_mount([self.mount], str(self.collector), False)

    def test_refuses_link_for_other_mount(self):
        with patch.object(recovery, "COLLECTOR", "/not-collector"):
            with self.assertRaises(recovery.RecoveryError):
                recovery.verify_mount([self.mount], str(self.collector), False)


if __name__ == "__main__":
    unittest.main()
