# Ceph `public_network` VLAN 16 — opérations k8s (phase 2)

Voir `docs/ceph-vlan16-migration.md` pour le plan complet. Ce répertoire contient la
**donnée d'adressage** et la procédure d'ajout des interfaces VLAN 16 aux nœuds Talos.

## 1. Proxmox : ajouter la NIC

Pour chaque VM Talos (hors `k8s-shared-gpu-worker-0`, qui n'est pas une VM Proxmox) :

```yaml
net<N>: "<vm_net_device>,bridge=<vm_net_bridge>,tag=16,mtu=9216"
```

`<N>` = prochain index libre dans la config de la VM (vérifier avec `pvesh get
/nodes/<node>/qemu/<vmid>/config`). Le trunk doit déjà autoriser le VLAN 16 (voir PR2).

Récupérer la MAC de la nouvelle NIC : elle sert de `hardwareAddr` dans le ConfigPatches.

## 2. Omni : ConfigPatches (IP statique, **pas** de default route)

Modèle inspiré de `playbooks/omni/k8s-shared-gpu-node.yaml` (déjà en place pour le VLAN 2206).
L'interface VLAN16 est aliasée par MAC et reçoit une IP statique issue de
`vars/vlan16-ips.yaml`. **Aucune route par défaut** sur cette interface : la gateway par défaut
du nœud reste celle du VLAN de management (sinon les nœuds changeraient de routeur).

```yaml
metadata:
  namespace: default
  type: ConfigPatches.omni.sidero.dev
  id: <uuid>
  labels:
    omni.sidero.dev/machine: <machine-uuid>
spec:
  data: |-
    machine:
      network:
        interfaces:
          - deviceSelector:
              hardwareAddr: <MAC-de-la-NIC-vlan16>
            dhcp: false
            addresses:
              - <IP-de-vars/vlan16-ips.yaml>/24
    ---
    apiVersion: v1alpha1
    kind: LinkAliasConfig
    name: vlan16
    selector:
      match: 'glob("<MAC>", mac(link.permanent_addr))'
```

Application : `omnictl apply -f <manifest.yaml>`.

## 3. Validation par nœud

- `talosctl -n <ip> get links` : interface `vlan16` UP, MTU 9216.
- Jumbo ping L2 vers un autre nœud VLAN16 : `ping -M do -s 9188 <pair>`.
- `ip route` : **aucune** route `default` via le VLAN16.
- Bascule **nœud par nœud** : cordon/drain (`playbooks/omni/cordon-node.yaml`,
  `uncordon-node.yaml`) avant redémarrage Talos, vérification Ceph `HEALTH_OK` après chaque nœud.

## 4. Rollback

Retirer la NIC côté Proxmox et le ConfigPatches Omni (`omnictl delete -f <manifest.yaml>`),
puis cordon/drain à nouveau. Le VLAN16 reste créé au niveau L2 (PR2) — seul l'usage k8s est retiré.
