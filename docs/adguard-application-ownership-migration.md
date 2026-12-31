# AdGuard and exit node Application ownership migration

This is a staged GitOps migration plan for consolidating the AdGuard Home and
`exit-adblock` Tailscale Connector into one child Argo CD Application. The
Connector and ProxyClass stay cluster-scoped. The target Application is
`adguard-home`, with its destination namespace kept as `adguard-home`.

The intent is to change only Argo CD ownership. Do not change resource names,
specs, the AdGuard Service IP, PVC, settings, Connector peer, ACL, Tailnet DNS,
Gateway, or monitoring during this migration.

## Current state and Argo CD behavior

The app-of-apps chart now renders one AdGuard child Application:

| Application | Sources | Destination namespace | Managed resources |
| --- | --- | --- | --- |
| `adguard-home` | `manifests/workloads/adguard-home`, `manifests/workloads/adguard-exitnode` | `adguard-home` | AdGuard workload and network resources, `Connector/exit-adblock`, `ProxyClass/exit-adblock` |

Dot confirmed the running Argo CD version is `v3.6.7`. The repository pins the
Argo CD Helm chart to `10.21.1` and does not set
`application.resourceTrackingMethod`. The Connector and ProxyClass tracking
IDs were verified to point to `adguard-home` after Stage 4.

The migration relies on two Argo CD behaviors documented for v3.6.7:

* `argocd.argoproj.io/sync-options: Prune=confirm` on the child Application
  makes the parent app-of-apps wait for an explicit confirmation before pruning
  that Application.
* An Application without
  `resources-finalizer.argocd.argoproj.io` (or its `/background` variant) is
  deleted without cascading deletion of its managed resources.

Official documentation:

