# Omni — Authentification SAML et accès de secours

## Architecture

```
Utilisateur → Omni UI → Authentik (SAML) → rôle assigné via SAMLLabelRules
omnictl     → Omni API → service account (clé PGP, sans SAML)
```

L'authentification web passe entièrement par Authentik. Le service account `omni-ansible`
est le seul moyen d'accéder à Omni sans SAML.

## Dépendance circulaire et recovery

Authentik tourne sur le cluster k8s géré par Omni. Si Authentik est down :

- L'UI Omni est inaccessible (SAML broken)
- **Le service account reste fonctionnel** (auth par clé PGP, indépendant de SAML)

Procédure de recovery :

```bash
# 1. Configurer la clé de service account
export OMNI_ENDPOINT=https://omni.etsmtl.club:443/
export OMNI_SERVICE_ACCOUNT_KEY=<clé dans le gestionnaire de mots de passe>

# 2. Récupérer le kubeconfig du cluster
omnictl cluster kubeconfig <nom-du-cluster> --force

# 3. Redémarrer Authentik via kubectl
kubectl -n authentik rollout restart deployment/authentik-server
kubectl -n authentik rollout restart deployment/authentik-worker
```

Une fois Authentik up, l'UI Omni redevient accessible.

## Scénario catastrophe (Omni etcd perdu + Authentik down)

1. Reconstruire Omni : `make omni/deploy` — le flag `--initial-users=admin@etsmtl.club`
   recrée l'utilisateur admin au premier démarrage
2. Redémarrer Authentik directement sur le nœud k8s (kubectl ou accès VM)
3. Se reconnecter à Omni UI via SAML → rôle Admin assigné automatiquement

## Service account

Le service account `omni-ansible` est utilisé par Ansible pour appliquer les SAMLLabelRules
après chaque déploiement. Sa clé est aussi le breaking glass pour l'accès CLI.

**La clé est stockée à deux endroits :**
- Ansible vault : `inventories/infra/host_vars/omni01.prod.etsmtl.club.yaml` (`omni_service_account_key`)
- Gestionnaire de mots de passe du club (Bitwarden) : entrée `Omni — service account omni-ansible`

Pour afficher la clé depuis le vault :

```bash
ansible -i inventories/infra/hosts.ini omni01.prod.etsmtl.club \
  -m debug -a "var=omni_service_account_key" \
  --ask-vault-pass
```

### Durée de vie et renouvellement

Omni impose un maximum de **1 an** pour les clés de service account (hardcodé, aucun flag
serveur pour modifier cette limite). La clé actuelle expire le **2 juillet 2027**.

Pour renouveler (à faire avant l'expiration) :

```bash
# 1. Générer une nouvelle clé
omnictl serviceaccount renew omni-ansible --ttl 8760h

# 2. Chiffrer la nouvelle valeur OMNI_SERVICE_ACCOUNT_KEY dans le vault
ansible-vault encrypt_string --stdin-name omni_service_account_key

# 3. Remplacer la valeur dans host_vars/omni01.prod.etsmtl.club.yaml et committer
```

> `renew` ajoute une nouvelle clé sans révoquer l'ancienne — les deux coexistent
> jusqu'à l'expiration. Il existe désormais `omnictl serviceaccount revoke-key`
> pour révoquer une clé précise (ancienne clé compromise, par exemple).

### Utilisation depuis GitHub Actions (cluster k8s-shared)

Le cluster k8s-shared est géré par l'instance Omni **cloud**
(`https://cedille.na-west-1.omni.siderolabs.io`, cf. `talos_omni_endpoint` dans
`inventories/infra/group_vars/k8s_shared.yaml`), pas par l'Omni self-hébergé
d'`omni.etsmtl.club` (celui-ci ne gère que k8s-poc).

Le workflow `.github/workflows/make-targets.yml` exporte donc ces variables
**uniquement pour les cibles `omni/*`** (le secret n'est pas exposé aux autres
playbooks) :

| Élément | Source | Valeur |
| ------- | ------ | ------ |
| `OMNI_ENDPOINT` | variable de repo `OMNI_ENDPOINT` | — (obligatoire pour les cibles `omni/*`) |
| `OMNI_SERVICE_ACCOUNT_KEY` | secret `ANSIBLE_OMNI_SERVICE_ACCOUNT_KEY` | — (obligatoire pour les cibles `omni/*`) |
| `omnictl` | téléchargé dans le job (absent des runners self-hosted) | `v1.14.0` |

> `ansible-dry-run.yml` ne fournit ni le binaire ni la clé : un dry-run de PR
> qui touche `playbooks/omni/*` échoue toujours (état antérieur, inchangé).

La clé est le service account `ansible-infra-sa`, créé le 2026-12-08
(TTL 8760h → expiration 2027-12-08, rôle `Admin` car `--use-user-role` vaut
`true` par défaut). Pour un SA CI, préférer `--use-user-role=false --role
Operator` : `Operator` suffit pour `omnictl apply` et `cluster template sync`,
et ne permet pas de toucher aux utilisateurs/service accounts.

```bash
# Enregistrer la clé (lue sur stdin, jamais dans l'historique shell)
gh secret set ANSIBLE_OMNI_SERVICE_ACCOUNT_KEY --repo ClubCedille/AnsibleInfra

# Endpoint de l'instance Omni cloud qui gère k8s-shared (pas un secret)
gh variable set OMNI_ENDPOINT --repo ClubCedille/AnsibleInfra \
  --body 'https://cedille.na-west-1.omni.siderolabs.io:443/'

# Renouveler avant expiration : crée une clé supplémentaire pour le même SA
omnictl serviceaccount renew ansible-infra-sa --ttl 8760h
```

Appliquer la config Omni de k8s-shared (dry-run par défaut, aucun apply) :

```bash
gh workflow run make-targets.yml --repo ClubCedille/AnsibleInfra \
  -f target=omni/k8s-shared-node-config \
  -f inventory=infra \
  -f extra_vars='omni_apply=true'
```

Sans `extra_vars=omni_apply=true`, le playbook ne fait que rendre les manifests
et afficher les diffs (`cluster template diff` + `diff_omni_configpatches.py`).
Il doit tourner sur la branche `main` pour que `DRY_RUN=0`.

## Attribution des rôles SAML

Les rôles Omni sont assignés automatiquement selon les groupes Authentik de l'utilisateur.
Authentik envoie uniquement les groupes dont le nom commence par `omni-`.

| Groupe Authentik | Rôle Omni |
|-----------------|-----------|
| `omni-admin`    | Admin     |
| `omni-user`     | Operator  |
| `omni-viewer`   | Reader    |

Les règles sont configurées dans `inventories/infra/host_vars/omni01.prod.etsmtl.club.yaml`
(`omni_saml_label_rules`) et appliquées à chaque run Ansible via `omnictl apply`.

`updateoneachlogin: true` — les groupes Authentik sont la source de vérité pour les rôles.
Retirer quelqu'un d'un groupe Authentik révoque son accès à la prochaine connexion.

## Accès initial / utilisateur admin garanti

Le flag `--initial-users=admin@etsmtl.club` dans le docker-compose garantit que cet
utilisateur reçoit le rôle Admin au premier démarrage d'Omni (ou après un reset etcd),
indépendamment des SAMLLabelRules. Il authentifie quand même via SAML.
