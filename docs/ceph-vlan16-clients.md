# Bascule des clients Ceph vers les MON du VLAN 16 (phase 3, étape 3)

> Complément de `docs/ceph-vlan16-migration.md`. **Opérations manuelles**, à exécuter **après**
> la création des 9 nouveaux MON (`pveXXv16` + `nas01v16`) et **avant** le swap d'ordre de
> `public_network`. Les anciens endpoints ne sont **pas** retirés à cette étape.

## 1. PVE (cluster OneBigCluster)

Sur **chaque** nœud PVE, ajouter les nouveaux MON à `mon_host` dans `/etc/pve/ceph.conf`
(pmxcfs partagé : éditer une seule fois puis vérifier la réplication) :

```ini
[global]
mon_host = 10.0.21.51 10.0.21.52 10.0.21.53 10.0.21.54 10.0.21.55 10.0.21.56 10.0.21.57 10.0.21.58 10.0.16.10 10.0.16.11 10.0.16.12 10.0.16.13 10.0.16.14 10.0.16.15 10.0.16.16 10.0.16.17 10.0.16.18
```

Puis vérifier les storages qui portent un `monhost` explicite :

```bash
grep -n monhost /etc/pve/storage.cfg
# pour chaque entrée RBD/CephFS : ajouter les endpoints 10.0.16.x à monhost
pvesm status
```

Remonter CephFS si besoin :

```bash
mount -o remount /mnt/pve/CephFS
```

Contrôle : `ceph -s` → `HEALTH_OK`, `ceph mon dump` → quorum stable.

## 2. Rook — clusters `shared` et `poc` (mode **external**)

Ceph est déployé sur les nœuds Proxmox ; les clusters k8s y accèdent en **mode externe**.
L'opérateur et les resources de cluster vivent dans le namespace **`rook-ceph-external`**
(pas `rook-ceph`, qui héberge uniquement le contrôleur CSI et l'opérateur Rook).

**Contextes kubectl** (vérifier avec `kubectl config get-contexts`) :

| Cluster | contexte kubectl | namespace Ceph |
|---|---|---|
| shared | `cedille-k8s-shared` | `rook-ceph-external` |
| poc | `omni-k8s-poc` | `rook-ceph-external` |

**Ressources à patcher** (confirmées sur les 2 clusters, 2026-12-03) :

| Ressource | type | champ à ajouter |
|---|---|---|
| `rook-ceph-mon-endpoints` | ConfigMap (ns `rook-ceph-external`) | `data` (liste `name=ip:6789`) **et** `csi-cluster-config-json` (monitors) |
| `rook-ceph-config` | Secret (ns `rook-ceph-external`) | `mon_host` (format `v2:ip:3300,v1:ip:6789`) |

> ⚠️ Le CM `rook-ceph-mon-endpoints` est **possédé** par le CephCluster `rook-ceph-external`
> (`ownerReferences` + finalizer `ceph.rook.io/disaster-protection`) : l'opérateur peut le
> réconcilier. Vérifier qui détient la ressource avant de patcher ; si réconcilié, patcher
> plutôt le CephCluster CR.
>
> ⚠️ **`rook-csi-config` n'existe PAS** en mode external (c'est une resource du mode in-tree) :
> ne pas tenter de la patcher. La config CSI est dans `csi-cluster-config-json` du CM ci-dessus.

Procédure par cluster (exemple **shared** ; répéter avec `--context omni-k8s-poc` pour poc) :

```bash
CTX=cedille-k8s-shared
NS=rook-ceph-external

# 0. Qui possède le CM (confirmer l'owner)
kubectl --context $CTX -n $NS get cm rook-ceph-mon-endpoints -o jsonpath='{.metadata.ownerReferences[0].kind}/{.metadata.ownerReferences[0].name}'

# 1. Sauvegarde avant modification
kubectl --context $CTX -n $NS get cm rook-ceph-mon-endpoints -o yaml > rook-mon-endpoints.$CTX.bak
kubectl --context $CTX -n $NS get secret rook-ceph-config -o yaml > rook-ceph-config.$CTX.bak

# 2. Patch du CM : ajouter les 9 MON VLAN16 aux 8 existants
#    data: append "pve01v16=10.0.16.11:6789,...,pve08v16=10.0.16.18:6789,nas01v16=10.0.16.10:6789"
#    csi-cluster-config-json: ajouter les 9 adresses à "monitors"
kubectl --context $CTX -n $NS edit cm rook-ceph-mon-endpoints

# 3. Patch du secret mon_host (decoder, append, re-encoder)
kubectl --context $CTX -n $NS get secret rook-ceph-config -o json \
  | python3 -c "import json,sys,base64; d=json.load(sys.stdin); print(base64.b64decode(d['data']['mon_host']).decode())"
#    → ajouter ",[v2:10.0.16.11:3300,v1:10.0.16.11:6789],...,pve08v16,nas01v16"
kubectl --context $CTX -n $NS edit secret rook-ceph-config   # (re-encoder base64)

# 4. Restart des pods CSI (rechargement de la config)
kubectl --context $CTX -n rook-ceph rollout restart deploy ceph-csi-controller-manager
kubectl --context $CTX -n rook-ceph rollout restart deploy rook-ceph.rbd.csi.ceph.com-ctrlplugin rook-ceph.cephfs.csi.ceph.com-ctrlplugin
kubectl --context $CTX -n rook-ceph rollout restart ds rook-ceph.rbd.csi.ceph.com-nodeplugin rook-ceph.cephfs.csi.ceph.com-nodeplugin

# 5. Contrôles
kubectl --context $CTX -n $NS get cm rook-ceph-mon-endpoints -o jsonpath='{.data.data}'
kubectl --context $CTX -n rook-ceph get pods   # toutes Running
# Test : crée un PVC RBD éphémère, écrit, lit, supprime
```
