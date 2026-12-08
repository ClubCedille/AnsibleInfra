# NIC VLAN 16 sur les nœuds Talos (k8s) — phase 3

Données : `vars/vlan16-ips.yaml` (`ceph_public_ips`, source de vérité IP↔nœud).
Un ConfigPatch Omni **par nœud** (17 nœuds : 9 k8s-shared dont `gpu-worker-0`, 8 k8s-poc).

> **Périmètre (revue #132) : workers uniquement.** Les control planes ne sont pas dans le
> plan d'adresses (pas d'accès direct aux MON requis pour la bascule Rook external).
> `k8s-cedille-sandbox` et `k8s-cedille-production-v2` sont à décommissionner : exclus.

## 0. `k8s-shared-gpu-worker-0` : VM sur pve01

`k8s-shared-gpu-worker-0` est une **VM sur pve01** (`host_vars/k8s-shared-gpu-worker-0.yaml`,
ConfigPatch générée par `playbooks/omni/k8s-shared-node-config.yaml` — son IP `10.194.24.101` est sur VLAN 2206,
côté VM, pas sur l'hôte). Le hôte pve01 étant dans le groupe `pve`, le trunk et `vmbr1.16`
sont déjà posés par `playbooks/network/update-vlans.yaml` (play 1). Il reste, par VM :

- ajouter une **3ᵉ vif** `tag=16, mtu=9216` sur `vmbr1` (côté PVE, par ex.
  `net3: virtio,bridge=vmbr1,tag=16,mtu=9216` via PVE API/CLI) ;
- l'IP `.28` est poussée par le ConfigPatch ci-dessous (pas de tâche Proxmox IP).

Le ConfigPatch matche sur le **MAC** de cette vif (`link.permanent_addr`) : l'alias s'attache
au lien physique de la NIC VLAN 16, quelle que soit sa position dans la liste des vifs.

## 1. ConfigPatch Omni par nœud (schéma VLAN 2206, cf. `playbooks/omni/templates/k8s-shared-node-config.yaml.j2`)

```yaml
# playbooks/ceph/templates/ceph-vlan16-node.yaml.j2  (générer un manifeste par nœud)
metadata:
  namespace: default
  type: ConfigPatches.omni.sidero.dev
  id: ceph-vlan16-{{ hostname }}
  labels:
    omni.sidero.dev/machine: {{ machine_uuid }}  # omnictl get machines → uuid du nœud
spec:
  data: |-
    machine: {}   # inchangé : config réseau mgmt existante (VLAN 1009) préservée
    ---
    apiVersion: v1alpha1
    kind: LinkAliasConfig
    name: ceph-vlan16
    selector:
      match: 'glob("{{ mac_vlan16 }}", mac(link.permanent_addr))'
    ---
    apiVersion: v1alpha1
    kind: LinkConfig
    name: ceph-vlan16
    up: true
    mtu: 9216
    addresses:
      - {{ ceph_public_ips[hostname] }}/24
```

- `{% for hostname, ip in ceph_public_ips.items() %}` → 17 ConfigPatches, un par nœud
  (rendu : `j2 ... > ceph-vlan16-<nœud>.yaml`).
- `mac_vlan16` : MAC de la **vif tag 16** de la VM (à adapter nœud par nœud, ex.
  `pvesh get /nodes/pveXX/qemu<ID>/config --output-format json` ou UI Proxmox).
- `machine: {}` : le patch n'ajoute aucun `interfaces[]` — l'alias + le `LinkConfig`
  configurés sur le lien matché par MAC suffisent (même modèle que le VLAN 2206).
  Aucune route par défaut n'est ajoutée : le routeur reste la passerelle VLAN 1009 ;
  le /24 Ceph est couvert par la route connectée de l'adresse `.X/24`.
- ⚠️ `pve10` n'existe pas (inventaire pve01-pve08) : ne pas lui allouer de `10.0.16.19`.
  Les PVE reçoivent leurs propres IPs côté IPAM (ex. pve01 a déjà `10.0.16.57/24`) — le play
  d'IP VLAN16 est à exécution unique (`make network/pve-vlan16-ips`), jamais re-pushé par un
  run récurrent de `update-vlans.yaml`.

## 2. Validation par nœud

Talos n'a ni shell ni `ping` natif : utiliser un pod de debug éphémère (réseau du nœud par
défaut) avec une image réseau complète.

```bash
# interface UP, MTU 9216
talosctl -n <mgmt-ip> get links | grep -A2 ceph-vlan16

# jumbo ping L2 9216 - 28 octets d'en-tête (IP+ICMP)
kubectl debug node/k8s-shared-worker-0 --image=nicolaka/netshoot --container debug -- \
  ping -M do -s 9188 10.0.16.21    # vers un autre nœud du map

# si le debug pod n'a pas NET_RAW : pod persistant hostNetwork + NET_RAW
# (securityContext.capabilities.add: [NET_RAW])

# accès Ceph : ports MON 3300 (client) et 6789 (peering) depuis chaque nœud
kubectl debug node/<nœud> --image=nicolaka/netshoot --container debug -- \
  nc -zv 10.0.16.11 3300 6789      # pve01v16, changer par MON à valider
```

Vérifier aussi `ip route` (via le debug pod) : **aucune** route `default` via le VLAN16.

Bascule **nœud par nœud** : cordon/drain (`playbooks/omni/cordon-node.yaml`,
`uncordon-node.yaml`) avant redémarrage Talos, vérification Ceph `HEALTH_OK` après chaque nœud.

## 3. Rollback

Retirer la NIC côté Proxmox et le ConfigPatches Omni (`omnictl delete -f <manifest.yaml>`),
puis cordon/drain à nouveau. Le VLAN16 reste créé au niveau L2 (PR2) — seul l'usage k8s est retiré.
