# Minecraft Phase 0 validation

## Private gateway

The `minecraft-shared-test` Gateway is ClusterIP-only. Its data plane denies
cluster ingress. Use a loopback port-forward for synthetic PROXY v2 tests.

```sh
service=$(kubectl get svc -n envoy-gateway \
  -l gateway.envoyproxy.io/owning-gateway-name=minecraft-shared-test,gateway.envoyproxy.io/owning-gateway-namespace=minecraft-shared \
  -o jsonpath='{.items[0].metadata.name}')
kubectl port-forward -n envoy-gateway "svc/$service" 32565:25565 --address 127.0.0.1
```

In another terminal run `python3 scripts/minecraft-phase0-probe.py` for
status responses. Add `--trailing-dot` to test fully qualified handshake names.
An encryption challenge is only the beginning of login.
The optional `--login-challenge` sends an unauthenticated login start and may
trigger rate limits. Select a single host with `--host` and set a synthetic
source with `--source-ip` when testing address handling. The probe never
completes authentication or supplies account credentials.

## Evidence and open gates

On 2026-12-29, all four status responses succeeded through the private
Gateway. Unknown names and IP literals were rejected. A router Pod was
replaced and both replicas recovered.

CUBE Vanilla returned encryption challenges for two distinct synthetic IPs
and rejected an immediate repeat from the first IP. Miniaturia and Cocricot
in quick succession returned a challenge and then a login rate-limit
disconnect, even with distinct synthetic IPs. A retry after four seconds returned a challenge. The VM's Git configuration
has `haproxy-protocol=false` and `login-ratelimit=3000`. The current MOD
mapping sends plain TCP to the Tailscale egress, so the VM proxy sees
the egress address. The live VM configuration was subsequently verified over Tailscale SSH.

An isolated mc-router test confirmed that an unavailable backend, an unknown
hostname and an IP literal did not reach the healthy backend. This test used
a mock backend and does not establish in-game behavior.

The old nginx repository also configures port 25565 with plain TCP
forwarding. This suggests source addresses may already be aggregated on the
old path. Its live configuration and the VM logs were unavailable, so the
difference in production behavior remains unverified.

On 2026-12-29, SSH as the VM's `cube` user confirmed the container's
Velocity configuration file has online-mode enabled, legacy forwarding,
haproxy-protocol disabled and login-ratelimit set to 3000 ms. A short,
SYN-only capture on the VM during two private status probes with distinct
synthetic source IPs observed both connections from the same Tailscale
egress replica. This confirms source aggregation on the tested path.
The VM configuration was left unchanged.

The four original public endpoints and all four private host routes returned
the expected versions on 2026-12-29. Private status probes also succeeded
with a trailing dot on each hostname. The old Vanilla SRV target
`cube-region.org:25567` returned the old public Paper status. Its hostname
alone is not a route on the shared listener. Keep that old listener available
for cached SRV records and remove the old SRV when publishing the new A record.

An owner-authorized Microsoft sign-in enabled a Java Edition protocol
client test with one account. CUBE Vanilla reached play state twice through
the private gateway. The returned UUID matched the authenticated profile,
and the inventory packet digest matched on reconnect. This checks the two
private-path sessions only. It does not compare the old and new public paths.

Local received the authenticated profile but rejected the client at its
Fabric handshake. Miniaturia and Cocricot authenticated to Velocity, then
rejected the client because the required Forge mods were absent. These tests
do not establish in-world gameplay, resource-pack rendering or permissions
for those hosts. Simultaneous distinct players remain untested.

The router's default global accept rate was 1 connection/s per Pod.
Eight concurrent Local status probes took up to 2.31 s. After setting
`CONNECTION_RATE_LIMIT=10`, the same probes completed in 0.02–0.03 s.
This setting does not remove the VM's per-address login throttle.

On 2026-12-29, status probes from two distinct public IPv4 origins
(local and OCI) reached the VM through the same source address on the old
ingress. The live nginx 25565 listener used plain TCP proxying without
`proxy_bind` or PROXY protocol. The new path also aggregates addresses at
Tailscale egress. The operator accepted this existing behavior for Phase 0.
The VM's 3000 ms login throttle remains in effect per observed source IP.

Before public cutover, preserve authentication and the old ingress. Verify real
authenticated client joins and reconnects for all four hosts, UUIDs,
permissions, inventory, resource packs and Forge compatibility. Test
multiple players and an unavailable backend. Synthetic challenges do not
prove successful login.

## Cutover and rollback

Run `python3 scripts/minecraft-phase0-preflight.py` before cutover. This
read-only check compares authoritative DNS records and live Kubernetes specs
with the rollback snapshots, and checks the router and route health. It
requires `dig` and the current `kubectl` context. It does not verify DNS
provider TTL settings, authenticated gameplay or client source addresses.

The public route and DNS are unchanged. Snapshots of the current public
configuration are in `minecraft-phase0-routing-backup-2026-12-29.json` and
`minecraft-phase0-dns-backup-2026-12-29.json`. Refresh the snapshots before
cutover if records have changed.

After the gates pass, change the existing Local TCPRoute to the shared
Service while the router accepts ordinary TCP and PROXY. Verify Local login
and resource packs before enabling the route-specific Envoy PROXY v2 policy.
Verify the source address before requiring PROXY at the router. Coordinate
router rollouts with active sessions. Then test all four original hostnames
against the new entry point, including SRV behavior. Change only the two MOD
DNS records first, then the Vanilla address and old SRV. Observe both paths
until old sessions and DNS caches expire. Preserve the old nginx.

For rollback, restore affected DNS records from the snapshot. After DNS
caches expire, remove the route-specific PROXY policy, verify ordinary TCP
to the router, and restore the Local direct backend. Preserve the old
entries and sessions throughout.
