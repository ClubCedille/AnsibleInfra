# Bascule des clients Ceph vers les MON du VLAN 16 (phase 3, étape 3)

> Complément de `docs/ceph-vlan16-migration.md`. **Opérations manuelles**, à exécuter **après**
> la création des 9 nouveaux MON (`pveXXv16` + `nas01v16`) et **avant** le swap d'ordre de
> `public_network`. Les anciens endpoints ne sont **pas** retirés à cette étape.

## 1. PVE (cluster OneBigCluster)

Sur **chaque** nœud PVE, ajouter les nouveaux MON à `mon_host` dans `/etc/pve/ceph.conf`
(pmxcfs partagé : éditer une seule fois puis vérifier la réplication) :

```ini
[global]
mon_host = 10.0.21.51 10.0.21.52 ... 10.0.21.58 10.0.16.10 10.0.16.11 ... 10.0.16.18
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

## 2. Rook — clusters `shared` et `poc`

⚠️ **À confirmer sur place avant exécution :** noms exacts des configmaps/secrets et
namespaces des deux clusters. L'opérateur Rook peut réconcilier `rook-ceph-mon-endpoints` :
vérifier qui possède la ressource avant de la patcher.

Ressources à mettre à jour avec les **17 endpoints** (8 anciens + 9 nouveaux) :

| Ressource | Champ |
|---|---|
| `rook-ceph-mon-endpoints` | `data` (liste `name=ip:port`) |
| `rook-ceph-mon-endpoints` | `csi-cluster-config-json` |
| secret `rook-ceph-mon` | `mon_host` |
| `rook-ceph-csi-config` / `csi-cluster-config-json` | endpoints |

Procédure (exemple, à adapter au namespace réel) :

```bash
kubectl -n rook-ceph get cm rook-ceph-mon-endpoints -o yaml
kubectl -n rook-ceph patch cm rook-ceph-mon-endpoints --type merge -p '<patch>'
kubectl -n rook-ceph patch secret rook-ceph-mon --type merge -p '<patch>'
kubectl -n rook-ceph rollout restart deploy/rook-ceph-operator
kubectl -n rook-ceph rollout restart deploy/csi-rbdplugin-provisioner daemonset/csi-rbdplugin
kubectl -n rook-ceph rollout restart deploy/csi-cephfsplugin-provisioner daemonset/csi-cephfsplugin
```

Le client noyau CephFS suit le monmap automatiquement : valider sur **un** nœud avant
généralisation (`mount | grep ceph`, `ceph -s` depuis le nœud).

## 3. Nœuds Talos / `gpu-worker-0`

Les NIC VLAN16 sont ajoutées en PR3. Vérifier, pour chaque nœud, que :

- l'IP `10.0.16.x` est active avec MTU 9216 (`talosctl -n <ip> get links`) ;
- aucun `default` n'a été ajouté via cette interface (`talosctl -n <ip> get routes`) ;
- un jumbo ping L2 vers un PVE (`ping -M do -s 9188 10.0.16.11`) passe — y compris depuis
  `k8s-shared-gpu-worker-0`.

## 4. Critère de sortie

Aucun client ne dépend **uniquement** de `10.0.21.x` : `mon_host`, configmaps Rook, secrets CSI
et `/etc/pve/storage.cfg` contiennent tous les nouveaux endpoints. À ce moment seulement,
passer à l'étape 4 du plan (swap d'ordre + rolling restart unique).

## 5. Rollback

Remettre les anciens `mon_host`/`monhost` et configmaps à leur état initial, redémarrer les
contrôleurs CSI, remonter CephFS. Les nouveaux MON restent en place (ils font partie du quorum).
