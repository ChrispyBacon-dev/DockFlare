# DockFlare: Automates Cloudflare Tunnel ingress from Docker labels.
# Copyright (C) 2025 ChrispyBacon-Dev <https://github.com/ChrispyBacon-dev/DockFlare>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# dockflare/app/core/docker_handler.py
import logging
import time
import requests
import copy 
import re
import threading
from docker.errors import NotFound, APIError
from flask import current_app

from app import config, docker_client, cloudflared_agent_state, tunnel_state, publish_state_event

from app.core.state_manager import (
    find_container_rule,
    managed_rules,
    mark_rule_tunnel_sync_pending,
    restore_rule_lifecycle,
    save_state,
    state_lock,
)
from app.core.tunnel_manager import update_cloudflare_config
from app.core.cloudflare_api import create_cloudflare_dns_record, get_account_zone_inventory, resolve_account_zone
from app.core.zone_resolver import ZoneResolutionError, normalize_dns_name
from app.core.access_manager import handle_access_policy_from_labels
from app.core.utils import get_rule_key, get_source_rule_key, get_label, normalize_access_group_value, requires_access_application
from app.core import notification_manager

def is_valid_hostname(hostname):
    try:
        normalize_dns_name(hostname)
        return True
    except ZoneResolutionError:
        return False

def is_valid_service(service_str):
    if not service_str or not isinstance(service_str, str):
        return False

    service_str = service_str.strip()
    
    if service_str == "bastion":
        return True
    
    host_ip_pattern = r"([a-zA-Z0-9_](?:[a-zA-Z0-9\-_]{0,61}[a-zA-Z0-9_])?(?:\.[a-zA-Z0-9_](?:[a-zA-Z0-9\-_]{0,61}[a-zA-Z0-9_])?)*|[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|\[[0-9a-fA-F:]+\])"
    port_pattern = r"[0-9]{1,5}"

    http_https_pattern = rf"^(?:https?)://{host_ip_pattern}(?::{port_pattern})?$"
    tcp_pattern = rf"^(?:tcp)://{host_ip_pattern}:{port_pattern}$"
    ssh_pattern = rf"^(?:ssh)://{host_ip_pattern}:{port_pattern}$"
    rdp_pattern = rf"^(?:rdp)://{host_ip_pattern}:{port_pattern}$"
    http_status_pattern = r"^http_status:([1-5][0-9]{2})$"

    if re.fullmatch(http_https_pattern, service_str):
        return True
    if re.fullmatch(tcp_pattern, service_str):
        return True
    if re.fullmatch(ssh_pattern, service_str):
        return True
    if re.fullmatch(rdp_pattern, service_str):
        return True
    if re.fullmatch(http_status_pattern, service_str):
        return True
        
    logging.warning(f"Invalid service string format: '{service_str}' does not match supported patterns (HTTP, HTTPS, TCP, SSH, RDP, HTTP_STATUS, Bastion).")
    return False

