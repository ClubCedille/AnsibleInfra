# Worker GPU `k8s-shared-gpu-worker-0`

Nœud worker dédié aux charges GPU AMD, rattaché au cluster Omni `k8s-shared` mais
hébergé sur le Proxmox **autonome** `10.194.24.101` (`pve01.algoets.etsmtl.club`)
relié au VLAN 1009 (réseau Talos `10.5.9.0/24`) du cluster principal.

État au 2026-11-28 : **VM + image + enrôlement Omni + taints + passthrough GPU
fonctionnel**. Après activation du VT-d dans le BIOS de l'hôte B, la Radeon AI PRO
R9700 est passée à la VM : `amdgpu` initialisé dans Talos (32 Go VRAM, 64 CU), nœud
KFD et `/dev/dri/renderD128` présents. Cluster `k8s-shared` `14/14`, nœud `Ready`.

## Ce qui a été fait

| Élément | Valeur |
| --- | --- |
| VM | VMID `1009018`, `k8s-shared-gpu-worker-0`, 8 vCPU / 8 GiB, disque `local-lvm:80` |
| Réseau | `net0` virtio sur `vmbr1` tag `1009`, MAC `BC:24:11:EE:AC:28`, IP fixe `10.5.9.99/24` via `10.5.9.1` ; `net1` virtio sur `vmbr1` tag `2206`, MAC `BC:24:11:22:06:51`, **sans IP** (voir ci-dessous) |
| Hôte | PVE autonome `10.194.24.101`, OVMF + `agent: enabled=1,type=virtio` |
| Image | ISO Talos **1.13.11** générée via preset Omni `k8s-shared-gpu` |
| Extensions | `siderolabs/amdgpu`, `siderolabs/amd-ucode`, `siderolabs/intel-ucode`, `siderolabs/qemu-guest-agent` |
| Schematic | `3b6f8a967c5d0bff3baadbcc9f33c3f6d25c56847d23f8d6596746b48e3dab61` |
| UUID Omni | `73f92437-0f8f-433e-bf50-d8173e803e4f` |
| Labels Omni | `role=worker`, `cluster-candidate=k8s-shared` (MachineClass `k8s-shared-worker`) |
| ConfigPatch Omni | `600-73f92437-...` : hostname, IP fixe, labels et taints |
| Taints | `gpu=amd:NoSchedule` **et** `amd.com/gpu=true:NoSchedule` |
| Labels nœud | `etsmtl.club/gpu=amd`, `gpu=amd`, `amd.com/gpu=true`, `etsmtl.club/internal-network=true`, `etsmtl.club/external-network=false` |
| Passthrough GPU | `hostpci0: 04:00.0,pcie=1` + `hostpci1: 04:00.1,pcie=1` (groupes IOMMU 18/19, pilote `vfio-pci` sur l'hôte) |

Le nom d'hôte Talos est `k8s-shared-gpu-worker-0.etsmtl.club`. Le nœud n'a **pas**
de NIC sur le VLAN 247 (absent de l'hôte B), contrairement aux workers existants.

### VLAN 2206 — exposition des services (2026-11-28)

Le VLAN 2206 (`10.194.24.0/24`, passerelle `.1`, infrastructure ETS) a été
propagé jusqu'au PVE autonome puis à la VM GPU afin d'exposer des services via
MetalLB en mode L2 :

1. **Switches** (via le jumpbox `142.137.247.108`) : création du VLAN 2206 sur
   mgmt-02 (`.13`) et mgmt-03 (`.15`, déjà en `vtp mode transparent`), ajout à
   `Gi1/0/37`, `Gi0/48`, `Gi0/26` et au trunk Nexus `top-sw1 Po100`. La chaîne
   complète est :
   `VM ens19 → vmbr1 → nic1 → mgmt-03 Gi0/26/Gi0/48 → mgmt-02 Gi1/0/37/Po5 →
   top-sw1 Po100/Po7 → core01 Po100 → réseau ETS`.
2. **PVE `10.194.24.101`** : `bridge-vids 1009 2206` sur `vmbr1` +
   `vmbr1.2206` (`inet manual`), appliqué avec `ifreload -a`. Sauvegarde :
   `/etc/network/interfaces.bak-20261128-vlan2206`.
3. **VM `1009018`** : `net1` hotplugée,
   `virtio=BC:24:11:22:06:51,bridge=vmbr1,tag=2206` (aucun reboot nécessaire).
4. **Talos** (ConfigPatch Omni, appliqué à chaud) : alias `vlan2206` par MAC,
   adresse **`10.194.24.60/24`** sur `ens19` (état live 2026-12-07, adopté dans
   le template). `10.194.24.51` est le VIP du service
   `omniroute-external` déployé dans `k8s-shared` (#835), qui cible ce même
   nœud via le label `cedille.club/internal-service=omniroute`. La policy
   routing reste nécessaire, mais elle cible **uniquement les VIP** : une
   `RoutingRuleConfig` par IP (priorités 100–110, sources `10.194.24.51/32`
   et `10.194.24.70-79/32`) envoie le trafic émis par ces VIP dans la table
   220, qui contient la route connectée et la passerelle `.1` via `ens19`.
   Une règle large sur le `/24` capturait aussi le trafic SNATé par kube-proxy
   (source `.60`) et le renvoyait vers la passerelle ETS au lieu des pods ;
   le HTTP sur `.51:20128` expirait alors. La route par défaut de la table
   `main` reste `10.5.9.1` : il n'y a pas de seconde default route globale.
   Le kubelet est explicitement fixé sur `10.5.9.0/24`
   (`nodeIP.validSubnets`) pour éviter la multihoming.
5. **MetalLB** : le pool `gpu-2206-ip` (`10.194.24.70-79`) et le
   `L2Advertisement` associé, limités au label `etsmtl.club/vlan2206: "true"`
   et à l'interface `ens19`, sont définis dans
   `~/Cedille/k8s-shared/system/metallb-extra/ip-pools.yaml` (à committer pour
   que l'ArgoApp `metallb-extra-ips` les déploie). Les Services utilisant ce
   pool doivent être en `externalTrafficPolicy: Local` : sinon kube-proxy SNATe
   la réponse vers `10.5.9.99` et la policy source ne s'applique plus.

Vérification :

```bash
# Adresse 10.194.24.60/24 sur ens19 (alias vlan2206) :
talosctl -n 10.5.9.99 get addresses | grep ens19
# Règles /32 des VIP -> table 220 et routes de cette table :
talosctl -n 10.5.9.99 get routingrules
talosctl -n 10.5.9.99 get routes | grep '220/inet4'
# L'ARP du VIP est bien annoncé sur le VLAN 2206 (arping installé sur le PVE) :
ssh root@10.194.24.101 'arping -I vmbr0 -c 3 10.194.24.51'
# Le VIP omniroute répond (401 attendu : clé API requise) :
curl -sS -o /dev/null -w '%{http_code}\n' http://10.194.24.51:20128/v1/models
```

### Commandes de génération (reproductibles)

```bash
omnictl media preset create k8s-shared-gpu --arch amd64 --talos-version 1.13.11 \
  --extensions amdgpu --extensions amd-ucode \
  --extensions intel-ucode --extensions qemu-guest-agent
omnictl media download k8s-shared-gpu --format iso --output /tmp/opencode/talos-gpu/
scp /tmp/opencode/talos-gpu/k8s-shared-gpu-*.iso \
  root@10.194.24.101:/var/lib/vz/template/iso/talos-1.13.11-k8s-shared-gpu-amd64.iso
```

La ConfigPatch Omni de ce nœud (et le MachineLabel associé) est désormais
**générée** par `playbooks/omni/k8s-shared-node-config.yaml` depuis le template
`playbooks/omni/templates/k8s-shared-node-config.yaml.j2` et les données
`inventories/infra/host_vars/k8s-shared-gpu-worker-0.yaml` (UUID découvert en
live). L'ancien manifeste figé `playbooks/omni/k8s-shared-gpu-node.yaml` a été
supprimé. Le preset Omni `k8s-shared-gpu` reste créé côté Omni pour régénérer
l'ISO si nécessaire.

### Vérification

```bash
omnictl cluster status k8s-shared
kubectl --context=cedille-k8s-shared get node k8s-shared-gpu-worker-0 \
  -o custom-columns=NAME:.metadata.name,TAINTS:.spec.taints,IP:.status.addresses
```

## Activation IOMMU et passthrough (2026-11-28)

Configuration logicielle préparée pendant la fenêtre de maintenance (backups
`*.bak-20261127-235930`) puis reboot de l'hôte B :

- `/etc/default/grub` : `GRUB_CMDLINE_LINUX_DEFAULT="quiet intel_iommu=on iommu=pt"` ;
- `/etc/modprobe.d/pve-blacklist.conf` : `blacklist amdgpu`, `blacklist amdxcp` ;
- `/etc/modprobe.d/vfio.conf` : `options vfio-pci ids=1002:7551,1002:ab40` +
  `softdep snd_hda_intel pre: vfio-pci` ;
- `/etc/initramfs-tools/modules` : `vfio`, `vfio_iommu_type1`, `vfio_pci`.

**Premier reboot :** VT-d encore désactivé dans le BIOS → pas de table DMAR, aucun
groupe IOMMU, `vfio-pci probe failed with error -22`. L'opérateur a activé
**Intel VT-d** dans le BIOS et rebooté une seconde fois.

**Après le second reboot :**

- `/sys/firmware/acpi/tables/DMAR` présent, `dmesg` : `DMAR: IOMMU enabled`,
  `Host address width 39`, 2 DRHD ;
- 31 groupes IOMMU ; `04:00.0` → groupe 18, `04:00.1` → groupe 19 (isolés) ;
- `lspci -nnk -s 04:00.0/04:00.1` : `Kernel driver in use: vfio-pci`.

Attache final (VM arrêtée puis redémarrée) :

```bash
qm set 1009018 --hostpci0 04:00.0,pcie=1 --hostpci1 04:00.1,pcie=1
qm start 1009018
```

Vérification dans Talos : `amdgpu` initialisé sur `0000:01:00.0`
(`Initialized amdgpu 3.64.0`, HMM 32624 MB, 64 CU, KFD node `1002:7551`),
`/proc/devices` contient `226 drm` et `238 kfd`, et
`/sys/class/drm/{card0,renderD128}/device/vendor` = `0x1002`. Le nœud est
repassé `Ready` et le cluster est `14/14`.

## Reste à faire

- Committer/pousser `system/metallb-extra/ip-pools.yaml` dans `k8s-shared` pour
  que l'ArgoApp déploie le pool VLAN 2206, puis vérifier qu'un Service
  `LoadBalancer` obtient une IP dans `10.194.24.70-79`.
- Déployer un device-plugin AMD/ROCm pour exposer `amd.com/gpu` comme ressource
  schedulable ; sans lui, les taints seuls réservent le nœud mais aucun pod ne
  peut request le GPU (les tolerations de l'exemple ci-dessous sont déjà bonnes).

## Exemple de workload autorisé sur ce nœud

```yaml
nodeSelector:
  etsmtl.club/gpu: amd
tolerations:
  - key: gpu
    operator: Equal
    value: amd
    effect: NoSchedule
  - key: amd.com/gpu
    operator: Equal
    value: "true"
    effect: NoSchedule
resources:
  requests:
    amd.com/gpu: 1   # une fois le device-plugin déployé
  limits:
    amd.com/gpu: 1
```
