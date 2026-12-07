# Nettoyage post-migration Ceph VLAN 16 (phase 4)

> À exécuter **après** le swap d'ordre, le rolling restart unique, le retrait des 8 anciens MON
> et le retrait du CIDR `10.0.21.0/24` de `public_network` (voir `docs/ceph-vlan16-migration.md`).

## 1. Config / storage

- [ ] `public_network = 10.0.16.0/24` sur tous les PVE (une seule édition de `/etc/pve/ceph.conf`,
      pmxcfs partagé).
- [ ] Plus aucune référence à `10.0.21.5X` dans `ceph.conf`, `/etc/pve/storage.cfg`,
      les configmaps Rook et les secrets CSI.
- [ ] `ceph mon dump` : 9 MON (`pve01v16`–`pve08v16` + `nas01v16`), quorum 5, `HEALTH_OK`.
- [ ] `ceph osd dump` / `ceph osd find` : public addresses en `10.0.16.x`.
- [ ] RGW : `radosgw-admin realm list` OK, `rgw_frontends` sans `10.0.21.x`, un flux S3 réel
      (PUT/GET) passe depuis un client de chaque interface d'entrée listée en `mss_out_interfaces`.
- [ ] Healthchecker et exporter du monitoring : endpoints Ceph re-pointés sur les MON `10.0.16.x`.

## 2. Quorum et redondance

- [ ] Confirmer que la redondance des données (réplicas/EC) est le vrai facteur limitant, pas le
      quorum MON (9 MON tolèrent 4 pannes).
- [ ] `nas01` : store MON sur SSD confirmé.

## 3. Documentation / IPAM / monitoring

- [ ] `docs/VLANRegistry.md` : VLAN 16 = Ceph public actif, `10.0.16.0/24`, MTU 9216.
- [ ] NetBox : prefix `ceph-public` 10.0.16.0/24 + IPs PVE `.11-.18`, nas01 `.10`, k8s `.20-.60`.
- [ ] Monitoring : dashboards/alertes Ceph pointent sur les nouveaux endpoints ; exporter MGR
      (`playbooks/monitoring/infra-pve-ceph.yaml`) toujours actif.
- [ ] `docs/vyos-migration/*` : la porte #8 reste « configuré, non déployé » tant que le big-bang
      VyOS n'a pas eu lieu — ne pas la marquer déployée ici.

## 4. Ce qui n'est PAS fait ici

- Le lien routé VLAN16 ↔ VLAN21 et le MSS clamping (phase 5) restent **désactivés**
  (`vyos_ceph_routed_enabled: false`) jusqu'au besoin des clients S3 externes.
- Aucune modification des OPNsense.

## 5. Tests finaux

```bash
ceph -s                                   # HEALTH_OK
ceph mon dump                             # 9 MON en 10.0.16.x
ping -M do -s 9188 10.0.16.12             # jumbo L2 PVE <-> PVE
ansible-playbook -i inventories/infra/hosts.ini playbooks/ceph/vlan16-checks.yaml
```