def process_container_start(container_obj):
    from app import app
    with app.app_context():
        if not container_obj:
            return

        container_id_val = None
        container_name_val = "UnknownContainer"
        activated_resources = []
        restored_resources = []
        
        try:
            container_id_val = container_obj.id
            container_obj.reload() # Reload to get fresh labels
            container_name_val = container_obj.name
            logging.info(f"DOCKER_HANDLER_PROCESS_START: Processing container {container_name_val} ({container_id_val[:12]})")
            labels = container_obj.labels
            is_enabled = get_label(labels, "enable", "false").lower() in ["true", "1", "t", "yes"]
            if not is_enabled:
                logging.debug(f"DOCKER_HANDLER: Ignoring start: {container_name_val} ({container_id_val[:12]}): 'enable' label not true.")
                return

            hostnames_to_process = []

            default_path_label = get_label(labels, "path")
            default_originsrvname_label = get_label(labels, "originsrvname")
            default_http_host_header_label = get_label(labels, "httpHostHeader")

            default_access_groups = get_label(labels, "access.groups")
            default_access_group = get_label(labels, "access.group") if not default_access_groups else None
            default_access_policy_type_label = get_label(labels, "access.policy")

            if default_access_policy_type_label == "bypass" and not default_access_group and not default_access_groups:
                logging.info(f"DOCKER_HANDLER: Legacy label 'dockflare.access.policy=bypass' detected for {container_name_val}. Migrating to 'dockflare.access.group=public-default-bypass'.")
                default_access_group = ["public-default-bypass"]
                default_access_policy_type_label = None
            elif default_access_group and not default_access_groups:
                if isinstance(default_access_group, str) and default_access_group == "bypass":
                    logging.info(f"DOCKER_HANDLER: Legacy group 'bypass' detected for {container_name_val}. Migrating to 'public-default-bypass'.")
                    default_access_group = "public-default-bypass"
                elif isinstance(default_access_group, list) and "bypass" in default_access_group:
                    logging.info(f"DOCKER_HANDLER: Legacy group 'bypass' detected in list for {container_name_val}. Migrating to 'public-default-bypass'.")
                    default_access_group = ["public-default-bypass" if g == "bypass" else g for g in default_access_group]
            elif default_access_policy_type_label == "authenticate" and not default_access_group and not default_access_groups:
                from app.core.cloudflare_api import get_cloudflare_account_email
                account_email = get_cloudflare_account_email()
                if account_email:
                    logging.info(f"DOCKER_HANDLER: Legacy label 'dockflare.access.policy=authenticate' detected for {container_name_val}. Migrating to 'dockflare.access.group=authenticated-default' (restricted to {account_email}).")
                    default_access_group = ["authenticated-default"]
                    default_access_policy_type_label = None
                else:
                    logging.warning(f"DOCKER_HANDLER: Cannot migrate 'dockflare.access.policy=authenticate' for {container_name_val}. Cloudflare account email not available. Skipping access policy creation. Use 'dockflare.access.group=<group>' instead.")
                    # Keep the requested policy so ingress stays blocked until it can be applied.

            if default_access_groups:
                default_access_group = [gid.strip() for gid in default_access_groups.split(',')]
            elif default_access_group:
                default_access_group = [default_access_group.strip()] if isinstance(default_access_group, str) else default_access_group
            default_access_app_name_label = get_label(labels, "access.name")
            default_access_session_duration_label = get_label(labels, "access.session_duration", "24h")
            default_access_app_launcher_visible_label = get_label(labels, "access.app_launcher_visible", "false").lower() in ["true", "1", "t", "yes"]
            default_access_allowed_idps_label_str = get_label(labels, "access.allowed_idps")
            default_access_auto_redirect_label = get_label(labels, "access.auto_redirect_to_identity", "false").lower() in ["true", "1", "t", "yes"]
            default_access_custom_rules_label_str = get_label(labels, "access.custom_rules")

            hostname_label = get_label(labels, "hostname")
            service_label = get_label(labels, "service")
            zone_name_label = get_label(labels, "zonename")
            no_tls_verify_label = get_label(labels, "no_tls_verify", "false").lower() in ["true", "1", "t", "yes"]
            http2_origin_label = get_label(labels, "http2_origin", "false").lower() in ["true", "1", "t", "yes"]
            disable_chunked_encoding_label = get_label(labels, "disable_chunked_encoding", "false").lower() in ["true", "1", "t", "yes"]
            match_sni_to_host_label = get_label(labels, "match_sni_to_host", "false").lower() in ["true", "1", "t", "yes"]

            if hostname_label and service_label:
                if is_valid_hostname(hostname_label) and is_valid_service(service_label):
                    hostnames_to_process.append({
                        "hostname": hostname_label, "service": service_label, "zone_name": zone_name_label,
                        "path": default_path_label,
                        "no_tls_verify": no_tls_verify_label,
                        "origin_server_name": default_originsrvname_label.strip() if default_originsrvname_label else None,
                        "http_host_header": default_http_host_header_label.strip() if default_http_host_header_label else None,
                        "http2_origin": http2_origin_label,
                        "disable_chunked_encoding": disable_chunked_encoding_label,
                        "match_sni_to_host": match_sni_to_host_label,
                        "access_group": default_access_group,
                        "access_policy_type": default_access_policy_type_label,
                        "access_app_name": default_access_app_name_label,
                        "access_session_duration": default_access_session_duration_label,
                        "access_app_launcher_visible": default_access_app_launcher_visible_label,
                        "access_allowed_idps_str": default_access_allowed_idps_label_str,
                        "access_auto_redirect": default_access_auto_redirect_label,
                        "access_custom_rules_str": default_access_custom_rules_label_str
                    })

            index = 0
            while True:
                hostname_indexed = get_label(labels, f"{index}.hostname")
                if not hostname_indexed:
                    break

                service_indexed = get_label(labels, f"{index}.service", service_label)
                if not service_indexed:
                    logging.warning(f"DOCKER_HANDLER: Indexed hostname {hostname_indexed} for {container_name_val} missing service, skipping index {index}.")
                    index += 1
                    continue

                path_indexed = get_label(labels, f"{index}.path", default_path_label)
                zone_name_indexed = get_label(labels, f"{index}.zonename", zone_name_label)
                no_tls_verify_indexed_val = get_label(labels, f"{index}.no_tls_verify", str(no_tls_verify_label).lower())
                no_tls_verify_indexed = no_tls_verify_indexed_val.lower() in ["true", "1", "t", "yes"]
                originsrvname_indexed_val = get_label(labels, f"{index}.originsrvname", default_originsrvname_label)
                http_host_header_indexed_val = get_label(labels, f"{index}.httpHostHeader", default_http_host_header_label)
                http2_origin_indexed_val = get_label(labels, f"{index}.http2_origin", str(http2_origin_label).lower())
                http2_origin_indexed = http2_origin_indexed_val.lower() in ["true", "1", "t", "yes"]
                disable_chunked_encoding_indexed_val = get_label(labels, f"{index}.disable_chunked_encoding", str(disable_chunked_encoding_label).lower())
                disable_chunked_encoding_indexed = disable_chunked_encoding_indexed_val.lower() in ["true", "1", "t", "yes"]
                match_sni_to_host_indexed_val = get_label(labels, f"{index}.match_sni_to_host", str(match_sni_to_host_label).lower())
                match_sni_to_host_indexed = match_sni_to_host_indexed_val.lower() in ["true", "1", "t", "yes"]

                access_groups_indexed = get_label(labels, f"{index}.access.groups")
                raw_access_group_indexed = get_label(labels, f"{index}.access.group") if not access_groups_indexed else None
                access_policy_type_indexed = get_label(labels, f"{index}.access.policy", default_access_policy_type_label)

                if access_policy_type_indexed == "bypass" and not raw_access_group_indexed and not access_groups_indexed:
                    logging.info(f"DOCKER_HANDLER: Legacy label 'dockflare.{index}.access.policy=bypass' detected for {container_name_val}. Migrating to 'dockflare.{index}.access.group=public-default-bypass'.")
                    access_group_indexed = ["public-default-bypass"]
                    access_policy_type_indexed = None
                elif access_policy_type_indexed == "authenticate" and not raw_access_group_indexed and not access_groups_indexed:
                    from app.core.cloudflare_api import get_cloudflare_account_email
                    account_email = get_cloudflare_account_email()
                    if account_email:
                        logging.info(f"DOCKER_HANDLER: Legacy label 'dockflare.{index}.access.policy=authenticate' detected for {container_name_val}. Migrating to 'dockflare.{index}.access.group=authenticated-default' (restricted to {account_email}).")
                        access_group_indexed = ["authenticated-default"]
                        access_policy_type_indexed = None
                    else:
                        logging.warning(f"DOCKER_HANDLER: Cannot migrate 'dockflare.{index}.access.policy=authenticate' for {container_name_val}. Cloudflare account email not available. Skipping access policy creation. Use 'dockflare.{index}.access.group=<group>' instead.")
                        # Keep the requested policy so ingress stays blocked until it can be applied.
                        access_group_indexed = None
                else:
                    if access_groups_indexed:
                        parsed_groups = [gid.strip() for gid in access_groups_indexed.split(',') if gid and gid.strip()]
                    else:
                        parsed_groups = normalize_access_group_value(raw_access_group_indexed)
                    if not parsed_groups:
                        parsed_groups = list(default_access_group) if isinstance(default_access_group, list) else default_access_group
                    if parsed_groups and any(g == "bypass" for g in parsed_groups):
                        logging.info(f"DOCKER_HANDLER: Legacy group 'bypass' detected in index {index} for {container_name_val}. Migrating to 'public-default-bypass'.")
                        parsed_groups = ["public-default-bypass" if g == "bypass" else g for g in parsed_groups]
                    access_group_indexed = parsed_groups

                if access_group_indexed and not isinstance(access_group_indexed, list):
                    access_group_indexed = normalize_access_group_value(access_group_indexed)
                access_app_name_indexed = get_label(labels, f"{index}.access.name", default_access_app_name_label)
                access_session_duration_indexed = get_label(labels, f"{index}.access.session_duration", default_access_session_duration_label)
                acc_launcher_val_idx = get_label(labels, f"{index}.access.app_launcher_visible", str(default_access_app_launcher_visible_label).lower())
                access_app_launcher_visible_indexed = acc_launcher_val_idx.lower() in ["true", "1", "t", "yes"]
                access_allowed_idps_indexed_str = get_label(labels, f"{index}.access.allowed_idps", default_access_allowed_idps_label_str)
                acc_redirect_val_idx = get_label(labels, f"{index}.access.auto_redirect_to_identity", str(default_access_auto_redirect_label).lower())
                access_auto_redirect_indexed = acc_redirect_val_idx.lower() in ["true", "1", "t", "yes"]
                access_custom_rules_indexed_str = get_label(labels, f"{index}.access.custom_rules", default_access_custom_rules_label_str)

                if is_valid_hostname(hostname_indexed) and is_valid_service(service_indexed):
                    hostnames_to_process.append({
                        "hostname": hostname_indexed, "service": service_indexed, "zone_name": zone_name_indexed,
                        "path": path_indexed,
                        "no_tls_verify": no_tls_verify_indexed,
                        "origin_server_name": originsrvname_indexed_val.strip() if originsrvname_indexed_val else None,
                        "http_host_header": http_host_header_indexed_val.strip() if http_host_header_indexed_val else None,
                        "http2_origin": http2_origin_indexed,
                        "disable_chunked_encoding": disable_chunked_encoding_indexed,
                        "match_sni_to_host": match_sni_to_host_indexed,
                        "access_group": access_group_indexed,
                        "access_policy_type": access_policy_type_indexed,
                        "access_app_name": access_app_name_indexed,
                        "access_session_duration": access_session_duration_indexed,
                        "access_app_launcher_visible": access_app_launcher_visible_indexed,
                        "access_allowed_idps_str": access_allowed_idps_indexed_str,
                        "access_auto_redirect": access_auto_redirect_indexed,
                        "access_custom_rules_str": access_custom_rules_indexed_str
                    })
                index += 1
            if not hostnames_to_process:
                logging.warning(f"DOCKER_HANDLER: No valid hostname configs for {container_name_val} ({container_id_val[:12]}).")
                return

            logging.info(f"DOCKER_HANDLER: Found {len(hostnames_to_process)} hostname configurations for container {container_name_val}")
            
            state_changed_locally_for_this_container = False
            needs_tunnel_config_update_for_this_container = False
            policy_jobs_map = {}
            dns_targets = {}
            master_tunnel_id = tunnel_state.get("id") if not config.USE_EXTERNAL_CLOUDFLARED else config.EXTERNAL_TUNNEL_ID
            master_tunnel_name = tunnel_state.get("name")
            zone_inventory = None

            if not master_tunnel_name or master_tunnel_name == "dockflare-tunnel":
                from app.core.cloudflare_api import get_tunnel_name_by_id
                if master_tunnel_id:
                    api_tunnel_name = get_tunnel_name_by_id(master_tunnel_id)
                    if api_tunnel_name:
                        master_tunnel_name = api_tunnel_name
                        tunnel_state["name"] = api_tunnel_name

            for config_item in hostnames_to_process:
                hostname = config_item["hostname"]
                service = config_item["service"]
                path_from_item = config_item.get("path")
                rule_key = get_rule_key(hostname, path_from_item)
                source_rule_key = get_source_rule_key(hostname, path_from_item)

                with state_lock:
                    matched_key, matched_rule = find_container_rule(source_rule_key, "docker")
                    if matched_rule and matched_rule.get("rule_ui_override", False):
                        changed, reactivated = restore_rule_lifecycle(matched_rule, container_id_val)
                        if matched_rule.get("source_rule_key") is None and matched_key == rule_key:
                            matched_rule["source_rule_key"] = source_rule_key
                            matched_rule["lifecycle_generation"] = int(matched_rule.get("lifecycle_generation") or 0) + 1
                            changed = True
                        if reactivated:
                            mark_rule_tunnel_sync_pending(matched_rule)
                            needs_tunnel_config_update_for_this_container = True
                            restored_resources.append({
                                "key": matched_key,
                                "hostname": matched_rule.get("hostname"),
                                "path": matched_rule.get("path"),
                                "source": "docker",
                            })
                        state_changed_locally_for_this_container |= changed
                        if matched_rule.get("hostname") and matched_rule.get("zone_id"):
                            dns_targets[matched_rule["hostname"]] = {"zone_id": matched_rule["zone_id"]}
                        outcome = "lifecycle restored" if reactivated else "container association refreshed"
                        logging.info(
                            "UI-overridden rule %s: %s for container %s; UI configuration preserved.",
                            matched_key,
                            outcome,
                            container_id_val[:12],
                        )
                        continue
                
                zone_name_from_item = config_item["zone_name"]
                no_tls_verify_from_item = config_item["no_tls_verify"]
                origin_server_name_from_item = config_item.get("origin_server_name")
                http_host_header_from_item = config_item.get("http_host_header")
                http2_origin_from_item = config_item.get("http2_origin", False)
                disable_chunked_encoding_from_item = config_item.get("disable_chunked_encoding", False)
                match_sni_to_host_from_item = config_item.get("match_sni_to_host", False)

                if zone_inventory is None:
                    zone_inventory = get_account_zone_inventory()
                try:
                    selected_zone = resolve_account_zone(
                        hostname,
                        explicit_zone_name=zone_name_from_item or None,
                        zones=zone_inventory["zones"],
                        inventory_status=zone_inventory["status"],
                        allow_unverified_default=True,
                    )
                except ZoneResolutionError as exc:
                    logging.error(f"DOCKER_HANDLER: Zone resolution failed for {rule_key} ({exc.code}). Skipping rule.")
                    notification_manager.emit(
                        "cloudflare.dns_failure",
                        rule_key,
                        {"hostname": hostname, "path": path_from_item, "operation": "zone resolution", "source": "docker"},
                    )
                    continue
                target_zone_id = selected_zone["id"]
                config_item["zone_name"] = selected_zone.get("name")
                config_item["zone_resolution_source"] = selected_zone.get("source")
                
                logging.debug(f"DOCKER_HANDLER_LOOP_ITEM: For rule_key: {rule_key}. Before lock.")
                with state_lock:
                    existing_rule = managed_rules.get(rule_key)
                    
                    if existing_rule and existing_rule.get("source") == "manual":
                        logging.info(f"DOCKER_HANDLER: Rule {rule_key} is manual, skipping for {container_name_val}.")
                        continue
                    if existing_rule and existing_rule.get("source", "docker") != "docker":
                        logging.warning("DOCKER_HANDLER: Rule %s belongs to another source; observation ignored.", rule_key)
                        continue

                    if existing_rule and existing_rule.get("rule_ui_override", False):
                        logging.info(f"DOCKER_HANDLER: Rule {rule_key} is UI-overridden, skipping Docker updates for {container_name_val}.")
                        continue

                    original_existing_rule_for_comparison = copy.deepcopy(existing_rule) if existing_rule else None
                    
                    if existing_rule:
                        if existing_rule.get("source_rule_key") is None:
                            existing_rule["source_rule_key"] = source_rule_key
                            existing_rule["lifecycle_generation"] = int(existing_rule.get("lifecycle_generation") or 0) + 1
                        logging.debug(f"DOCKER_HANDLER_UPD_RULE_PRE: Updating rule for {rule_key}. Current: {existing_rule}")

                        rule_data_changed = False
                        if existing_rule.get("service") != service:
                            existing_rule["service"] = service
                            rule_data_changed = True
                        if existing_rule.get("path") != path_from_item:
                            existing_rule["path"] = path_from_item
                            rule_data_changed = True
                        if existing_rule.get("container_id") != container_id_val:
                            existing_rule["container_id"] = container_id_val
                            rule_data_changed = True
                        if existing_rule.get("zone_id") != target_zone_id:
                            existing_rule["zone_id"] = target_zone_id
                            rule_data_changed = True
                        if existing_rule.get("zone_name") != config_item.get("zone_name"):
                            existing_rule["zone_name"] = config_item.get("zone_name")
                            rule_data_changed = True
                        if existing_rule.get("zone_resolution_source") != config_item.get("zone_resolution_source"):
                            existing_rule["zone_resolution_source"] = config_item.get("zone_resolution_source")
                            rule_data_changed = True
                        if existing_rule.get("no_tls_verify") != no_tls_verify_from_item:
                            existing_rule["no_tls_verify"] = no_tls_verify_from_item
                            rule_data_changed = True
                        if existing_rule.get("origin_server_name") != origin_server_name_from_item:
                            existing_rule["origin_server_name"] = origin_server_name_from_item
                            rule_data_changed = True
                        if existing_rule.get("http_host_header") != http_host_header_from_item:
                            existing_rule["http_host_header"] = http_host_header_from_item
                            rule_data_changed = True
                        if existing_rule.get("http2_origin") != http2_origin_from_item:
                            existing_rule["http2_origin"] = http2_origin_from_item
                            rule_data_changed = True
                        if existing_rule.get("disable_chunked_encoding") != disable_chunked_encoding_from_item:
                            existing_rule["disable_chunked_encoding"] = disable_chunked_encoding_from_item
                            rule_data_changed = True
                        if existing_rule.get("match_sni_to_host") != match_sni_to_host_from_item:
                            existing_rule["match_sni_to_host"] = match_sni_to_host_from_item
                            rule_data_changed = True

                        existing_rule["source"] = "docker"
                        if not existing_rule.get("access_policy_ui_override", False):
                            required = requires_access_application(config_item)
                            if bool(existing_rule.get("access_policy_required")) != required:
                                existing_rule["access_policy_required"] = required
                                rule_data_changed = True
                        if master_tunnel_id and existing_rule.get("tunnel_id") != master_tunnel_id:
                            existing_rule["tunnel_id"] = master_tunnel_id
                            rule_data_changed = True
                        if master_tunnel_name and existing_rule.get("tunnel_name") != master_tunnel_name:
                            existing_rule["tunnel_name"] = master_tunnel_name
                            rule_data_changed = True

                        if existing_rule.get("status") == "pending_deletion":
                            existing_rule["status"] = "active"
                            existing_rule["delete_at"] = None
                            rule_data_changed = True
                            restored_resources.append({
                                "key": rule_key,
                                "hostname": hostname,
                                "path": path_from_item,
                                "source": "docker",
                            })

                        tunnel_fields = (
                            "hostname", "path", "service", "zone_id", "no_tls_verify",
                            "origin_server_name", "http_host_header", "http2_origin",
                            "disable_chunked_encoding", "match_sni_to_host", "tunnel_id", "access_policy_required",
                        )
                        requires_tunnel_update = (
                            original_existing_rule_for_comparison.get("status") != existing_rule.get("status")
                            or any(original_existing_rule_for_comparison.get(field) != existing_rule.get(field) for field in tunnel_fields)
                        )
                        if requires_tunnel_update:
                            mark_rule_tunnel_sync_pending(existing_rule)
                            needs_tunnel_config_update_for_this_container = True

                        if original_existing_rule_for_comparison != existing_rule:
                            state_changed_locally_for_this_container = True
                        logging.debug(f"DOCKER_HANDLER_UPD_RULE_POST: For {rule_key}. Rule: {existing_rule}. state_changed: {state_changed_locally_for_this_container}, tunnel_update: {needs_tunnel_config_update_for_this_container}")

                    else:
                        logging.debug(f"DOCKER_HANDLER_NEW_RULE_PRE: Adding NEW rule for {rule_key}.")
                        managed_rules[rule_key] = {
                            "hostname": hostname,
                            "path": path_from_item,
                            "service": service,
                            "container_id": container_id_val,
                            "status": "active",
                            "delete_at": None,
                            "zone_id": target_zone_id,
                            "zone_name": config_item.get("zone_name"),
                            "zone_resolution_source": config_item.get("zone_resolution_source"),
                            "no_tls_verify": no_tls_verify_from_item,
                            "origin_server_name": origin_server_name_from_item,
                            "http_host_header": http_host_header_from_item,
                            "http2_origin": http2_origin_from_item,
                            "disable_chunked_encoding": disable_chunked_encoding_from_item,
                            "match_sni_to_host": match_sni_to_host_from_item,
                            "access_app_id": None,
                            "access_policy_required": requires_access_application(config_item),
                            "access_policy_type": None,
                            "access_app_config_hash": None,
                            "access_policy_ui_override": False,
                            "rule_ui_override": False,
                            "source": "docker",
                            "access_group_id": None,
                            "tunnel_id": master_tunnel_id,
                            "tunnel_name": master_tunnel_name,
                            "source_rule_key": source_rule_key,
                            "tunnel_sync_pending": True,
                            "tunnel_sync_last_attempt_at": None,
                            "tunnel_sync_attempts": 0,
                            "lifecycle_generation": 0,
                        }
                        existing_rule = managed_rules[rule_key]
                        state_changed_locally_for_this_container = True
                        needs_tunnel_config_update_for_this_container = True
                        activated_resources.append({
                            "key": rule_key,
                            "hostname": hostname,
                            "path": path_from_item,
                            "source": "docker",
                        })
                        logging.debug(f"DOCKER_HANDLER_NEW_RULE_POST: Added {rule_key}. Rule: {existing_rule}")

                    dns_targets[hostname] = {
                        "zone_id": target_zone_id,
                        "zone_name": config_item.get("zone_name")
                    }

                    if existing_rule.get("access_policy_ui_override", False):
                        logging.info(f"DOCKER_HANDLER: Access policy for {rule_key} is UI-managed. Skipping.")
                    else:
                        policy_jobs_map[rule_key] = copy.deepcopy(config_item)
                
            policy_jobs = list(policy_jobs_map.items())

            policy_state_changed = False
            for rule_key, policy_payload in policy_jobs:
                try:
                    if handle_access_policy_from_labels(rule_key, copy.deepcopy(policy_payload)):
                        policy_state_changed = True
                except Exception:
                    notification_manager.emit(
                        "cloudflare.access_failure",
                        rule_key,
                        {
                            "hostname": policy_payload.get("hostname"),
                            "path": policy_payload.get("path"),
                            "operation": "apply policy",
                            "source": "docker",
                        },
                    )
                    raise

            if policy_state_changed:
                state_changed_locally_for_this_container = True
                needs_tunnel_config_update_for_this_container = True

            logging.info(f"DOCKER_HANDLER_END_CONTAINER_LOOP: For {container_name_val}. state_changed={state_changed_locally_for_this_container}, tunnel_update={needs_tunnel_config_update_for_this_container}.")

            if state_changed_locally_for_this_container:
                save_state()
                publish_state_event('snapshot_refresh')

            if needs_tunnel_config_update_for_this_container:
                logging.info(f"DOCKER_HANDLER: Triggering tunnel config update for {container_name_val}.")
                if update_cloudflare_config():
                    remote_success = True
                    sync_state_changed = False
                    with state_lock:
                        for rule in managed_rules.values():
                            if rule.get("source") == "docker" and rule.get("tunnel_sync_pending"):
                                rule["tunnel_sync_pending"] = False
                                rule["tunnel_sync_last_attempt_at"] = None
                                rule["tunnel_sync_attempts"] = 0
                                rule["lifecycle_generation"] = int(rule.get("lifecycle_generation") or 0) + 1
                                sync_state_changed = True
                    if sync_state_changed:
                        save_state()
                    logging.info(f"DOCKER_HANDLER: Tunnel config update successful for {container_name_val}.")
                    effective_tunnel_id = tunnel_state.get("id") if not config.USE_EXTERNAL_CLOUDFLARED else config.EXTERNAL_TUNNEL_ID
                    if effective_tunnel_id:
                        for hostname_dns, dns_details in dns_targets.items():
                            target_zone_id_for_dns_item = dns_details.get("zone_id")
                            if target_zone_id_for_dns_item and not hostname_dns.startswith('*.'):
                                try:
                                    dns_record_id_status = create_cloudflare_dns_record(
                                        target_zone_id_for_dns_item, hostname_dns, effective_tunnel_id
                                    )
                                except Exception:
                                    logging.exception("DOCKER_HANDLER: DNS creation raised for %s.", hostname_dns)
                                    dns_record_id_status = None
                                if dns_record_id_status and dns_record_id_status not in ["semaphore_timeout", "existing_record_unconfirmed"]:
                                    logging.info(f"DOCKER_HANDLER: DNS for {hostname_dns} in zone {target_zone_id_for_dns_item} OK (ID/Status: {dns_record_id_status}).")
                                elif not dns_record_id_status:
                                    logging.error(f"DOCKER_HANDLER: CRITICAL - Failed DNS for {hostname_dns} in zone {target_zone_id_for_dns_item}!")
                                    remote_success = False
                                    notification_manager.emit(
                                        "cloudflare.dns_failure",
                                        f"{target_zone_id_for_dns_item}:{hostname_dns}",
                                        {"hostname": hostname_dns, "operation": "create", "source": "docker"},
                                    )
                                    if cloudflared_agent_state:
                                        cloudflared_agent_state["last_action_status"] = f"Error: Failed DNS for {hostname_dns}."
                                elif dns_record_id_status in ["semaphore_timeout", "existing_record_unconfirmed"]:
                                    remote_success = False
                                    notification_manager.emit(
                                        "cloudflare.dns_failure",
                                        f"{target_zone_id_for_dns_item}:{hostname_dns}",
                                        {"hostname": hostname_dns, "operation": "create", "source": "docker"},
                                    )
                            elif not target_zone_id_for_dns_item:
                                logging.error(f"DOCKER_HANDLER: No Zone ID for DNS for {hostname_dns} - cannot manage record.")
                                remote_success = False
                                notification_manager.emit(
                                    "cloudflare.dns_failure",
                                    hostname_dns,
                                    {"hostname": hostname_dns, "operation": "create", "source": "docker"},
                                )
                    else:
                        logging.error(f"DOCKER_HANDLER: Missing effective Tunnel ID - cannot manage DNS records for {container_name_val}.")
                        remote_success = False
                        notification_manager.emit(
                            "cloudflare.tunnel_failure",
                            container_id_val,
                            {"container_name": container_name_val, "container_id": container_id_val[:12], "operation": "resolve tunnel", "source": "docker"},
                        )
                    if remote_success:
                        common_context = {
                            "container_name": container_name_val,
                            "container_id": container_id_val[:12],
                            "source": "docker",
                            "public_url": config.DOCKFLARE_PUBLIC_URL,
                        }
                        if activated_resources:
                            notification_manager.emit(
                                "rule.activated",
                                container_id_val,
                                {**common_context, "resources": activated_resources},
                            )
                        if restored_resources:
                            notification_manager.emit(
                                "rule.restored",
                                container_id_val,
                                {**common_context, "resources": restored_resources},
                            )
                else:
                    logging.error(f"DOCKER_HANDLER: Failed to update Cloudflare tunnel config for {container_name_val}. DNS records not managed.")
                    notification_manager.emit(
                        "cloudflare.tunnel_failure",
                        str(tunnel_state.get("id") or config.EXTERNAL_TUNNEL_ID or container_id_val),
                        {
                            "container_name": container_name_val,
                            "container_id": container_id_val[:12],
                            "tunnel_id": str(tunnel_state.get("id") or config.EXTERNAL_TUNNEL_ID or "")[:12],
                            "operation": "update",
                            "source": "docker",
                        },
                    )


        except NotFound:
            logging.warning(f"DOCKER_HANDLER: Container {container_name_val} ({container_id_val[:12] if container_id_val else 'UnknownID'}) not found.")
        except APIError as e:
            logging.error(f"DOCKER_HANDLER: Docker API error for {container_name_val}: {e}", exc_info=True)
        except requests.exceptions.ConnectionError as e:
            logging.error(f"DOCKER_HANDLER: Docker connection error for {container_name_val}: {e}", exc_info=True)
        except Exception as e:
            logging.error(f"DOCKER_HANDLER: Unexpected error for {container_name_val}: {e}", exc_info=True)

