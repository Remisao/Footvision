# Calibré — Application PWA de pronostics football

Application web installable (**PWA**) qui analyse les matchs de football avec des **probabilités calibrées** et un seuil de recommandation strict (**≥ 80 %**, sinon *« Pas de pari assez fiable »*).

> **Avertissement** : les pronostics sont des estimations statistiques, pas des garanties. Ne misez que ce que vous pouvez perdre.

## Fonctionnalités
- **Recherche d'équipe avec autocomplétion** : affiche les 5 prochains matchs, barres 1/N/2, double chance, Plus/Moins de buts (0.5 à 4.5), BTTS, handicap, tranches de buts, mi-temps/fin de match, corners & cartons (uniquement lorsque les données historiques existent !), top 5 des scores probables, meilleur pari et explication courte.
- **Pari du jour** : sélection maximale de 10 matchs à ≥ 80 % tous marchés confondus, cote combinée totale ≤ 5, affichage honnête de la probabilité réelle du combiné, et version **sécurisée** de 2 à 4 matchs.
- **Statistiques de l'app** : suivi immuable des pronostics figés avant le coup d'envoi, courbe de calibration (annoncé vs réel), réussite par championnat et par type de pari, scores de backtest chronologique (Brier score, log loss).
- **Interface mobile-first** : FR (défaut) / EN (`i18next`), thème sombre/clair, rafraîchissement manuel ou auto (5 min), **mode hors-ligne PWA**.

## Lancer en local (sans clé API grâce au mode démo)

### 1. Backend FastAPI (Python 3.12)
```bash
cd backend
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
- Au premier lancement, la base SQLite locale `data/foot_predictor.db` se remplit avec un jeu de test réaliste (clairement badgé **Mode démo**), entraîne **Dixon-Coles + Elo + LightGBM**, calibre les probabilités et remplit l'historique d'audit.
- Documentation interactive OpenAPI : `http://127.0.0.1:8000/docs`

### 2. Frontend React + Vite + PWA
Dans un second terminal :
```bash
cd frontend
npm install
npm run dev
```
- Ouvre `http://localhost:5173`.

### 3. Vérifier la qualité (tests & backtest)
```bash
cd backend
PYTHONPATH=. .venv/bin/pytest -v
```

### 4. Passer en données réelles
1. Renseigne `FOOTBALL_DATA_API_TOKEN` dans `backend/.env` et mets `AUTO_SEED_DEMO=false`.
2. Lance :
```bash
cd backend
python -m app.jobs.train_models --fetch-csv --seasons 2324 2425 2526 --calibration platt
python -m app.jobs.sync_daily
```

## Déploiement 100 % gratuit
Voir le guide détaillé étape par étape dans [`docs/DEPLOY.md`](docs/DEPLOY.md) (Neon PostgreSQL + GitHub Actions + Render Free + Cloudflare Pages).
