import json
import ssl
import subprocess
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request

from relay import manager, protocol, publisher, steam_friends


NOW = datetime(2026, 11, 27, 10, tzinfo=timezone.utc)
ONE = "00000000-0000-4000-8000-000000000001"
TWO = "00000000-0000-4000-8000-000000000002"


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.snapshot = self.root / "status.json"
        self.state = self.root / "delivery.json"
        self.manual = self.root / "friends.json"
        self.client = Mock()

    def status(self, observed=NOW):
        protocol.atomic_json(self.snapshot, {
            "container_status": "running", "gc_logs": "recent", "observed_at": observed.isoformat(),
            "last_metadata_quota_signal_at": observed.isoformat(),
            "raw_log": "should never leave host", "metrics": {"cpu_percent": 1.2, "ram_bytes": 42, "raw": "discard"},
        })

    def cycle(self, **kwargs):
        return manager.Manager(self.client, self.state, self.snapshot, self.manual, **kwargs)

    def steam_session(self, expiry: datetime):
        steam = Mock(account="76561198000000333")
        steam.credential_status.return_value = {
            "credential": "expiring", "expires_at": int(expiry.timestamp()),
        }
        return steam

    def test_publisher_exports_typed_docker_data(self):
        status = {
            "checked_at": NOW.isoformat(), "container_status": "running", "gc_logs": "recent",
            "container": "name", "raw": "private", "last_salt_upload": {"at": NOW.isoformat(), "count": 4},
        }
        with patch.object(publisher.contract_relay_status, "check", return_value=(status, 0)):
            with patch.object(publisher.contract_relay_status, "docker", return_value=subprocess.CompletedProcess(
                ["docker"], 0, "101.02%\t1.5MiB / 7.6GiB\n",
            )) as docker:
                publisher.publish("container", self.snapshot)
        observed = protocol.read_json(self.snapshot)
        self.assertEqual(observed["last_salt_upload"]["count"], 4)
        self.assertEqual(observed["metrics"], {"cpu_percent": 101.02, "ram_bytes": 1_572_864})
        self.assertNotIn("raw", observed)
        self.assertNotIn("container", observed)
        self.assertEqual(docker.call_args.args[:2], ("stats", "--no-stream"))

    def test_stale_snapshot_and_heartbeat_only(self):
        self.status(observed=NOW - timedelta(minutes=5))
        self.cycle(heartbeat_only=True).tick(NOW)
        self.client.request.assert_called_once()
        path, heartbeat = self.client.request.call_args.args
        self.assertEqual(path, "/heartbeat")
        self.assertEqual(heartbeat["events"], ["host_snapshot_unavailable"])
        self.assertEqual(heartbeat["ingest"], {"container_status": "unknown", "gc_logs": "unavailable"})

    def test_community_heartbeat_negotiates_and_falls_back_to_old_api(self):
        collector, queue = self.root / "participants.json", self.root / "queue.json"
        steam = self.steam_session(NOW)
        steam.credential_status.return_value = {"credential": "expired", "expires_at": int(NOW.timestamp())}
        cycle = self.cycle(steam_session=steam, collector=collector, scheduler_queue=queue)
        bodies = []
        modern = True

        def request(path, body):
            self.assertEqual(path, "/heartbeat")
            bodies.append(body)
            if not modern and "steam_community" in body:
                raise protocol.RequestFailed(422)
            return {"steam_community_supported": True} if modern else {"applied": 1}

        self.client.request.side_effect = request
        self.assertEqual(cycle.tick(NOW), 60)
        self.assertNotIn("steam_community", bodies[-1])
        self.assertEqual(cycle.tick(NOW + timedelta(minutes=1)), 60)
        view = bodies[-1]["steam_community"]
        self.assertEqual(view["credential"], "expired")
        self.assertEqual(view["renewal_mode"], "manual")
        self.assertNotIn("steam_session", bodies[-1]["ingest"])
        self.assertFalse(collector.exists())
        self.assertFalse(queue.exists())
        steam.relationships.assert_not_called()

        modern = False
        self.assertEqual(cycle.tick(NOW + timedelta(minutes=2)), 60)
        self.assertIn("steam_community", bodies[-2])
        self.assertEqual(bodies[-1], {key: value for key, value in bodies[-2].items() if key != "steam_community"})
        self.assertEqual(cycle.tick(NOW + timedelta(minutes=3)), 60)
        self.assertEqual(len([body for body in bodies if "steam_community" in body]), 2)

    def test_heartbeat_only_can_clear_an_old_community_report(self):
        self.client.request.return_value = {"steam_community_supported": True}
        cycle = self.cycle(heartbeat_only=True)
        cycle.tick(NOW)
        self.assertNotIn("steam_community", self.client.request.call_args.args[1])
        cycle.tick(NOW + timedelta(minutes=1))
        self.assertIsNone(self.client.request.call_args.args[1]["steam_community"])

    def test_community_snapshot_whitelists_data_and_preserves_actual_observation_time(self):
        old = NOW - timedelta(minutes=8)
        report = {
            "observed_at": old.isoformat(), "credential": "invalid", "reason": "invalid_format",
            "relationship_check": "unchecked", "last_confirmed_at": (old - timedelta(minutes=2)).isoformat(),
            "refresh_token": "do-not-export", "raw": "do-not-export", "password": "do-not-export",
        }
        safe = protocol.community_snapshot(report)
        self.assertEqual(safe, {
            "observed_at": report["observed_at"], "credential": "invalid", "reason": "invalid_format",
            "relationship_check": "unchecked", "last_confirmed_at": report["last_confirmed_at"],
            "renewal_mode": "manual",
        })
        legacy = {
            "credential": "expiring", "expires_at": int(NOW.timestamp()),
            "observed_at": old.isoformat(), "relationship_check": "confirmed",
        }
        self.assertEqual(protocol.community_snapshot(legacy)["relationship_check"], "unchecked")

    def test_pending_heartbeat_retries_after_restart(self):
        self.status()
        client = self.client
        client.request.side_effect = protocol.RequestFailed(503, 120)
        delay = self.cycle(heartbeat_only=True).tick(NOW)
        self.assertEqual(delay, 120)
        original = client.request.call_args.args
        self.assertNotIn("raw", json.dumps(original))
        self.assertNotIn("raw", self.state.read_text())
        client.reset_mock(side_effect=True)
        restarted = self.cycle(heartbeat_only=True)
        self.assertEqual(restarted.tick(NOW + timedelta(seconds=1)), 119)
        client.request.assert_not_called()
        self.assertEqual(restarted.tick(NOW + timedelta(seconds=120)), 60)
        client.request.assert_called_once_with(*original)
        self.assertNotIn("pending", protocol.read_json(self.state))

    def test_bad_request_heartbeat_is_not_repeated_forever(self):
        self.client.request.side_effect = protocol.RequestFailed(422)
        self.cycle(heartbeat_only=True).tick(NOW)
        self.assertNotIn("pending", protocol.read_json(self.state))

    def test_participant_pages_gate_current_consent(self):
        self.status()
        protocol.atomic_json(self.manual, {"observations": [
            {"connection_id": ONE, "observed_at": NOW.isoformat(), "state": "connected"},
            {"connection_id": TWO, "observed_at": NOW.isoformat(), "state": "unknown"},
        ]})

        def reply(path, payload=None, after=None):
            if path == "/participants":
                rows = [{"connection_id": ONE, "steam_id64": "76561198000000111"}] if after is None else []
                return {"participants": rows, "next_cursor": ONE if after is None else None}
            return {"applied": 1}

        self.client.request.side_effect = reply
        self.cycle().tick(NOW)
        calls = self.client.request.call_args_list
        self.assertEqual(calls[1].kwargs["after"], ONE)
        self.assertEqual(calls[2].args[1]["observations"], [
            {"connection_id": ONE, "observed_at": NOW.isoformat(), "state": "connected", "source": "manual"},
        ])
        self.assertNotIn("steam_id64", self.state.read_text())
        self.assertNotIn(ONE, self.state.read_text())
        self.client.request.reset_mock()
        self.cycle().tick(NOW + timedelta(seconds=60))
        self.assertNotIn("/friendship-status", [call.args[0] for call in self.client.request.call_args_list])

    def test_unauthorized_participant_read_still_reports_heartbeat(self):
        self.status()
        protocol.atomic_json(self.manual, {"observations": []})
        self.client.request.side_effect = [protocol.RequestFailed(403), {"applied": 1}]
        self.cycle().tick(NOW)
        self.assertEqual(self.client.request.call_args.args[1]["events"], ["participant_sync_failed"])

    def test_rate_limit_delays_other_requests(self):
        self.status()
        protocol.atomic_json(self.manual, {"observations": []})
        self.client.request.side_effect = protocol.RequestFailed(429, 499)
        self.assertEqual(self.cycle().tick(NOW), 499)
        self.client.request.assert_called_once_with("/participants", after=None)
        self.assertIn("pending", protocol.read_json(self.state))

    def test_expired_manual_observation_does_not_count(self):
        protocol.atomic_json(self.manual, {"observations": [
            {"connection_id": ONE, "observed_at": (NOW - timedelta(days=1)).isoformat(), "state": "connected"},
        ]})
        self.assertEqual(manager.manual_observations(self.manual, NOW), [])

    def test_steam_sync_submits_only_consented_connections_and_persists_its_interval(self):
        self.status()
        protocol.atomic_json(self.manual, {"observations": []})
        self.client.request.side_effect = lambda path, payload=None, after=None: (
            {"participants": [
                {"connection_id": ONE, "steam_id64": "76561198000000111"},
                {"connection_id": TWO, "steam_id64": "76561198000000222"},
            ], "next_cursor": None} if path == "/participants" else {"applied": 2}
        )
        steam = Mock()
        steam.friend_ids.return_value = {"76561198000000111", "76561198000000333"}
        self.cycle(steam=steam).tick(NOW)
        submitted = next(call.args[1] for call in self.client.request.call_args_list if call.args[0] == "/friendship-status")
        self.assertEqual(submitted["observations"], [
            {"connection_id": ONE, "observed_at": NOW.isoformat(), "state": "connected", "source": "steam_web_api"},
            {"connection_id": TWO, "observed_at": NOW.isoformat(), "state": "disconnected", "source": "steam_web_api"},
        ])
        state = self.state.read_text()
        for private in (ONE, TWO, "76561198"):
            self.assertNotIn(private, state)
        self.cycle(steam=steam).tick(NOW + timedelta(minutes=1))
        steam.friend_ids.assert_called_once_with()

    def test_unavailable_steam_preserves_manual_observation_and_honors_retry_after(self):
        self.status()
        protocol.atomic_json(self.manual, {"observations": [
            {"connection_id": ONE, "observed_at": NOW.isoformat(), "state": "connected"},
        ]})
        self.client.request.side_effect = lambda path, payload=None, after=None: (
            {"participants": [{"connection_id": ONE, "steam_id64": "76561198000000111"}], "next_cursor": None}
            if path == "/participants" else {"applied": 1}
        )
        steam = Mock()
        steam.friend_ids.side_effect = protocol.RequestFailed(429, 7200)
        self.assertEqual(self.cycle(steam=steam).tick(NOW), 60)
        self.assertEqual(self.client.request.call_args.args[1]["events"], ["friendship_sync_failed"])
        submitted = [call.args[1] for call in self.client.request.call_args_list if call.args[0] == "/friendship-status"]
        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0]["observations"][0]["source"], "manual")
        self.cycle(steam=steam).tick(NOW + timedelta(hours=1, seconds=1))
        steam.friend_ids.assert_called_once_with()

    def test_steam_client_requests_public_api_and_accepts_only_a_complete_friend_list(self):
        key = "a" * 32
        key_file = self.root / "steam-key"
        key_file.write_text(key)
        steam = steam_friends.SteamFriends("76561198000000444", key_file)
        with patch.object(steam.opener, "open") as open_request:
            response = open_request.return_value.__enter__.return_value
            response.read.return_value = b'{"friendslist":{"friends":[{"steamid":"76561198000000555","relationship":"friend"}]}}'
            self.assertEqual(steam.friend_ids(), {"76561198000000555"})
            self.assertEqual(open_request.call_args.args[0].full_url,
                             "https://api.steampowered.com/ISteamUser/GetFriendList/v1/?steamid=76561198000000444&relationship=friend")
            self.assertEqual(open_request.call_args.args[0].get_header("X-webapi-key"), key)
            response.read.return_value = b'{"friendslist":{"friends":[]}}'
            self.assertEqual(steam.friend_ids(), set())
            for invalid in (b'<html>', b'{}', b'{"friendslist":{}}', b'{"friendslist":{"friends":[{}]}}'):
                response.read.return_value = invalid
                with self.assertRaises(protocol.RequestFailed):
                    steam.friend_ids()
            open_request.side_effect = HTTPError("", 401, "private", {}, None)
            with self.assertRaises(protocol.RequestFailed) as error:
                steam.friend_ids()
            self.assertEqual(error.exception.status, 401)

    def test_https_transport_uses_certificate_validation_and_no_redirect(self):
        token_path = self.root / "token"
        token_path.write_text("mcg." + "a" * 43)
        for bad in ("http://example.invalid", "https://user:pass@example.invalid", "https://example.invalid/extra"):
            with self.assertRaises(ValueError):
                protocol.RelayClient(bad, token_path)
        client = protocol.RelayClient("https://example.invalid", token_path)
        https = next(handler for handler in client.opener.handlers if isinstance(handler, protocol.HTTPSHandler))
        self.assertEqual(https._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(https._context.check_hostname)
        redirect = next(handler for handler in client.opener.handlers if isinstance(handler, protocol.NoRedirect))
        self.assertIsNone(redirect.redirect_request(Request(client.origin), None, 302, "", {}, "https://other.invalid"))
        with patch.object(client.opener, "open") as open_request:
            open_request.return_value.__enter__.return_value.read.return_value = b'{"protocol_version":1,"applied":1}'
            result = client.request("/heartbeat", {"protocol_version": 1})
        request = open_request.call_args.args[0]
        self.assertEqual(result["applied"], 1)
        self.assertEqual(request.full_url, "https://example.invalid/api/internal/relay/v1/heartbeat")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + token_path.read_text())

    def test_automatic_steam_rate_limit_removes_roster_and_survives_restart(self):
        self.status()
        collector = self.root / "collector.json"
        collector.write_text("previous roster")
        self.client.request.return_value = {"participants": [], "next_cursor": None}
        steam = self.steam_session(NOW + timedelta(hours=1))
        steam.relationships.side_effect = steam_friends.SteamCommunityFailure(429, 180)

        self.assertEqual(self.cycle(steam_session=steam, collector=collector).tick(NOW), 60)
        self.assertFalse(collector.exists())
        self.assertEqual(self.client.request.call_args.args[1]["events"], ["steam_enrollment_failed"])
        self.assertEqual(protocol.read_json(self.root / "steam-session.json")["relationship_check"], "unavailable")
        restarted = self.cycle(steam_session=steam, collector=collector)
        self.assertEqual(restarted.tick(NOW + timedelta(seconds=179)), 60)
        steam.relationships.assert_called_once()
        steam.accept_incoming.assert_not_called()

    def test_expired_community_credential_removes_outputs_and_recovers_on_restart(self):
        self.status()
        collector = self.root / "participants.json"
        queue = self.root / "queue.json"
        collector.write_text("previous roster")
        queue.write_text("previous tasks")
        expires_at = int(NOW.timestamp())
        steam = self.steam_session(NOW)
        steam.credential_status.return_value = {"credential": "expired", "expires_at": expires_at}

        self.cycle(steam_session=steam, collector=collector, scheduler_queue=queue).tick(NOW)

        self.assertFalse(collector.exists())
        self.assertFalse(queue.exists())
        steam.relationships.assert_not_called()
        steam.accept_incoming.assert_not_called()
        self.assertEqual([call.args[0] for call in self.client.request.call_args_list], ["/heartbeat"])
        self.assertEqual(protocol.read_json(self.root / "steam-session.json"), {
            "credential": "expired", "expires_at": expires_at, "observed_at": NOW.isoformat(),
            "relationship_check": "unchecked",
        })
        self.assertNotIn("steam_session", self.client.request.call_args.args[1]["ingest"])

        steam = self.steam_session(datetime.now(timezone.utc) + timedelta(hours=1))
        steam.relationships.return_value = steam_friends.SteamRelationships(frozenset(), frozenset())
        self.client.request.return_value = {"participants": [], "next_cursor": None}
        self.cycle(steam_session=steam, collector=collector).tick(NOW + timedelta(minutes=1))
        self.assertTrue(collector.exists())
        self.assertEqual(protocol.read_json(self.root / "steam-session.json")["relationship_check"], "confirmed")

    def test_timeweb_denial_does_not_mark_community_credential_rejected(self):
        self.status()
        collector = self.root / "participants.json"
        steam = self.steam_session(NOW + timedelta(hours=1))
        self.client.request.side_effect = [
            protocol.RequestFailed(401), {},
            {"participants": [], "next_cursor": None}, {},
        ]
        cycle = self.cycle(steam_session=steam, collector=collector)
        cycle.tick(NOW)
        self.assertEqual(protocol.read_json(self.root / "steam-session.json")["relationship_check"], "unchecked")
        steam.relationships.assert_not_called()

        steam.relationships.side_effect = steam_friends.SteamCommunityFailure(403)
        cycle.tick(NOW + timedelta(minutes=2))
        self.assertEqual(protocol.read_json(self.root / "steam-session.json")["relationship_check"], "rejected")
        self.assertFalse(collector.exists())

    def test_task_queue_requires_fresh_confirmed_participants_and_strips_unexpected_fields(self):
        now = datetime.now(timezone.utc)
        collector = self.root / "participants.json"
        queue = self.root / "queue.json"
        first, second = "76561198000000111", "76561198000000222"
        task = {"steam_id64": first, "operation": "history", "match_id": None, "waiting_since": now.isoformat(),
                "locked_at": now.isoformat(), "baseline_match_id": None, "streamer": True,
                "game_mode": "STANDARD", "evidence": "none", "metadata_required": True}
        tasks = {"protocol_version": 1, "schema_version": 1, "generated_at": now.isoformat(),
                 "expires_at": (now + timedelta(minutes=2)).isoformat(),
                 "tasks": [dict(task, raw="private"), task, dict(task, steam_id64=second),
                           dict(task, game_mode="STREET_BRAWL")]}

        def reply(path, payload=None, **kwargs):
            if path == "/participants":
                return {"participants": [{"connection_id": ONE, "steam_id64": first},
                                         {"connection_id": TWO, "steam_id64": second}], "next_cursor": None}
            if path == "/friendship-status":
                return {"collector_connections": [ONE]}
            if path == "/tasks":
                return tasks
            return {"applied": 1}

        self.client.request.side_effect = reply
        steam = self.steam_session(now + timedelta(seconds=100))
        steam.relationships.return_value = steam_friends.SteamRelationships(frozenset({first}), frozenset())
        cycle = self.cycle(steam_session=steam, collector=collector, scheduler_queue=queue)
        cycle.tick(now)
        self.assertEqual(protocol.read_json(collector)["valid_until"], int((now + timedelta(seconds=100)).timestamp()))
        self.assertEqual(protocol.read_json(queue), dict(tasks, tasks=[task, dict(task, game_mode="STREET_BRAWL")]))
        self.assertNotIn(first, self.state.read_text())
        self.assertLess([call.args[0] for call in self.client.request.call_args_list].index("/friendship-status"),
                        [call.args[0] for call in self.client.request.call_args_list].index("/tasks"))

        tasks["tasks"] = [dict(task, operation="metadata", match_id=True)]
        cycle.tick(now + timedelta(minutes=1))
        self.assertFalse(queue.exists())
        self.assertTrue(collector.exists())
        self.assertIn("scheduler_sync_failed", self.client.request.call_args.args[1]["events"])

    def test_scheduler_queue_expiry_and_schema_are_fail_closed(self):
        document = {"protocol_version": 1, "schema_version": 1, "generated_at": NOW.isoformat(),
                    "expires_at": (NOW + timedelta(minutes=2)).isoformat(), "tasks": []}
        self.assertEqual(manager.collector_tasks(document, set(), NOW), document)
        for invalid in (dict(document, schema_version=True), dict(document, expires_at=NOW.isoformat()),
                        dict(document, expires_at=(NOW + timedelta(minutes=10)).isoformat())):
            with self.assertRaises(ValueError):
                manager.collector_tasks(invalid, set(), NOW)

    def test_scheduler_status_is_bounded_and_does_not_export_text(self):
        status = {
            "mode": "shadow", "status": "ready", "observed_at": int(NOW.timestamp()),
            "queued_regular": 1, "queued_streamer": 1, "oldest_wait_seconds": 123,
            "metadata": {"used": 3, "limit": 40, "remaining": 37, "reserve": 8, "raw": "private"},
            "simulated": {"metadata": 1},
            "decisions": [{"operation": "history", "streamer": True, "score": 140,
                           "streamer_bonus": 40, "wait_seconds": 123, "reason": "selected",
                           "steam_id64": "76561198000000999"}],
        }
        clean = protocol.scheduler_snapshot(status)
        self.assertEqual(clean["metadata"]["remaining"], 37)
        self.assertEqual(clean["simulated"]["metadata"], 1)
        self.assertNotIn("private", json.dumps(clean))
        self.assertNotIn("76561198000000999", json.dumps(clean))
        self.assertNotIn("decisions", protocol.scheduler_snapshot(dict(status, decisions=status["decisions"] * 31)))
        self.assertNotIn("decisions", protocol.scheduler_snapshot(dict(status, decisions=[dict(status["decisions"][0], reason="secret")])))

    def test_gc_diagnostics_only_export_bounded_counters(self):
        status = {
            "mode": "active", "status": "auth_unavailable", "observed_at": int(NOW.timestamp()),
            "totals": {"gc_history_received": 2, "gc_history_rows": 8, "gc_timeout": 0,
                       "gc_history_undecodable": -1, "gc_error": True,
                       "gc_history_private": 2**31, "raw": "private"},
        }
        clean = protocol.scheduler_snapshot(status)
        self.assertEqual(clean["status"], "auth_unavailable")
        self.assertEqual(clean["totals"], {"gc_history_received": 2, "gc_history_rows": 8, "gc_timeout": 0})

    def test_publisher_attaches_only_fresh_scheduler_reports_to_manager_heartbeat(self):
        now = datetime.now(timezone.utc)
        file = self.root / "scheduler.json"
        observation = {"mode": "active", "status": "no_tasks", "observed_at": int(now.timestamp()),
                       "queued_streamer": 0, "token": "private"}
        host = {"checked_at": now.isoformat(), "container_status": "running", "gc_logs": "recent"}
        protocol.atomic_json(file, observation)
        with patch.object(publisher.contract_relay_status, "check", side_effect=lambda *args: (dict(host), 0)):
            with patch.object(publisher, "docker_metrics", return_value={}):
                publisher.publish("container", self.snapshot, file)
                self.cycle(heartbeat_only=True).tick(now)
                report = self.client.request.call_args.args[1]["ingest"]
                self.assertEqual(report["scheduler"], {key: value for key, value in observation.items() if key != "token"})
                protocol.atomic_json(file, dict(observation, observed_at=int(now.timestamp()) - 250))
                publisher.publish("container", self.snapshot, file)
                self.assertNotIn("scheduler", protocol.read_json(self.snapshot))
                host["container_started_at"] = (now - timedelta(seconds=30)).isoformat()
                protocol.atomic_json(file, dict(observation, observed_at=int(now.timestamp()) - 60))
                publisher.publish("container", self.snapshot, file)
        self.assertNotIn("scheduler", protocol.read_json(self.snapshot))

    def test_steam_session_rejects_credentials_for_a_different_account_before_request(self):
        cookie = self.root / "steam-login-secure"
        cookie.write_text("76561198000000444%7C%7Cinvalid.invalid.invalid")
        steam = steam_friends.SteamSession("76561198000000555", cookie)
        with patch.object(steam.opener, "open") as request:
            with self.assertRaises(protocol.RequestFailed) as error:
                steam.relationships()
        self.assertEqual(error.exception.status, 401)
        request.assert_not_called()



    def test_community_session_reads_relationships_without_exchanging_login_nonce(self):
        steam = steam_friends.SteamSession("76561198000000444", self.root / "unused")
        document = {"success": 1, "friendslist": {"bincremental": False, "friends": [
            {"ulfriendid": "76561198000000555", "efriendrelationship": 2},
            {"ulfriendid": "76561198000000666", "efriendrelationship": 3},
            {"ulfriendid": "76561198000000777", "efriendrelationship": 4},
        ]}}
        with patch.object(steam, "_community_credential", return_value=("fake.test.token", False)):
            with patch.object(steam_friends, "_json", return_value=document) as request:
                relationships = steam.relationships()
        self.assertEqual(relationships.incoming, {"76561198000000555"})
        self.assertEqual(relationships.friends, {"76561198000000666"})
        request.assert_called_once()
        http_request = request.call_args.args[1]
        self.assertEqual(http_request.full_url, "https://steamcommunity.com/textfilter/ajaxgetfriendslist")
        self.assertIn("steamLoginSecure=", http_request.get_header("Cookie"))

    def test_community_session_rejects_unsuccessful_or_incomplete_snapshots(self):
        steam = steam_friends.SteamSession("76561198000000444", self.root / "unused")
        for document in (
            {"success": 15, "friendslist": {"friends": []}},
            {"success": 1},
            {"success": 1, "friendslist": {"bincremental": True, "friends": []}},
            {"success": 1, "friendslist": {}},
        ):
            with self.subTest(document=document):
                with patch.object(steam, "_community_credential", return_value=("fake.test.token", False)):
                    with patch.object(steam_friends, "_json", return_value=document):
                        with self.assertRaises(protocol.RequestFailed):
                            steam.relationships()

    def test_community_session_accepts_explicit_empty_snapshot(self):
        steam = steam_friends.SteamSession("76561198000000444", self.root / "unused")
        with patch.object(steam, "_community_credential", return_value=("fake.test.token", False)):
            with patch.object(steam_friends, "_json", return_value={"success": 1, "friendslist": {"friends": []}}):
                self.assertEqual(steam.relationships(), steam_friends.SteamRelationships(frozenset(), frozenset()))


if __name__ == "__main__":
    unittest.main()
