# 🚀 Guide de déploiement

Ce dossier regroupe les fichiers utiles pour exécuter **Anonyfiles API** en production.

## 📦 Image Docker

Une `Dockerfile` est disponible à la racine du projet. Elle utilise Python 3.11,
installe les dépendances verrouillées dans `requirements.txt`, installe ensuite
le package depuis `pyproject.toml` sans relancer la résolution, puis lance l'API
avec Uvicorn.

```bash
docker build -t anonyfiles .
docker run -p 8000:8000 anonyfiles
```

L'image API utilise par défaut l'adresse de la connexion pour la limite de
débit. Si elle est derrière un proxy, configurez `FORWARDED_ALLOW_IPS` avec
l'adresse de ce proxy et faites-lui écrire `X-Forwarded-For` à partir de
l'adresse du client qu'il a reçue sur la connexion.

Pour certains hébergeurs (Heroku, Scalingo...), le `Procfile` fournit la commande de démarrage :

```procfile
web: uvicorn anonyfiles_api.api:app --host 0.0.0.0 --port ${PORT:-8000}
```

Cette commande nécessite que la variable d'environnement `PORT` soit définie par la plateforme (Railway le fait automatiquement). À défaut, Uvicorn démarrera sur le port `8000`.

## Docker Compose et proxy hôte

Compose publie nginx sur `127.0.0.1:3000`. Uvicorn accepte l'adresse transmise
par le seul conteneur web, sur `172.30.251.6` par défaut. Si ce réseau entre
en conflit avec votre infrastructure, définissez `ANONYFILES_DOCKER_SUBNET`,
`ANONYFILES_DOCKER_GATEWAY` et `ANONYFILES_DOCKER_WEB_IP` dans le `.env` de
Compose. Choisissez une adresse web dans le sous-réseau et gardez les
adresses basses disponibles pour l'allocation de l'API.

Pour que les clients d'un proxy TLS sur l'hôte aient chacun leur quota,
configurez le proxy hôte pour qu'il écrive `X-Forwarded-For` avec l'adresse
de la connexion cliente. Avec nginx sur l'hôte, ajoutez cette directive à
la `location` qui relaie vers `http://127.0.0.1:3000`.

```nginx
proxy_set_header X-Forwarded-For $remote_addr;
client_max_body_size 201m;
```

Montez ensuite un fichier avec ces directives dans le conteneur web, sous
`/etc/nginx/anonyfiles/real-ip/host.conf`, via un volume en lecture seule.
Utilisez l'adresse exacte sous laquelle nginx voit le proxy hôte, par
exemple la passerelle du réseau Compose sur Docker Engine Linux.

```nginx
set_real_ip_from 172.30.251.1;
real_ip_header X-Forwarded-For;
```

Gardez le port `3000` lié à la boucle locale et réservez l'accès à l'hôte aux
processus de confiance. Tout processus de l'hôte qui peut atteindre nginx
par l'adresse déclarée entre dans ce périmètre. En accès direct, laissez le
fichier facultatif absent pour que nginx construise l'en-tête à partir du
pair TCP.

La limite nginx de 201 Mio concerne le corps de la requête. L'API conserve
sa limite de 100 Mio par fichier par défaut, ce qui permet d'envoyer le
document et son CSV de désanonymisation dans la même requête.

## 🛠️ Service systemd

Le fichier [`anonyfiles-api.service`](anonyfiles-api.service) permet de lancer l'API comme service Linux. Exemple d'installation :

```bash
sudo cp deploy/anonyfiles-api.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now anonyfiles-api.service
```

Les variables d'environnement à définir (dans `/etc/default/anonyfiles-api` par exemple) :

- `ANONYFILES_USER` : utilisateur exécutant le service
- `ANONYFILES_HOME` : chemin du projet
- `ANONYFILES_HOST` : adresse d'écoute (ex. `127.0.0.1`)
- `ANONYFILES_PORT` : port d'écoute (ex. `8000`)
- `ANONYFILES_JOBS_DIR` : répertoire des jobs (défaut `jobs`)
- `ANONYFILES_MAX_UPLOAD_SIZE_MB` : taille max d'un fichier téléversé en Mio (défaut `100`)
- `ANONYFILES_JOB_RETENTION_HOURS` : conservation des jobs avant purge auto, en heures (défaut `1`, `0`=désactivé)
- `ANONYFILES_JOB_PURGE_INTERVAL_MINUTES` : intervalle de balayage de purge (défaut `15`)
- `ANONYFILES_CORS_ORIGINS` : origines autorisées CORS (séparées par des virgules)
- `ANONYFILES_API_KEY` : clé API optionnelle. Si définie, les endpoints de
  traitement exigent `X-API-Key: <clé>` ou `Authorization: Bearer <clé>`.

Les endpoints `/`, `/health`, `/health/spacy`, `/docs` et `/openapi.json`
restent publics pour le monitoring et la découverte. Les uploads, statuts de
jobs, téléchargements de fichiers, annulations/suppressions et WebSocket de
statut sont protégés lorsque `ANONYFILES_API_KEY` est non vide.

## 📦 Déploiement via Nixpacks

Le fichier `nixpacks.toml` décrit les étapes d'installation et la commande de lancement pour [Nixpacks](https://nixpacks.com/).
Il suit la même stratégie que l'image Docker : `requirements.txt` pour les
versions exactes, puis `pip install --no-deps .` pour installer le package local.

```bash
nixpacks build . --name anonyfiles
nixpacks run .
```

Ces commandes créent une image contenant l'API puis la démarrent avec le même ordre que défini dans le `Procfile`. Assurez-vous que la variable `PORT` est disponible dans l'environnement pour que Uvicorn écoute sur le bon port.

## 🚄 Déploiement continu via Railway

Le fichier [`nixpacks.toml`](../nixpacks.toml) est utilisé comme configuration de build
pour le service d'hébergement [Railway](https://railway.app/).
Pour mettre en place un déploiement automatisé :

1. Installer l'outil en ligne de commande Railway :
   ```bash
   npm install -g @railway/cli
   ```
2. Lier le dépôt local au projet Railway existant :
   ```bash
   railway link
   ```
3. Définir les variables d'environnement nécessaires depuis le tableau de bord Railway.
4. Le workflow [`railway.yml`](../.github/workflows/railway.yml) déclenche automatiquement le déploiement à chaque push sur la branche principale.
