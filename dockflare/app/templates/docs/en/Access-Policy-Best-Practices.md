# Access Policy Best Practices & Examples

DockFlare's most powerful security feature is **Access Groups**. They provide a centralized, reusable, and maintainable way to secure your services using Cloudflare Zero Trust.

## The "Golden Rule": Use Access Groups

The single most important best practice is to **use Access Groups for all your common access policies**.

Access Groups are policy templates you create in the DockFlare Web UI. Instead of defining complex rules with multiple labels on every container, you create a policy once and apply it with a single, clean label. DockFlare v3.0.3 now syncs every group to a reusable Cloudflare Access Policy so the same decision set can serve multiple applications.

---

## How to Create and Use Access Groups

Creating an Access Group is a simple process done entirely within the DockFlare UI.

### Step 1: Create the Access Group

1.  Navigate to the **Access Policies** page from the main navigation bar in the DockFlare UI.
2.  Click the **"Add Access Group"** button.
3.  Give your group a **unique and descriptive ID**. This ID is what you will use in your Docker labels. For example: `admin-users`, `home-network`, `geo-block`.
4.  Pick the **Access Mode** from the tabs at the top of the modal:
    *   **Authenticated** requires users to sign in and emits an `allow` decision.
    *   **Public** uses a `bypass` decision so the application stays open while still honouring geo filters.
5.  Fill in the inputs that appear for the selected mode (emails for Authenticated, optional country list for both).
6.  Adjust optional settings like session duration, App Launcher visibility, and automatic IdP redirect if you are in Authenticated mode.
7.  Save the group. DockFlare writes the definition locally and syncs it to Cloudflare as `DockFlare-AccessGroup-<id>`.

### Step 2: Apply the Access Group

Once created, you have two ways to apply your Access Group to a service:

#### A) With a Docker Label (The Recommended Way)

For any new or existing container, simply add the `dockflare.access.group` label with the ID of the group you created.

```yaml
services:
  grafana:
    image: grafana/grafana
    labels:
      - "dockflare.enable=true"
      - "dockflare.hostname=monitoring.example.com"
      - "dockflare.service=http://grafana:3000"
      # Apply the entire policy with one simple label:
      - "dockflare.access.group=admin-users"
```
You can also apply multiple groups by using `dockflare.access.groups` with a comma-separated list of IDs:
`dockflare.access.groups=admin-users,home-network`

#### System-Managed Policies

DockFlare provides two built-in system policies that are automatically available:

- **`public-default-bypass`** - Public access with bypass decision (use for truly public services)
- **`authenticated-default`** - Default authentication with one-time PIN + email restriction

These system policies are read-only and non-deletable because DockFlare restores their built-in definitions during startup and reconciliation. To use Google, GitHub, or another identity provider, create a custom access group and assign it to the relevant applications instead.

#### B) Via the Web UI (For Manual Rules or Overrides)

You can also apply an Access Group to any rule directly from the dashboard:
1.  Find the ingress rule you want to modify on the main dashboard.
2.  Click the **"Manage Rule"** button.
3.  In the editing modal, select your desired Access Group(s) from the "Access Groups" dropdown menu.
4.  Save the changes.

This is perfect for applying policies to manually created rules (for non-Docker services) or for temporarily overriding a policy defined by Docker labels.

---

## Policy Examples

Here are some common policy configurations you can create within an Access Group.

### Example 1: Authenticate by Email

This is the most common use case: allowing only specific users who can authenticate with your configured Identity Provider (e.g., Google, GitHub, or a one-time PIN sent to their email).

*   **Group ID:** `admin-users`
*   **Mode:** *Authenticated*
*   **Allowed emails:** `user1@example.com`, `user2@example.com`
*   **Session duration:** `24h`

DockFlare creates a reusable policy with an `allow` decision for the listed emails and a fall-through `deny` rule for everyone else. Apply the group with `dockflare.access.group=admin-users`.

### Example 2: Allow Your Home IP Address

This policy restricts access to your home network, allowing you to skip the login prompt when you are on a trusted IP while enforcing authentication elsewhere.

