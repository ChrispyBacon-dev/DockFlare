# Internal vs. External `cloudflared`

DockFlare can operate in two modes for managing the `cloudflared` agent, which is the piece of software that actually creates the persistent connection between your server and the Cloudflare network. Understanding these two modes is key to choosing the right setup for your environment.

## Internal Mode (Default)

In Internal Mode, DockFlare takes full responsibility for managing the `cloudflared` agent.

### How it Works
When DockFlare starts, it will automatically:
1.  Create a dedicated Docker container running the `cloudflare/cloudflared` image.
2.  Configure this agent container to connect to your Cloudflare account and use the tunnel specified in your DockFlare settings.
3.  Ensure the agent is running and restart it if it fails.
4.  Automatically apply any relevant settings, such as enabling the Prometheus metrics endpoint.

This is the **default and recommended** mode for most users.

### Edge IP version

In Internal Mode, set `CLOUDFLARED_EDGE_IP_VERSION` on the **DockFlare service** to choose how the managed connector reaches Cloudflare. Public clients can still connect over IPv4 even if the connector uses IPv6.

```yaml
services:
  dockflare:
    environment:
      CLOUDFLARED_EDGE_IP_VERSION: "6"
```

DockFlare passes the value to [cloudflared](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/#edge-ip-version) as `TUNNEL_EDGE_IP_VERSION`.

**Scope:** This setting currently applies only to the cloudflared container managed by the DockFlare master. Cloudflared containers managed by DockFlare Agents do not receive this value, so their edge IP selection is unchanged. Support for agent-hosted connectors is not included yet.

* `"4"` or `"6"` forces a single IP family without fallback to the other. Before forcing IPv6, verify that the connector's Docker network provides an IPv6 address and a working outbound IPv6 route to Cloudflare. Host IPv6 alone is insufficient.
* `"auto"` lets cloudflared use DNS address ordering and fall back between families on dual-stack networks.
* Omit the variable to use the installed cloudflared image's default. An empty or unsupported value causes DockFlare to log an error and leave the existing connector alone.

After adding, changing or removing the variable, recreate the DockFlare service with `docker compose up -d dockflare`. DockFlare replaces the managed container if the setting differs, which can briefly interrupt traffic. Restarting with unchanged settings reuses the container. External Mode ignores this variable.

DockFlare identifies its managed connector by its container name and the `managed-by=dockflare` label. If another container uses that name without the expected label, DockFlare leaves it untouched. Check which service owns the container and resolve the name conflict before retrying.

### Pros
*   **Simplicity:** It's a "zero-configuration" setup. DockFlare handles everything for you.
*   **Guaranteed Compatibility:** DockFlare ensures that the agent is configured in a way it can work with.
*   **Centralized Management:** Everything related to your tunnels is managed by DockFlare.

### Cons
*   **Less Control:** You have limited control over the `cloudflared` agent's configuration beyond what DockFlare exposes.

---

## External `cloudflared` Mode

In External Mode, you are responsible for running and managing the `cloudflared` agent yourself. DockFlare will connect to this existing agent instead of creating its own.

### How it Works
DockFlare will **not** create a `cloudflared` container. Instead, it will assume that you have a `cloudflared` agent running somewhere that it can use. This could be:
*   A `cloudflared` process running directly on the host OS (e.g., as a `systemd` service).
*   A `cloudflared` container that you manage yourself with a separate `docker-compose.yml` file or Docker run command.
*   A `cloudflared` agent running on a different machine entirely.

This is an **advanced mode** intended for users with specific needs or complex existing setups.

### Pros
*   **Maximum Control:** You have full control over the `cloudflared` agent, including its version, command-line arguments, and lifecycle.
*   **Integration with Existing Setups:** Perfect if you already have a `cloudflared` agent running for other purposes.
*   **Decoupling:** Decouples the lifecycle of DockFlare from the lifecycle of the `cloudflared` agent.

### Cons
*   **Complexity:** You are responsible for ensuring the `cloudflared` agent is running, configured correctly, and connected to the correct tunnel.
*   **Configuration Overhead:** You need to configure DockFlare to use this external agent.

### How to Enable External Mode
To enable External Mode, you must set the following environment variables for the DockFlare container:

*   `USE_EXTERNAL_CLOUDFLARED=true`: This enables the external mode.
*   `EXTERNAL_TUNNEL_ID`: This must be set to the UUID of the tunnel that your external `cloudflared` agent is configured to use.

When these variables are set, DockFlare will skip its internal agent management and will instead send all ingress rule configurations to the tunnel specified by `EXTERNAL_TUNNEL_ID`.
