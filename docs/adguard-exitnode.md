# AdGuard Home and the ad-blocking exit node

## Layout

AdGuard Home and the Tailscale Connector are separate Argo CD applications. The
DNS ClusterIP is `10.96.0.53` on TCP and UDP 53. The Service is ClusterIP only;
the Cilium policy allows DNS only from the `exit-adblock` Connector and Alloy
DNS probes. The dashboard backend is reachable from the internal Envoy Gateway
and its node health checks. Its route is attached only to
`envoy-gateway-internal`, which is a Tailscale LoadBalancer and uses the existing
`*.chik4ge.me` certificate.

The expected dashboard URL is <https://adguard.chik4ge.me>. It is available only
from the tailnet through the internal Gateway. The route does not attach to the
external Gateway or Cloudflare Tunnel. AdGuard's own `admin` login is also
required.

The existing DNS pattern is visible in public DNS: `home.chik4ge.me` currently
resolves to the internal Gateway's Tailscale address `100.126.37.53`. The new
hostname follows the same ExternalDNS route behavior, so its DNS name may also
be publicly resolvable to that Tailscale address. The address and route are
reachable only from the tailnet; the dashboard is not published through a
public Gateway or tunnel.

The Connector's Pod DNS uses only `10.96.0.53`. `TS_ACCEPT_DNS=false` keeps
Tailscale from replacing that Pod resolver with Quad100. AdGuard's own Pod uses
only the explicit bootstrap IP resolvers `1.1.1.1` and `9.9.9.9`; its DoH
upstreams are Cloudflare and Quad9. It has no fallback resolver. CoreDNS and
tailnet-wide DNS settings are not changed.

The initial config is copied to the PVC only when
`/var/lib/adguardhome/conf/AdGuardHome.yaml` does not exist. Subsequent pod
restarts and upgrades keep settings changed in the AdGuard UI. The PVC is
`ceph-rbd`, 2 GiB, and the Deployment uses one replica with `Recreate`.

## Before the first sync

Create a 1Password Login item in the `homelab` vault named `AdGuard Home Admin`
with username `admin`, the chosen strong login password, and a concealed custom
field named `password_hash` containing its bcrypt hash. The ExternalSecret reads
that custom field. Keep both values in 1Password; do not put either in Git. The
initial password hash is injected only while bootstrapping an empty PVC.
On a trusted local machine, `htpasswd -B -C 12 -n admin` prompts for the
password and prints a line in `username:hash` form; put only the hash portion in
the custom field.

In the Tailscale Admin Console, inspect DNS settings before enabling the exit
node. If any global nameserver has **Use with exit node** enabled, it overrides
the exit node's local resolver and can bypass AdGuard. Do not change an existing
global DNS setting as part of this rollout. The behavior must be resolved with
the owner before claiming fail-closed DNS for clients.

## Use on a client

1. Keep Tailscale DNS/MagicDNS enabled on the client.
2. Select `exit-adblock` as the exit node in Tailscale. Selecting `None` turns
   off this DNS path and returns the client to its normal route.
3. For an end-to-end filter test, temporarily disable Android Private DNS or
   browser Secure DNS/DoH. Those features can send DNS outside Tailscale; this
   configuration does not try to block generic DoH.
4. Query `example.com` and `pagead2.googlesyndication.com`. The first should
   resolve; the second should return `NXDOMAIN` from the single AdGuard DNS
   filter. Check the AdGuard Query Log for the requests.

MagicDNS names are handled by the client's local Quad100 resolver. The AdGuard
query log can show queries as coming from the Connector Pod because the exit
node forwards them as a single resolver; per-device attribution is not
guaranteed.

## Monitoring and checks

Alloy runs two DNS blackbox probes against `10.96.0.53:53`: `example.com` must
return `NOERROR`, and `pagead2.googlesyndication.com` must return `NXDOMAIN`.
They produce `probe_success` and `probe_duration_seconds` metrics. Existing
Kubernetes/cAdvisor and kube-state metrics cover CPU, memory, restart counts,
OOMKilled state, and Connector Pod readiness. AdGuard filter-update failures
are available in the AdGuard Pod logs in Loki; AdGuard Home has no built-in
Prometheus exporter.

AdGuard's query-log rotation interval is `84h`; it reads the active and one
rotated file, which gives an effective window of about seven days.

Before announcing success, test from a client that has selected `exit-adblock`:

- A normal uncached public name resolves and ordinary HTTPS traffic works.
- The blocked test domain returns `NXDOMAIN` and appears in the AdGuard log.
- A tailnet MagicDNS name still resolves.
- With no exit node selected, the same client returns to its normal DNS and
  route.
- On a different client with no exit node selected, DNS and routes are
  unchanged.

To verify fail-closed behavior, stop only the AdGuard Deployment during a
maintenance test and query a unique, previously unused subdomain. With
`exit-adblock` selected, the query should time out; do not use a cached name.
The same client should recover after deselecting the exit node. Restore the
Deployment after the probe. Do not stop CoreDNS or the cluster to run this test.

## Recovery

- If the dashboard is unavailable, check Argo CD, the AdGuard Deployment and
  PVC, then the internal Gateway route and its certificate. The URL is
  tailnet-only.
- If DNS probes fail while the Pod is ready, inspect AdGuard logs and the
  Connector Pod. The Connector has no DNS fallback, so its DNS can fail while
  AdGuard is unavailable.
- If filter downloads fail, check the AdGuard Pod logs, outbound TCP 443, and
  upstream DNS access to `1.1.1.1`/`9.9.9.9` on TCP/UDP 53.
- If the Pod is OOMKilled during filter updates, raise its memory limit from
  `512Mi` to `1Gi` and observe the next update. The initial request remains
  `256Mi`.
- For a bad UI setting, correct it in the UI or restore the PVC from the
  existing Ceph backup process. The bootstrap ConfigMap is not a recurring
  source of truth for the PVC's live config.

## Acceptance status

Manifest and ACL changes are prepared on feature branches. End-to-end client,
Android, outage, persistence-after-restart, and live Gateway checks remain
post-deployment tests. Do not claim the DNS path is fail-closed until the
tailnet's existing **Use with exit node** DNS settings have been reviewed.