1.  **Find Your Public IP:** In your browser, search for "what is my ip". Your public IP address will be displayed (e.g., `203.0.113.55`).
2.  **Create the Access Group:**
    *   **Group ID:** `home-network`
    *   **Mode:** *Authenticated*
    *   **Allowed emails:** `you@example.com`
    *   **Bypass IPs:** add `203.0.113.55/32` to the IP allowlist field

DockFlare generates a policy that first bypasses your IP range and then requires the listed emails to authenticate. Everyone else receives a deny decision.

### Example 3: Geo-Fencing (Blocking Multiple Countries)

This policy keeps your marketing site public while limiting traffic from specific regions.

*   **Group ID:** `public-eu`
*   **Mode:** *Public*
*   **Blocked countries:** `RU`, `CN`, `KP`

The resulting reusable policy issues a Cloudflare `bypass` decision for everyone, excluding the listed countries. Combine it with other groups if you need to layer additional controls (`dockflare.access.groups=public-eu,admin-users`).

---

## Zone Default Policies - Security Best Practice

### What Are Zone Default Policies?

Zone Default Policies are wildcard `*.domain.com` Access Applications that protect ALL subdomains of a DNS zone, including ones you haven't explicitly configured yet.

### Why You Need Them

**The Problem:** If you forget to add an Access policy to a service, it's exposed publicly by default.

**The Solution:** A zone-level wildcard policy acts as a safety net. Even if you forget to configure `forgotten-service.yourdomain.com`, the `*.yourdomain.com` policy will catch it.

### How to Set Them Up

1. Navigate to **Access Policies** page
2. Scroll to **Zone Default Policies (*.tld Wildcards)** section
3. Look for zones with "Not Protected" ⚠️ badge
4. Click **Create Policy**
5. Select appropriate access group:
   - **For public domains:** Use `public-default-bypass`
   - **For internal domains:** Use an authentication policy
   - **For mixed-use:** Use your most restrictive policy

### Best Practices

- ✅ **Always create zone policies** for production domains
- ✅ **Use authentication policies** for internal/private zones
- ✅ **Use public bypass** only for truly public zones
- ✅ **Review regularly** - check zone protection status monthly
- ⚠️ **Remember priority** - Specific hostname policies override wildcard policies

### Policy Priority Order

Cloudflare evaluates Access policies in this order:

1. **Exact hostname match** (e.g., `app.example.com`) - Highest priority
2. **Wildcard match** (e.g., `*.example.com`) - Fallback
3. **No match** = Public access (no Access App) - Default

This means you can have a restrictive zone default policy and still create specific exceptions for individual services.

---

## Managing External Cloudflare Policies

### Understanding Policy Types

DockFlare displays three types of policies in the Access Policies page, each with a visual badge:

- **🟦 DockFlare** - Access Groups owned and managed by DockFlare. The local definition is the source of truth and is synced out to a reusable Cloudflare policy.
- **🟪 External** - Policies created outside DockFlare (manually or by other tools). DockFlare can import, reference and apply them, but they are **read-only** here.
- **🟧 System** - Built-in read-only policies (`public-default-bypass`, `authenticated-default`) that DockFlare maintains automatically.

### Syncing External Policies

DockFlare refreshes an external policy only when it is already linked to a local Access Group by a verified Cloudflare policy ID. Imports never adopt a policy by name alone and never overwrite a locally owned Access Group.

By default, DockFlare lists policies with the `DockFlare-` prefix plus any external policies already linked to your Access Groups. To list **all** reusable policies in your Cloudflare account:

1. Set the environment variable `SYNC_ALL_CLOUDFLARE_POLICIES=true`
2. Restart DockFlare
3. Click **"Sync from Cloudflare"** on the Access Policies page

External policies will appear with a purple **"External"** badge.

Linked external policies are matched by Cloudflare policy ID, so renaming one in Cloudflare does not break the link. The remote policy's rules are refreshed into the local snapshot for that group, but the policy itself stays Cloudflare-owned and read-only in DockFlare.