* [Resource tracking](https://github.com/argoproj/argo-cd/blob/v3.6.7/docs/user-guide/resource_tracking.md)
* [Application deletion and finalizers](https://github.com/argoproj/argo-cd/blob/v3.6.7/docs/user-guide/app_deletion.md)
* [Pruning with confirmation](https://github.com/argoproj/argo-cd/blob/v3.6.7/docs/user-guide/sync-options.md#resource-pruning-with-confirmation)

## Completed migration stages

* [Stage 1 / PR #817](https://github.com/chik4ge-homelab/homelab-applications/pull/817) disabled automated sync on the old exit-node Application and added its prune confirmation guard.
* [Stage 2 / PR #818](https://github.com/chik4ge-homelab/homelab-applications/pull/818) removed that child Application from the parent. After checking that the old Application and Tailscale resources had no finalizers or owner references, the Application-only prune was approved.
* [Stage 3 / PR #819](https://github.com/chik4ge-homelab/homelab-applications/pull/819) paused automated sync on `adguard-home`.
* [Stage 4 / PR #820](https://github.com/chik4ge-homelab/homelab-applications/pull/820) added the existing exit-node path as the second source. Dot verified all 9 resources Synced/Healthy, Connector and ProxyClass tracking under `adguard-home`, unchanged UIDs/spec hashes for the five watched resources, preserved peer IP `100.86.60.48`, PVC and Service IP, and no Pod restarts. DNS allow/block checks, HTTPS `302` with zero TLS errors, and both probes passed.
* Stage 5 is this PR: restore automated pruning and self-heal on `adguard-home` after the successful manual ownership sync.

## Staged procedure

Do not combine these stages into one merge. Dot should verify the live checkpoint
after each merged stage before preparing the next PR.

### Stage 1 — stop the old child from reconciling and guard its removal

This PR changes only the app-of-apps definition of `adguard-exitnode`:

* Remove its automated sync policy so it no longer prunes or self-heals while
  ownership is being moved.
* Add `Prune=confirm` to the child Application resource so a later removal from
  the parent chart cannot silently delete the child Application.
* Keep the child Application source and destination, and every workload
  manifest, unchanged.

After the parent app-of-apps syncs this stage, verify that `adguard-exitnode`
has no `spec.syncPolicy.automated`, has no running sync operation, and still
reports the same resources. Record the UIDs and relevant specs of the
Connector, ProxyClass, AdGuard Deployment, PVC, and Service; record the Service
ClusterIP and Connector peer identity/address. Confirm the prune guard is on
the child Application. Do not proceed if any workload resource changed.

### Stage 2 — orphan the old child Application

In a separate PR, remove only the `adguard-exitnode` Application template from
the app-of-apps chart. Keep the `adguard-home` Application source unchanged.
The parent should show one pending, confirmation-gated prune for the
`adguard-exitnode` Application.

Before confirming that prune, Dot must verify from the live object that the
child Application still has no resource finalizer and that no unexpected
ownership reference will cascade deletion. Confirm that the only requested
prune is the child Application. If Argo CD reports any Connector, ProxyClass,
AdGuard workload, PVC, or Service for deletion, stop and do not confirm.

After the child Application is gone, verify that both cluster-scoped Tailscale
resources and all AdGuard resources still exist with the Stage 1 UIDs and
specs, that the Service IP and Connector peer are unchanged, and that only the
old Application tracking IDs remain on the resources. Do not edit these
tracking IDs manually.

### Stage 3 — pause `adguard-home` reconciliation

In a separate PR, remove the automated sync policy from the `adguard-home`
Application while keeping its source and destination unchanged. Wait for the
parent app-of-apps to sync and verify the child is Synced and has no active
operation. This avoids an unattended adoption sync while the new source is
being reviewed.

### Stage 4 — add the existing exit node source to `adguard-home`

In another PR, keep the `adguard-home` Application name, project, destination,
namespace, and non-automated state. Change its single `source` to two Argo CD
`sources` that point to the same repository and revision:

1. `manifests/workloads/adguard-home`
2. `manifests/workloads/adguard-exitnode`

The first source keeps its existing Kustomize namespace handling. The second
source contains the existing cluster-scoped Connector and ProxyClass YAML. Do
not rewrite or copy those manifests. Render both sources and verify that their
combined resource inventory is identical to the inventory from the two
separate Applications before syncing this stage. Inspect the live diff before
manually syncing. Expected differences are ownership tracking metadata on the
Connector and ProxyClass; any spec, identity, deletion, or replacement
difference is a stop condition.

After the reviewed sync, verify that the one `adguard-home` Application is Synced and
Healthy; all resource UIDs and specs are unchanged; the Service IP, PVC data,
and Connector peer are unchanged; and only Argo CD tracking metadata now points
to `adguard-home` (plus the informational instance label if the live method is
`annotation+label`). The final chart must render exactly one AdGuard-related
child Application, named `adguard-home`.

If the new Application proposes replacement, recreation, or deletion of any
existing workload resource, stop before syncing and inspect the diff. Keep
`adguard-home` automated sync disabled until all live checks below pass.

### Stage 5 — resume `adguard-home` reconciliation

In a final separate PR, restore the current automated sync policy on
`adguard-home` only after Stage 4 is Synced and Healthy and Dot has verified all
UIDs, specs, the Service IP, PVC persistence, Connector peer, and tracking
metadata. This restores normal self-heal and pruning after the ownership
handoff is complete.

## Recovery checkpoints

* Before Stage 2 is confirmed, revert the Stage 2 chart change if the live
  checkpoint fails. The old child Application remains present and its
  automation is still disabled.
* If the Stage 2 prune is confirmed but Stage 3 has not started, restore the
  `adguard-exitnode` child template from Git. Its source remains unchanged and
  the existing resources should be left in place by the non-cascading delete.
  Verify their UIDs before continuing.
* If Stage 4 does not show a clean ownership-only diff, stop and prepare a
  separate staged rollback from the observed live state. Do not resolve it by
  deleting or recreating the Connector, ProxyClass, PVC, or Service.

## Verification that the Stage 5 PR is limited

The Stage 5 PR restores only `adguard-home` automated sync with `prune: true`
and `selfHeal: true`, and records the completed stages above. It does not
change either source path, destination, or workload manifest. No live cluster
command or mutation is part of this PR.