def schedule_container_stop(container_id_val):
    from app import app
    with app.app_context():
        from datetime import datetime, timedelta, timezone
        if not container_id_val:
            return
        logging.info(f"Processing stop event for container {container_id_val[:12]}.")
        
        state_changed_after_stop_processing = False
        pending_resources = []
        delete_at_value = None
        with state_lock:
            rule_keys_affected_by_stop = []
            for r_key, details in managed_rules.items():
                if details.get("container_id") == container_id_val and \
                   details.get("status") == "active" and \
                   details.get("source", "docker") == "docker":
                    rule_keys_affected_by_stop.append(r_key)

            if rule_keys_affected_by_stop:
                grace_period = current_app.config.get('GRACE_PERIOD_SECONDS', 28800)
                for rule_key_to_schedule in rule_keys_affected_by_stop:
                    rule = managed_rules[rule_key_to_schedule]
                    if rule.get("status") != "pending_deletion":
                        rule["status"] = "pending_deletion"
                        grace_delta = timedelta(seconds=grace_period)
                        rule["delete_at"] = datetime.now(timezone.utc) + grace_delta
                        rule["lifecycle_generation"] = int(rule.get("lifecycle_generation") or 0) + 1
                        logging.info(f"Rule for {rule_key_to_schedule} (from stopped container {container_id_val[:12]}) scheduled for deletion at {rule['delete_at'].isoformat()}")
                        delete_at_value = rule['delete_at'].isoformat()
                        pending_resources.append({
                            "key": rule_key_to_schedule,
                            "hostname": rule.get("hostname"),
                            "path": rule.get("path"),
                            "source": "docker",
                        })
                        state_changed_after_stop_processing = True
                    else:
                        logging.info(f"Rule for {rule_key_to_schedule} from stopped container {container_id_val[:12]} was already pending deletion.")
            else:
                logging.info(f"Stop event for {container_id_val[:12]}, but it didn't manage any active Docker-sourced rules currently in 'active' state.")

            if state_changed_after_stop_processing:
                save_state()
                publish_state_event('snapshot_refresh')
        if pending_resources:
            notification_manager.emit(
                "rule.pending_deletion",
                container_id_val,
                {
                    "container_id": container_id_val[:12],
                    "source": "docker",
                    "delete_at": delete_at_value,
                    "grace_period_seconds": current_app.config.get('GRACE_PERIOD_SECONDS', 28800),
                    "resources": pending_resources,
                    "public_url": config.DOCKFLARE_PUBLIC_URL,
                },
            )