### Why Import External Policies?

**Pros:**
- Complete visibility of your entire Cloudflare Access setup
- Reuse existing policies without recreating them
- Apply an external policy to any DockFlare-managed service
- External policies stay owned and edited in Cloudflare, so importing them cannot silently change their rules

**Cons:**
- Longer policy list if you have many external policies
- External policies cannot be edited or deleted from DockFlare; use Cloudflare Zero Trust for changes

### Ownership and Renaming

Policy ownership is determined by DockFlare's local group state and the stored Cloudflare policy ID, not by the policy's display name.

- Renaming an external policy in Cloudflare to the `DockFlare-` prefix does **not** make it a DockFlare-managed policy. It remains External.
- Cloudflare-side edits to a DockFlare-managed Access Group are not pulled back into DockFlare. Update that Access Group in DockFlare instead; DockFlare will sync the local definition to Cloudflare.
- To create a DockFlare-managed reusable policy, create an Access Group in DockFlare and let it sync to Cloudflare.

The `DockFlare-` prefix is a naming convention for your own organization; it is not proof of ownership.

### Filtering Policies

Use the **Filter** dropdown to view specific policy types:

- **All Policies** - Shows everything (DockFlare, External, System)
- **DockFlare-Managed** - Shows only blue-badged policies
- **External** - Shows only purple-badged policies
- **System** - Shows only system policies

### Safety Features

**Read-only external and system policies:**

Cloudflare-owned and system policies are read-only in DockFlare. The Access Policies page disables edit and delete for them, and DockFlare's routes and helpers refuse those operations server-side. To change an external policy, edit it in **Cloudflare Zero Trust** (or create a DockFlare-managed Access Group as a replacement). This prevents DockFlare from overwriting policies that are used by applications outside DockFlare.

### Fail-Closed Access Protection

DockFlare will not publish a rule to tunnel ingress until any required Access application exists:

- A rule that requires an Access application (via `dockflare.access.group`, `dockflare.access.groups`, or a non-`default_tld` policy label) is left out of Cloudflare tunnel ingress until its Access application has been created and recorded. The rule is not served while it is missing protection.
- If an Access Group is missing, has no usable policies, or an external policy cannot be verified, DockFlare logs a resolution error and leaves the existing Access application untouched instead of deleting or overwriting it.
- Manual rules created or edited in the Web UI or API are rejected (or rolled back) if their Access application cannot be created.
- Legacy `dockflare.access.policy=authenticate` cannot be migrated when no Cloudflare account email is configured. The rule stays withheld from ingress until you switch it to an Access Group such as `authenticated-default` and reconciliation succeeds.

Once the Access application exists, DockFlare restores the ingress entry automatically on the next reconciliation or policy update. Check the activity log and the **Common Issues** page if a rule stays blocked.

### Best Practices

1. **Default Setup (Recommended):**
   - Keep `SYNC_ALL_CLOUDFLARE_POLICIES=false` (default)
   - Only DockFlare-managed policies and linked external policies appear
   - Clean, focused policy list

2. **Advanced Setup (Power Users):**
   - Enable `SYNC_ALL_CLOUDFLARE_POLICIES=true`
   - View all policies in one place
   - Manage external policies in Cloudflare Zero Trust and apply them to services from DockFlare

3. **Hybrid Approach:**
   - Keep sync disabled by default
   - Create Access Groups in DockFlare for policies you want DockFlare to own and manage
   - Import an external policy only when you intentionally want to reference it; it stays read-only in DockFlare

4. **Policy Naming Convention:**
   ```
   DockFlare-AccessGroup-<id>     # Auto-generated for DockFlare-managed Access Groups
   DockFlare-<custom-name>         # Naming convention only; it does not transfer ownership
   <anything-else>                 # External policy (visible in DockFlare when synced)
   ```

**Operational note:** If an Access application cannot be created, the rule stays out of ingress rather than serving without protection. Fix the Access Group or Cloudflare permissions and reconcile again; no manual ingress edit is required.
