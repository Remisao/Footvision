# Guide de déploiement 100 % gratuit (fin 2026)

Ce guide te permet de mettre **Calibré** en ligne gratuitement sans carte bancaire.

## 1. Base de données PostgreSQL : Neon (Gratuit, 1 Go)
1. Crée un compte sur [neon.tech](https://neon.tech) (sans carte bancaire).
2. Crée un projet (ex. `calibre-football`, région Europe `eu-central-1` si tu es en Europe/Afrique).
3. Copie l'URL de connexion PostgreSQL (`postgresql://USER:PASSWORD@ep-xxx.aws.neon.tech/neondb?sslmode=require`).
4. **Limites honnêtes** : 1 Go de stockage, 100 CU-heures/mois, mise en veille après 5 min (réveil en ~1-2 s). Contrairement à Supabase gratuit, **Neon ne met pas ton projet en pause au bout de 7 jours**.

## 2. Clé API gratuite : football-data.org
1. Inscris-toi sur [football-data.org/client/register](https://www.football-data.org/client/register).
2. Récupère ton token reçu par e-mail.
3. **Limites honnêtes** : 12 compétitions majeures (`PL`, `PD`, `BL1`, `SA`, `FL1`, `ELC`, `DED`, `PPL`, `BSA`, `CL`, `EC`, `WC`), 10 req/min, pas de corners/cartons/blessés/compositions live.

*(Optionnel)* **The Odds API** ([the-odds-api.com](https://the-odds-api.com)) : 500 crédits/mois gratuits. Notre code limite l'usage à 1 crédit/ligue/appel et respecte le plafond `ODDS_API_MONTHLY_BUDGET`.

## 3. Code sur GitHub + Secrets (pour les tâches planifiées)
1. Pousse ce dépôt sur GitHub (dépôt **public** = minutes GitHub Actions illimitées gratuites ; privé = 2 000 min/mois).
2. **Important** : vérifie qu'aucun fichier `.env` n'est envoyé (déjà bloqué par `.gitignore`).
3. Dans GitHub → *Settings* → *Secrets and variables* → *Actions* → *New repository secret*, ajoute :
   - `DATABASE_URL` : l'URL Neon.
   - `FOOTBALL_DATA_API_TOKEN` : ton token football-data.org.
   - `ODDS_API_KEY` : *(optionnel)* ta clé The Odds API.
4. Va dans l'onglet **Actions** et lance manuellement une première fois :
   - `Ré-entraînement hebdomadaire ML` (importe les CSV `football-data.co.uk` + entraîne le modèle).
   - `Collecte quotidienne & pronostics` (récupère les matchs à venir + météo + fige les pronostics).

## 4. Backend FastAPI : Render Free
1. Crée un compte sur [render.com](https://render.com) (sans carte bancaire).
2. Clique sur **New** → **Blueprint** (ou **Web Service** relié au dossier `backend/`, runtime **Docker**, plan **Free**).
3. Renseigne les variables d'environnement dans le dashboard Render :
   - `DATABASE_URL` = URL Neon
   - `FOOTBALL_DATA_API_TOKEN` = ton token
   - `AUTO_SEED_DEMO` = `false` (si tu as déjà lancé GitHub Actions) ou `true` pour tester d'abord
   - `CORS_ORIGINS` = `https://ton-app.pages.dev` *(tu mettras l'URL exacte après l'étape 5)*
4. Déploie et note l'URL publique (ex. `https://calibre-football-api.onrender.com`). La doc OpenAPI sera disponible sur `/docs`.
5. **Limites honnêtes** : 512 Mo de RAM, 0.1 CPU, **mise en veille après 15 min d'inactivité** (~50 s pour se réveiller au 1er appel — notre interface affiche un message d'attente clair).

## 5. Frontend PWA : Cloudflare Pages
1. Crée un compte sur [dash.cloudflare.com](https://dash.cloudflare.com).
2. *Workers & Pages* → *Create* → *Pages* → *Connect to Git*.
3. Paramètres de build :
   - **Root directory** : `frontend`
   - **Build command** : `npm run build`
   - **Build output directory** : `dist`
4. Ajoute **une seule** variable d'environnement publique :
   - `VITE_API_BASE_URL` = `https://calibre-football-api.onrender.com`
   - *(Rappel sécurité : ne mets JAMAIS `FOOTBALL_DATA_API_TOKEN`, `ODDS_API_KEY` ou `ANTHROPIC_API_KEY` dans Cloudflare Pages !)*
5. Déploie ! Retourne ensuite sur Render pour mettre l'URL `https://xxx.pages.dev` dans `CORS_ORIGINS`.
6. **Limites honnêtes** : bande passante illimitée, 500 builds/mois, usage commercial autorisé.

## 6. Installer en PWA sur téléphone / ordinateur
- Sur Android (Chrome) : ouvre l'URL → menu `⋮` → *Installer l'application* (ou bouton *Installer l'app* dans l'en-tête).
- Sur iOS (Safari) : bouton *Partager* → *Sur l'écran d'accueil*.
- Les derniers pronostics consultés restent lisibles **hors-ligne** grâce au Service Worker (`vite-plugin-pwa`).

## Ce qui reste payant ou impossible gratuitement
- **Blessés, suspendus et compositions probables** temps réel multi-ligues.
- **xG officiel Opta/StatsBomb** et flux live exhaustif Afrique / Asie / Amériques.
- **API Claude** (facturée à l'usage — l'app utilise un générateur d'explications déterministe gratuit par défaut).
- **Render toujours allumé** (7 \$/mois si tu veux supprimer le réveil de 50 s).
