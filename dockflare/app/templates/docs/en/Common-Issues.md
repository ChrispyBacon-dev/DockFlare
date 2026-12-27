# Common Issues

This page lists some of the common issues that users may encounter and how to resolve them.

---

### Issue: The DockFlare container fails to start or is in a restart loop.

**Solution:**
1.  **Check the Docker logs:** The first step is always to check the logs of the DockFlare container. Run the following command:
    ```bash
    docker logs dockflare
    ```
2.  **Look for Errors:** Look for any error messages. Common causes include:
    *   An invalid `docker-compose.yml` file (e.g., incorrect syntax, volume mounting issues).
    *   Problems with the Docker daemon itself.
    *   Connectivity or permission issues with the docker-socket-proxy service or the `DOCKER_HOST` setting.

---

### Issue: DNS records are not being created in Cloudflare.

**Solution:**
1.  **Check the DockFlare Logs:** Look for any error messages related to the Cloudflare API. The logs will often tell you exactly why the API call failed.
2.  **Verify API Token Permissions:** This is the most common cause. Ensure that your Cloudflare API Token has the required permissions. At a minimum, you need:
    *   `Zone:DNS:Edit` for every zone you want DockFlare to manage.
    *   `Zone:Zone:Read`
3.  **Verify Zone Configuration:**
    *   Ensure that the **Zone ID** you provided during setup is correct.
    *   If you are using the `dockflare.zonename` label, double-check that the zone name is spelled correctly.

---

### Issue: An Access Policy (Zero Trust) is not being applied to a service.

**Important:** DockFlare fails closed for rules that require an Access application. If the Access application cannot be resolved or created, DockFlare keeps the rule out of tunnel ingress rather than serving it without protection, and leaves any existing Access application unchanged. Fix the problem below and reconcile again; no manual ingress edit is required.

**Solution:**
1.  **Check API Token Permissions:** Ensure your API token has the `Account:Access: Apps and Policies:Edit` permission.
2.  **Check for UI Overrides:** In the DockFlare dashboard, check if the rule has a "UI Override" status. UI overrides take precedence over labels.
3.  **Check Access Group ID:** If you are using `dockflare.access.group`, make sure the ID you specified in the label **exactly** matches the ID you created for the Access Group on the "Access Policies" page.
4.  **Check the Cloudflare Dashboard:** Log in to your Cloudflare Zero Trust dashboard. Navigate to **Access -> Applications** to see if the Access Application was created. Sometimes, Cloudflare will show an error there that is not visible in the API response.
5.  **Check for policy resolution errors:** Search the DockFlare logs for `Access policy resolution failed`. Confirm that every selected Access Group exists and has at least one usable policy, and that any external (Cloudflare-owned) group references a verified reusable policy. External groups cannot be used when reusable policies are disabled.
6.  **Legacy authentication labels:** If you use `dockflare.access.policy=authenticate`, configure a Cloudflare account email or migrate to an Access Group such as `authenticated-default`; otherwise the rule stays withheld from ingress.
7.  **Read-only policies:** External and system policies cannot be edited or deleted in DockFlare. Edit external policies in Cloudflare Zero Trust, then run reconciliation again.
8.  **Manual rules:** If creating or editing a manual rule fails with an access-application error, the change was rejected or rolled back. Fix the Access Group or Cloudflare API permissions and retry.

If the application now exists but the route is still missing, trigger reconciliation (for example by restarting DockFlare) and check the activity log for remaining errors.

---

### Issue: A rule with an Access Group is missing from tunnel ingress (or my service returns 404 after adding a policy).

**Solution:**
This is the fail-closed behavior in action. DockFlare does not publish a rule to tunnel ingress until its required Access application exists, so a misconfigured Access Group, an unverified external policy, or an Access API failure cannot expose the service without protection. Check the DockFlare logs for `Access policy resolution failed` or an access-application creation error, fix the Access Group or Cloudflare permissions, and run reconciliation again. Once the application exists, the ingress entry is restored automatically.

---

### Issue: I get an `ERR_TOO_MANY_REDIRECTS` error when trying to access my service.

**Solution:**
This error almost always happens due to a misconfiguration of SSL/TLS settings between your origin service and Cloudflare.

1.  **Check Cloudflare SSL/TLS Mode:** In your Cloudflare dashboard, go to the SSL/TLS settings for your domain. Ensure your encryption mode is set to **Full (Strict)**.
2.  **Avoid Double Redirects:** The "Flexible" SSL mode in Cloudflare can cause this issue if your backend application is also trying to redirect from HTTP to HTTPS. The browser gets stuck in a loop.
3.  **Use `https` in your service URL:** If your backend service supports HTTPS, use `https://` in your `dockflare.service` label (e.g., `dockflare.service=https://my-app:443`). This ensures the connection from `cloudflared` to your service is also encrypted.

---

### Issue: A service behind Traefik/Proxmox only works when Cloudflare's "Match SNI to Host" is enabled.

**Solution:**
1.  Edit the manual rule in DockFlare and enable **Match SNI to Host**.
2.  Save the rule and verify the route in Cloudflare Zero Trust.
3.  If you also need DockFlare to keep Cloudflare-side route fields that DockFlare does not model, go to **Settings → General Settings** and enable **Preserve Unmanaged Cloudflare Ingress Fields**.

---

### Issue: The managed `cloudflared-agent` container fails to start with a "stale network" error.

**Solution:**
This can happen if the Docker network the agent was using was removed and recreated. DockFlare is designed to handle this automatically.

1.  **Restart DockFlare:** A simple restart of the DockFlare container (`docker compose restart dockflare`) should resolve this.
2.  **How it Works:** On startup, DockFlare checks the health of its managed agent. If it detects this specific issue, it will automatically remove the broken agent container and create a new one with the correct configuration. This was a specific bug fixed in version `v1.9.5`. Ensure you are on a recent version of DockFlare.