def docker_event_listener(stop_event_param, label_prefix):
    if not docker_client:
        logging.error(f"Docker client unavailable, event listener for {label_prefix} cannot start.")
        return

    logging.info(f"Starting Docker event listener for label prefix: {label_prefix}")
    error_count = 0
    max_errors = 5

    if stop_event_param is None:
        logging.error(f"docker_event_listener for {label_prefix} called with None stop_event_param. Listener will not run correctly.")
        return

    event_filters = {
        "type": "container",
        "label": f"{label_prefix}enable"
    }

    while not stop_event_param.is_set() and error_count < max_errors:
        try:
            logging.info(f"Connecting to Docker event stream for {label_prefix}...")
            events = docker_client.events(decode=True, since=int(time.time()), filters=event_filters)
            logging.info(f"Successfully connected to Docker event stream for {label_prefix}.")
            error_count = 0

            for event in events:
                if stop_event_param.is_set():
                    logging.info(f"Stop event received in listener for {label_prefix}, exiting loop.")
                    break

                action = event.get("Action")
                actor = event.get("Actor", {})
                cont_id = actor.get("ID")

                logging.debug(f"Docker Event ({label_prefix}): Action={action}, ID={cont_id[:12] if cont_id else 'N/A'}")

                if cont_id:
                    if action == "start":
                        try:
                            container_instance = docker_client.containers.get(cont_id)
                            process_container_start(container_instance)
                        except NotFound:
                            logging.warning(f"Container {cont_id[:12]} not found despite 'start' event for {label_prefix}.")
                        except APIError as e_get_cont:
                            logging.error(f"Docker API error getting container {cont_id[:12]} for {label_prefix}: {e_get_cont}")
                        except Exception as e_proc_start:
                            logging.error(f"Error processing start event for {cont_id[:12]} from {label_prefix}: {e_proc_start}", exc_info=True)

                    elif action in ["stop", "die", "destroy", "kill"]:
                        try:
                            schedule_container_stop(cont_id)
                        except Exception as e_proc_stop:
                            logging.error(f"Error processing stop/die/destroy/kill event for {cont_id[:12]} from {label_prefix}: {e_proc_stop}", exc_info=True)

        except requests.exceptions.ConnectionError as e_conn_stream:
            error_count += 1
            logging.error(f"Docker listener ({label_prefix}) connection error: {e_conn_stream}. Reconnecting ({error_count}/{max_errors})...")
            if not stop_event_param.is_set():
                stop_event_param.wait(min(30, 2 * error_count))
        except APIError as e_api_stream:
            error_count += 1
            logging.error(f"Docker listener ({label_prefix}) API error: {e_api_stream}. Reconnecting ({error_count}/{max_errors})...")
            if not stop_event_param.is_set():
                stop_event_param.wait(min(30, 2 * error_count))
        except Exception as e_unexp_stream:
            error_count += 1
            logging.error(f"Unexpected error in Docker event listener ({label_prefix}): {e_unexp_stream}. Reconnecting ({error_count}/{max_errors})...", exc_info=True)
            if not stop_event_param.is_set():
                stop_event_param.wait(min(30, 2 * error_count))

        if stop_event_param.is_set():
            break

    if error_count >= max_errors:
        logging.error(f"Docker event listener for {label_prefix} stopping after multiple consecutive errors.")
        notification_manager.emit(
            "docker.listener_failure",
            label_prefix,
            {"message": "The Docker event listener stopped after repeated connection failures."},
        )
    logging.info(f"Docker event listener for {label_prefix} stopped.")

def start_event_listeners(stop_event):
    threads = []
    
    label_prefixes = list(set(filter(None, [
        config.PRIMARY_LABEL_PREFIX,
        config.LEGACY_LABEL_PREFIX,
        config.CUSTOM_LABEL_PREFIX
    ])))

    for prefix in label_prefixes:
        thread_name = f"DockerEventListener-{prefix.strip('.')}"
        thread = threading.Thread(target=docker_event_listener, args=(stop_event, prefix), name=thread_name, daemon=True)
        threads.append(thread)
        logging.info(f"Created event listener thread for prefix: {prefix}")
        
    return threads
