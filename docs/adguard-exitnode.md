# AdGuard Home and the ad-blocking exit node

## Layout

AdGuard Home and the Tailscale Connector are separate Argo CD applications. The
DNS ClusterIP is `10.96.0.53` on TCP and UDP 53. The Service is ClusterIP only;
the Cilium policy allows DNS only from the `exit-adblock` Connector and Alloy
DNS probes. The dashboard backend is reachable from the internal Envoy Gateway
and its node health checks. Its route is attached only to
`envoy-gateway-internal`, which is a Tailscale LoadBalancer and uses the existing
`*.chik4ge.me` certificate.

The Connector and ProxyClass are cluster-scoped resources in Tailscale Operator
v1.106.6; the operator places the Connector's generated Pod in `tailscale`.
The operator's versioned Connector config sets `AcceptDNS=false`, so the
ProxyClass only needs to set Pod DNS to AdGuard. Do not add `TS_ACCEPT_DNS` to
`tailscaleContainer.env`: `containerboot` rejects that legacy environment flag
when the operator supplies `TS_EXPERIMENTAL_VERSIONED_CONFIG_DIR`.

The expected dashboard URL is <https://adguard.chik4ge.me>. It is available only
from the tailnet through the internal Gateway. The route does not attach to the
external Gateway or Cloudflare Tunnel. AdGuard's own `admin` login is also
required.

The existing DNS pattern is visible in public DNS: `home.chik4ge.me` currently
resolves to the internal Gateway's Tailscale address `100.72.111.134`. The new
hostname follows the same ExternalDNS route behavior, so its DNS name may also
be publicly resolvable to that Tailscale address. The address and route are
reachable only from the tailnet; the dashboard is not published through a
public Gateway or tunnel.

The Connector's Pod DNS uses only `10.96.0.53`. The Operator's versioned
Connector config sets `AcceptDNS=false`, so Tailscale does not replace that Pod
resolver with Quad100. AdGuard's own Pod uses only the explicit bootstrap IP
resolvers `1.1.1.1` and `9.9.9.9`; its DoH upstreams are Cloudflare and Quad9.
It has no fallback resolver. CoreDNS and tailnet-wide DNS settings are not
changed.

AdGuard has one exact rewrite, `kubernetes.default.svc` to the Kubernetes API
Service IP `10.96.0.1`. The [Tailscale v1.106.6 Kubernetes client](https://github.com/tailscale/tailscale/blob/v1.106.6/kube/kubeclient/client.go)
uses the fixed URL `https://kubernetes.default.svc`; its `SetURL` method is
test-only. The [ProxyClass API](https://github.com/tailscale/tailscale/blob/v1.106.6/k8s-operator/apis/v1alpha1/types_proxyclass.go)
supports Pod DNS policy and config, but not `hostAliases`. The rewrite uses
AdGuard Home's [v1.0.3 filtering config](https://github.com/AdguardTeam/AdGuardHome/blob/v1.0.3/internal/filtering/filtering.go)
and keeps API bootstrap resolution on the Connector's existing AdGuard-only
DNS path without changing CoreDNS or adding a DNS fallback.

New PVCs get the rewrite in the bootstrap config. On an existing PVC, a
dedicated init container applies it once using a temporary file and atomic
rename. It preserves other settings and records a PVC marker so later Pod
starts do not overwrite UI changes. If the rewrite list is malformed, DNS
rewrites are explicitly disabled, or an exact/wildcard rewrite conflicts, the
init container fails before replacing the existing config. Review the
`ensure-kubernetes-rewrite` init log and resolve the conflict on the PVC before
retrying.

The initial config is copied to the PVC only when
`/var/lib/adguardhome/conf/AdGuardHome.yaml` does not exist. Subsequent pod
restarts and upgrades keep settings changed in the AdGuard UI. The PVC is
`ceph-rbd`, 2 GiB, and the Deployment uses one replica with `Recreate`.

## Before the first sync

Create a 1Password Login item in the `homelab` vault named `AdGuard Home Admin`
with username `admin` and the chosen strong login password in its standard
password field. The ExternalSecret reads that field into a Kubernetes Secret.
On the first bootstrap of an empty PVC, the init container reads the Secret from
a read-only file, passes it to `htpasswd` through stdin, and stores only the
bcrypt cost-12 hash in the AdGuard configuration. The password is not passed as
a command argument or environment variable, and it is not written to the PVC.
Once the config exists, later starts do not read the Secret or replace
credentials or settings changed in the UI.

The user-provided Tailscale DNS screenshot and confirmation show Cloudflare is
the only global nameserver and **Use with exit node** is off. The existing
setting was left unchanged. If another global nameserver is added later with
that option enabled, it can override the exit node's local resolver and bypass
AdGuard; review this before adding one.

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

- The Connector resolves `kubernetes.default.svc` to `10.96.0.1` through
  AdGuard and its Tailscale peer is online.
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
- If the Connector reports `lookup kubernetes.default.svc`, inspect the
  `ensure-kubernetes-rewrite` init status and confirm the exact AdGuard rewrite
  returns `10.96.0.1`. A conflicting existing rewrite intentionally blocks the
  migration rather than being overwritten.
- If a client gets a TCP timeout for the dashboard, confirm the client is
  connected to Tailscale: `adguard.chik4ge.me` points to the internal Gateway's
  Tailscale IP. The HTTPRoute and its backend Cilium policy are separate checks
  after that Tailscale connection succeeds.
- If filter downloads fail, check the AdGuard Pod logs, outbound TCP 443, and
  upstream DNS access to `1.1.1.1`/`9.9.9.9` on TCP/UDP 53.
- If the Pod is OOMKilled during filter updates, raise its memory limit from
  `512Mi` to `1Gi` and observe the next update. The initial request remains
  `256Mi`.
- For a bad UI setting, correct it in the UI or restore the PVC from the
  existing Ceph backup process. The bootstrap ConfigMap is not a recurring
  source of truth for the PVC's live config.

## Acceptance status

The Tailnet DNS pre-check was completed from the user-provided screenshot:
Cloudflare is the only global nameserver and **Use with exit node** is off.
End-to-end client, Android, outage, persistence-after-restart, and live Gateway
checks remain post-deployment tests.
