# Veille GVA

Alertes Discord pour les avions d'État, militaires, rares, à livrée spéciale, ou d'un modèle inhabituel pour leur compagnie à Genève.

Compte 20 à 30 minutes, de préférence sur un ordinateur.

## 1. Discord

1. Sur Discord, crée un serveur privé rien que pour toi, avec un salon `alertes-gva`.
2. Ouvre **Modifier le salon > Intégrations > Webhooks > Nouveau webhook**, puis **Copier l'URL du webhook**.
3. Sur ton téléphone, règle les notifications du serveur sur **Tous les messages**.

Garde cette URL secrète : quiconque l'a peut écrire dans ton salon.

## 2. Programme des vols (AeroDataBox)

1. Crée un compte sur **rapidapi.com** et cherche **AeroDataBox**.
2. Abonne-toi au plan **Basic à 0 $**. Vérifie qu'il est à 0 $ et sans dépassement facturé avant de valider.
3. Copie ta clé **X-RapidAPI-Key**.

Prends bien RapidAPI : sur API.market, l'offre gratuite est annoncée comme un essai de 7 jours.

## 3. Plans de vol (FlightAware), facultatif

Utile surtout pour les VIP et avions d'État. Crée un compte **AeroAPI Personal** sur flightaware.com et copie la clé.

Au-delà du crédit gratuit mensuel, c'est payant. L'app s'arrête à 800 pages par mois, mais surveille ta consommation sur ton compte le premier mois. Sans cette clé, tout le reste fonctionne.

## 4. GitHub

1. Crée un compte sur **github.com**, puis un nouveau dépôt **public** (les exécutions y sont gratuites ; tes clés restent secrètes).
2. **Add file > Upload files** : dépose `veille.py`, `config.json`, `livrees.csv` et `README.md`.
3. **Add file > Create new file** : comme nom, tape `.github/workflows/veille.yml`, puis colle le contenu du fichier `veille.yml` du zip.
4. **Settings > Secrets and variables > Actions > New repository secret** : ajoute les clés ci-dessous.

| Nom | Valeur |
|---|---|
| `DISCORD_WEBHOOK` | URL du webhook |
| `RAPIDAPI_KEY` | clé AeroDataBox |
| `AEROAPI_KEY` | clé FlightAware (facultatif) |

Ne mets jamais une clé dans un fichier du dépôt, ni dans une conversation.

## 5. Test

Onglet **Actions > Veille GVA > Run workflow**, mode **test**. Tu reçois l'état de chaque source et une alerte d'exemple. Ensuite, tout tourne seul.

## Réglages

- `config.json` > `habitudes` : ce que tu connais déjà, par code IATA. Exemple : `"TK": ["A330"], "EK": ["777"]`. Ces habitudes servent jusqu'à ce que l'app ait appris les vraies (au moins 14 jours et 8 arrivées par compagnie).
- `config.json` > `marge_minutes` : 120 par défaut.
- `config.json` > `types_ignores_icao` : codes des types à ignorer.
- `livrees.csv` : une ligne `immat,livrée` par avion. La liste de départ vient de sources de 2020 à 2026 : certains avions ont pu être repeints ou retirés.

Telegram reste possible : à la place de `DISCORD_WEBHOOK`, ajoute `TELEGRAM_TOKEN` et `TELEGRAM_CHAT_ID`.

## Fonctionnement

- Programme des vols : 48 h à l'avance vers 18 h, puis 12 h à l'avance vers 6 h et 12 h.
- Plans de vol : environ toutes les 2 h, de 5 h à 20 h.
- Direct : toutes les 15 minutes environ, dans un rayon de 250 milles nautiques. GitHub peut prendre du retard.
- L'heure « Vérifié » au bas de chaque alerte indique la fraîcheur de l'info.
- Les jets de particuliers et d'entreprises sont exclus.
- GitHub peut suspendre les tâches planifiées d'un dépôt resté inactif 60 jours : il t'écrit, et tu les réactives dans l'onglet Actions.

Sources : AeroDataBox, FlightAware, Airplanes.live, plane-alert-db, Planespotters.net, Airport-data.com. Usage personnel.
