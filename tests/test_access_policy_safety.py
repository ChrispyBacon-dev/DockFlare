import copy
import unittest
from unittest.mock import Mock, patch

from app import app as flask_app, config
from app.core import access_manager, cloudflare_api, reconciler, reusable_policies, state_manager, tunnel_manager
from app.core.state_manager import access_groups, managed_rules, state_lock
from app.core.utils import requires_access_application
from app.web import api_v2_routes
from app.web import routes as web_routes


class AccessPolicySafetyTests(unittest.TestCase):
    def setUp(self):
        with state_lock:
            self.groups_before = copy.deepcopy(access_groups)
            self.rules_before = copy.deepcopy(managed_rules)
            access_groups.clear()
            managed_rules.clear()

    def tearDown(self):
        with state_lock:
            access_groups.clear()
            access_groups.update(self.groups_before)
            managed_rules.clear()
            managed_rules.update(self.rules_before)

    def _group(self, *, external=True, policy_id="policy-1", rules=None):
        return {
            "id": "service-token-bypass",
            "display_name": "Service Token Bypass",
            "external_policy": external,
            "cloudflare_policy_id": policy_id,
            "cf_policy_id": policy_id,
            "policies": [{
                "name": "service-token-bypass",
                "decision": "non_identity",
                "include": rules if rules is not None else [{"service_token": {"token_id": "old"}}],
            }],
        }

    def test_external_policy_is_referenced_without_overwriting_new_cloudflare_tokens(self):
        access_groups["service-token-bypass"] = self._group()
        remote = {"id": "policy-1", "include": [
            {"service_token": {"token_id": "old"}},
            {"service_token": {"token_id": "dawarich"}},
        ]}
        with flask_app.app_context(), patch.object(reusable_policies, "get_reusable_policy", return_value=remote), \
                patch.object(reusable_policies, "update_reusable_policy") as update:
            self.assertEqual(reusable_policies.sync_access_group_to_reusable_policy("service-token-bypass"), "policy-1")
            update.assert_not_called()

    def test_external_policy_lookup_failure_cannot_fall_back_to_inline_rules(self):
        access_groups["service-token-bypass"] = self._group()
        with patch.object(reusable_policies, "get_reusable_policy", return_value=None), \
                patch.object(reusable_policies, "update_reusable_policy") as update:
            with self.assertRaises(access_manager.AccessPolicyResolutionError):
                access_manager.resolve_access_group_policies(["service-token-bypass"], True)
            update.assert_not_called()

    def test_import_refreshes_external_group_by_id_even_after_remote_rename(self):
        access_groups["service-token-bypass"] = self._group()
        remote = {"id": "policy-1", "name": "Renamed in Cloudflare", "decision": "non_identity",
                  "include": [{"service_token": {"token_id": "old"}},
                              {"service_token": {"token_id": "dawarich"}}]}
        with patch.object(reusable_policies, "list_reusable_policies", return_value=[remote]), \
                patch.object(state_manager, "save_state", return_value=True) as save:
            result = reusable_policies.import_cloudflare_reusable_policies(sync_all=False)
        self.assertEqual(result["updated"], 1)
        self.assertIn("service-token-bypass", access_groups)
        self.assertEqual(access_groups["service-token-bypass"]["policies"][0]["include"], remote["include"])
        self.assertTrue(access_groups["service-token-bypass"]["external_policy"])
        save.assert_called_once()

    def test_new_prefixed_import_is_not_assumed_to_be_owned(self):
        remote = {"id": "policy-2", "name": "DockFlare-AccessGroup-imported", "decision": "allow",
                  "include": [{"everyone": {}}]}
        with patch.object(reusable_policies, "list_reusable_policies", return_value=[remote]), \
                patch.object(state_manager, "save_state", return_value=True):
            reusable_policies.import_cloudflare_reusable_policies(sync_all=False)
        self.assertTrue(access_groups["imported"]["external_policy"])

    def test_missing_group_cannot_be_silently_dropped_from_multiple_groups(self):
        access_groups["service-token-bypass"] = self._group()
        with self.assertRaisesRegex(access_manager.AccessPolicyResolutionError, "missing"):
            access_manager.resolve_access_group_policies(["service-token-bypass", "missing"], False)

    def test_external_group_cannot_be_copied_into_inline_app(self):
        access_groups["service-token-bypass"] = self._group()
        with self.assertRaisesRegex(access_manager.AccessPolicyResolutionError, "reusable"):
            access_manager.resolve_access_group_policies(["service-token-bypass"], False)

    def test_failed_resolution_preserves_existing_access_app(self):
        access_groups["service-token-bypass"] = self._group()
        managed_rules["app.example.com|/api"] = {
            "hostname": "app.example.com", "path": "/api", "access_app_id": "app-1",
            "access_policy_type": "group", "access_group_id": ["service-token-bypass"],
        }
        with patch.object(config, "USE_REUSABLE_POLICIES", True), \
                patch.object(reusable_policies, "get_reusable_policy", return_value=None), \
                patch.object(access_manager, "delete_cloudflare_access_application") as delete:
            changed = access_manager.handle_access_policy_from_labels(
                "app.example.com|/api", {"hostname": "app.example.com", "path": "/api",
                                          "access_group": ["service-token-bypass"]}
            )
        self.assertFalse(changed)
        self.assertEqual(managed_rules["app.example.com|/api"]["access_app_id"], "app-1")
        delete.assert_not_called()

    def test_external_policy_cannot_be_deleted_by_group_helper(self):
        access_groups["service-token-bypass"] = self._group()
        with patch.object(reusable_policies, "delete_reusable_policy") as delete:
            self.assertFalse(reusable_policies.delete_access_group_and_policy("service-token-bypass"))
            delete.assert_not_called()

    def test_external_group_edit_route_preserves_metadata_and_rules(self):
        access_groups["service-token-bypass"] = self._group()
        original = copy.deepcopy(access_groups["service-token-bypass"])
        with flask_app.test_request_context("/ui/access-groups/edit/service-token-bypass", method="POST",
                                            data={"display_name": "Changed", "emails": "a@example.com"}):
            response = web_routes.edit_access_group("service-token-bypass")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(access_groups["service-token-bypass"], original)

    def test_reconciliation_failure_clears_busy_flag(self):
        with patch.object(reconciler, "_run_reconciliation_logic", side_effect=RuntimeError("boom")):
            flask_app.reconciliation_info = {"in_progress": True}
            reconciler._run_reconciliation_guarded()
        self.assertFalse(flask_app.reconciliation_info["in_progress"])

    def test_cloudflare_api_logs_redact_service_token_secret(self):
        response = Mock(status_code=200, content=b"response")
        response.json.return_value = {"success": True, "result": {
            "id": "token-1", "client_secret": "do-not-log-response-secret"
        }}
        with patch.object(cloudflare_api.requests, "request", return_value=response), \
                self.assertLogs(level="DEBUG") as captured:
            result = cloudflare_api.cf_api_request(
                "POST", "/accounts/account-1/access/service_tokens",
                json_data={"name": "test", "client_secret": "do-not-log-request-secret"},
            )
        self.assertEqual(result["result"]["client_secret"], "do-not-log-response-secret")
        logs = "\n".join(captured.output)
        self.assertNotIn("do-not-log-request-secret", logs)
        self.assertNotIn("do-not-log-response-secret", logs)

    def test_protected_ingress_waits_for_access_application(self):
        rule = {
            "hostname": "app.example.com", "path": "/api", "service": "http://app:3000",
            "status": "active", "tunnel_id": "tunnel-1", "access_policy_required": True,
            "access_app_id": None,
        }
        self.assertTrue(requires_access_application({"access_group": ["service-token-bypass"]}))
        self.assertFalse(requires_access_application({"access_policy_type": "default_tld"}))
        managed_rules["app.example.com|/api"] = rule
        self.assertFalse(tunnel_manager.is_rule_ingress_eligible(rule))
        self.assertEqual(
            tunnel_manager._build_ingress_entries_for_tunnel("tunnel-1", "tunnel-1"),
            [{"service": "http_status:404"}],
        )
        rule["access_app_id"] = "app-1"
        self.assertTrue(tunnel_manager.is_rule_ingress_eligible(rule))
        self.assertEqual(len(tunnel_manager._build_ingress_entries_for_tunnel("tunnel-1", "tunnel-1")), 2)

    def test_manual_api_passes_resolved_policy_to_access_app(self):
        access_groups["service-token-bypass"] = self._group()
        remote = {"id": "policy-1", "include": [{"service_token": {"token_id": "new"}}]}
        with flask_app.test_request_context(
            "/api/v2/rules/manual", method="POST",
            json={"hostname": "app.example.com", "service": "http://app:3000",
                  "tunnel_id": "tunnel-1", "access_group_ids": ["service-token-bypass"]},
        ), patch.object(api_v2_routes, "docker_client", object()), \
                patch.object(api_v2_routes, "_check_manual_rule_rate_limit", return_value=True), \
                patch.object(api_v2_routes, "resolve_account_zone", return_value={"id": "zone-1", "name": "example.com"}), \
                patch.object(api_v2_routes, "get_all_account_cloudflare_tunnels", return_value=[{"id": "tunnel-1", "name": "Test"}]), \
                patch.object(api_v2_routes, "get_effective_tunnel_id", return_value="tunnel-1"), \
                patch.object(api_v2_routes, "create_cloudflare_dns_record", return_value="dns-1"), \
                patch.object(api_v2_routes, "update_cloudflare_config", return_value=True), \
                patch.object(api_v2_routes, "save_state"), \
                patch.object(api_v2_routes, "publish_state_event"), \
                patch.object(api_v2_routes.notification_manager, "emit"), \
                patch.object(reusable_policies, "get_reusable_policy", return_value=remote), \
                patch.object(access_manager, "create_cloudflare_access_application", return_value={"id": "app-1"}) as create:
            response, status = api_v2_routes.create_manual_rule_api()

        self.assertEqual(status, 201)
        self.assertEqual(response.json["rule_key"], "app.example.com|")
        self.assertEqual(create.call_args.args[5], ["policy-1"])
        self.assertTrue(create.call_args.kwargs["use_reusable"])
        self.assertEqual(managed_rules["app.example.com|"]["access_app_id"], "app-1")

    def test_ui_policy_override_tracks_access_requirement(self):
        managed_rules["app.example.com|"] = {
            "hostname": "app.example.com", "path": None, "status": "active",
            "service": "http://app:3000", "source": "docker", "access_app_id": None,
        }
        with flask_app.test_request_context(
            "/api/v2/rules/app.example.com|/access-policy", method="PUT",
            json={"access_policy_type": "bypass"},
        ), patch.object(api_v2_routes, "docker_client", object()), \
                patch.object(api_v2_routes, "save_state"), \
                patch.object(api_v2_routes, "create_cloudflare_access_application", return_value={"id": "app-1"}), \
                patch.object(api_v2_routes, "find_cloudflare_access_application_by_domain", return_value=None):
            response, status = api_v2_routes.update_rule_access_policy("app.example.com|")
        self.assertEqual(status, 200)
        self.assertEqual(response.json["status"], "success")
        self.assertTrue(managed_rules["app.example.com|"]["access_policy_required"])


if __name__ == "__main__":
    unittest.main()
