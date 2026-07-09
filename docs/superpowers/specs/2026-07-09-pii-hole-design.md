# pii-hole — Design MVP

Date : 2026-07-09
Statut : validé (brainstorming du 2026-07-09)

## Contexte et objectif

pii-hole est un proxy local open source d'anonymisation de données personnelles (PII)
et de secrets, placé entre un client LLM (Claude Code, Open WebUI, LibreChat, SDK)
et l'API du provider (Anthropic au MVP). Positionnement : « un Pi-hole pour vos
prompts IA », auto-hébergé, installable en quelques minutes.

Le modèle ne voit jamais les vraies valeurs : elles sont remplacées par des jetons
avant l'envoi et restaurées dans la réponse. Une trace locale complète de ce qui a
été masqué est conservée (journal d'audit + dashboard).

Livrables associés (hors MVP) : plugin Claude Code (phase 2), article symfolidity
FR/EN (phase 3).

## Décisions de cadrage

| Sujet | Décision |
|---|---|
| Nom | `pii-hole` (repo GitHub), paquet PyPI `piihole`. Dispos vérifiées le 2026-07-09 |
| Licence | MIT |
| Langues de détection | FR + EN dès le MVP (spaCy `fr_core_news_lg` + `en_core_web_lg`) |
| Entités | PERSON, EMAIL_ADDRESS, PHONE_NUMBER, IP_ADDRESS, IBAN_CODE, CREDIT_CARD + secrets custom (clés API `sk-*`, `ghp_*`, `AKIA*`, JWT, mots de passe). Exclus : LOCATION, DATE_TIME (faux positifs, dégrade le raisonnement du LLM) |
| Journal d'audit | Valeurs complètes en SQLite locale, permissions 600, rétention configurable |
| Consultation | Mini dashboard web servi par le proxy (style query log Pi-hole) |
| Mode panne | Fail-open par défaut (la requête part en clair + warning visible), flag `PIIHOLE_STRICT=1` pour bloquer en 503 |
| Architecture | Monolithe FastAPI, un seul container |

## Architecture

```
Client (Claude Code, Open WebUI, SDK...)
        |  ANTHROPIC_BASE_URL=http://127.0.0.1:8055
        v
+-----------------------------+
|          pii-hole           |
|  FastAPI                    |
|   |- detector  (Presidio)   |
|   |- mapping   (mémoire)    |
|   |- stream    (SSE detok)  |
|   |- audit     (SQLite)     |
|   |- dashboard (HTML/JS)    |
+-----------------------------+
        |
        v
  api.anthropic.com (configurable)
```

Un seul process Python. Pas de scale horizontal au MVP (mapping en mémoire) :
cible = poste individuel ou petite équipe derrière une instance.

## Composants

### proxy.py — routes et forwarding

- Écoute sur `127.0.0.1:8055` (host/port configurables).
- `POST /v1/messages` : chemin filtré (anonymisation aller, dé-tokenisation
  retour, streaming et non-streaming).
- `POST /v1/messages/count_tokens` : même anonymisation aller (audit,
  fail-open/strict, timeout) ; la réponse (comptes de tokens) est relayée telle
  quelle, sans dé-tokenisation.
- Tout autre chemin `/v1/*` : pass-through transparent.
- `GET /dashboard` + `GET /api/stats`, `GET /api/events` : consultation locale.
- `GET /health` : liveness (modèles chargés ou non).
- Headers forwardés tels quels, `x-api-key` jamais stocké ni loggé.
- Erreurs upstream (429, 529...) relayées sans retry côté proxy.

### detector.py — détection FR + EN + secrets

- Presidio Analyzer avec deux `NlpEngine` spaCy (`fr_core_news_lg`, `en_core_web_lg`).
- Chaque texte est analysé dans les deux langues, résultats fusionnés ; en cas de
  chevauchement de spans, les spans sont fusionnés sur l'union de leurs étendues,
  le type d'entité et le token étant repris du span le mieux scoré.
- Recognizers regex custom pour les secrets : clés Anthropic/OpenAI (`sk-*`),
  GitHub (`ghp_*`, `github_pat_*`), AWS (`AKIA*` + secret key), JWT
  (`eyJ*.eyJ*.*`), URL avec credentials, patterns type `password=`.
- Périmètre anonymisé dans le body : blocs texte de `messages[].content`
  (y compris `tool_result`), et `system`.
- Timeout de détection : `PIIHOLE_DETECTION_TIMEOUT` (2 s par défaut) par requête
  (déclenche le mode panne).
- Cache d'analyse en mémoire par texte exact : les spans détectés sont mémorisés
  et rejoués via le vault courant, un historique déjà vu ne repasse pas dans le NER.

### mapping.py — jetons déterministes

- Format de jeton : `[PERSON_1]`, `[EMAIL_2]`... (crochets : bien préservés par
  les LLM, pas confondus avec du HTML).
- Mapping **par valeur**, global au process : une même valeur reçoit toujours le
  même jeton pendant la vie du process. Comme les clients renvoient tout
  l'historique à chaque requête, la ré-anonymisation est identique à chaque tour
  et la conversation reste cohérente pour le modèle sans notion de session.
- Structure en mémoire (dict valeur → jeton + index par type). Perdu au restart :
  acceptable, une nouvelle conversation régénère des jetons stables.

### stream.py — dé-tokenisation SSE

- Réponse non-streaming : remplacement jetons → valeurs dans les blocs `text`,
  `thinking` (champ `thinking`) et `tool_use` (toutes les chaînes de `input`,
  dicts et listes imbriqués compris).
- Réponse streaming : buffer glissant sur les événements `content_block_delta`
  (`text_delta`, `thinking_delta` et `input_json_delta` via `partial_json`,
  valeurs ré-échappées JSON) ; si la fin d'un chunk peut être un début de jeton
  (ex. `[PER`), on retient ce suffixe jusqu'au chunk suivant. Relâche immédiate
  dès que le doute est levé. Un buffer indépendant par index de bloc.
- Cas limites couverts : jeton à cheval sur deux chunks, jeton en tout début et
  toute fin de flux, faux départ (`[Note` qui n'est pas un jeton), fin de flux
  avec suffixe en attente (flush).

### audit.py — journal local (trace demandée)

- SQLite (`aiosqlite`), une ligne par anonymisation : `ts`, `request_id`,
  `entity_type`, `value` (valeur réelle), `token`, `lang`, `direction`
  (`request` = valeur masquée à l'aller, `response` = jeton restauré au retour ;
  une ligne par occurrence restaurée, `lang` nul côté `response`, journalisée au
  fil de l'eau en streaming).
- Événements spéciaux : `DETECTION_FAILURE` (mode panne), `PURGE`.
- Fichier créé `chmod 600`, chemin configurable, monté en volume Docker
  (jamais dans l'image). Le README avertit que ce fichier est lui-même sensible.
- Purge automatique au démarrage + quotidienne selon `PIIHOLE_RETENTION_DAYS`.

### dashboard/ — query log façon Pi-hole

- HTML/CSS/JS vanilla, zéro build front, servi par FastAPI.
- Contenu : compteurs par type d'entité, total masqué / total requêtes,
  dernières anonymisations (table paginée), compteur `DETECTION_FAILURE` en rouge.
- Lecture seule au MVP (pas de purge ni config depuis l'UI).
- Accessible uniquement en local (bind 127.0.0.1 par défaut).

## Gestion d'erreurs

- **Détection en panne** (exception Presidio, timeout, modèle non chargé) :
  - défaut **fail-open** : la requête part en clair, ligne `DETECTION_FAILURE`
    dans l'audit, header `X-Piihole-Bypassed: true` sur la réponse, compteur
    rouge sur le dashboard ;
  - `PIIHOLE_STRICT=1` : 503 avec message explicite, rien ne part.
- **Upstream en erreur** : status et body relayés tels quels, pas de retry.
- **Dé-tokenisation** : ne peut pas échouer structurellement (remplacement de
  chaînes) ; un jeton inconnu dans la réponse est laissé tel quel et loggé.

## Configuration (env vars uniquement)

| Variable | Défaut | Rôle |
|---|---|---|
| `PIIHOLE_UPSTREAM` | `https://api.anthropic.com` | API cible |
| `PIIHOLE_HOST` / `PIIHOLE_PORT` | `127.0.0.1` / `8055` | bind |
| `PIIHOLE_STRICT` | `0` | fail-closed si `1` |
| `PIIHOLE_DB_PATH` | `./piihole.db` | journal d'audit |
| `PIIHOLE_RETENTION_DAYS` | `30` | purge du journal |
| `PIIHOLE_LANGUAGES` | `fr,en` | analyzers chargés |
| `PIIHOLE_DETECTION_TIMEOUT` | `2.0` | timeout de détection (secondes) avant mode panne |
| `PIIHOLE_ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | headers Host acceptés (+ `PIIHOLE_HOST`), garde anti DNS-rebinding |

## Tests (pytest, upstream mocké avec respx)

1. **detector** : détection FR (noms, téléphones format français), EN, secrets
   (une clé de chaque famille), faux positifs connus (mots capitalisés en début
   de phrase, versions type `v1.2.3` non détectées comme téléphone).
2. **mapping** : déterminisme (même valeur → même jeton), historique complet
   ré-anonymisé identique sur 3 tours simulés, indices par type.
3. **stream** : jeton coupé entre deux chunks, jeton en début/fin de flux,
   faux départ non-jeton, flush de fin de flux.
4. **proxy** (intégration) : requête `/v1/messages` bout en bout avec upstream
   mocké, streaming et non-streaming, pass-through des autres routes,
   mode panne fail-open et strict.

Aucun appel réel à Anthropic dans la suite.

## Packaging et repo

```
pii-hole/
├── src/piihole/
│   ├── proxy.py
│   ├── detector.py
│   ├── mapping.py
│   ├── stream.py
│   ├── audit.py
│   └── dashboard/
├── tests/
├── plugin/                        # phase 2 (plugin Claude Code)
├── .claude-plugin/marketplace.json
├── Dockerfile                     # python slim + modèles spaCy embarqués
├── docker-compose.yml
├── .github/workflows/             # CI tests + publish GHCR/PyPI sur tag
├── pyproject.toml                 # paquet piihole, CLI `piihole serve`
├── LICENSE                        # MIT
└── README.md                      # anglais, GIF dashboard
```

- Hébergement : GitHub (projet open source publié), compte JeremieSamson.
- Image Docker : ~2 Go à cause des deux modèles spaCy `lg` (~1,5 Go de RAM à
  chaud). Assumé et documenté dans le README ; les modèles `md` sont possibles
  en alternative documentée pour les machines contraintes.

## Phasage

1. **MVP (ce spec)** : proxy + détection + mapping + streaming + audit +
   dashboard + tests + Docker/compose + CI.
2. **Phase 2** : plugin Claude Code (`/piihole:start`, `/piihole:status`, hook
   `UserPromptSubmit` DLP en garde-fou), publication PyPI, README finalisé.
3. **Phase 3** : article symfolidity FR/EN (« Anonymiser ses prompts Claude Code
   avec un proxy PII auto-hébergé »), promotion.

## Hors périmètre MVP (explicitement)

- Multi-provider (OpenAI, Mistral, Gemini) : l'architecture le permet
  (pass-through + périmètre d'anonymisation par format d'API), mais seul le
  format Anthropic Messages est géré au MVP.
- Pseudonymes plausibles (remplacer « Paris » par une autre ville) : jetons
  opaques uniquement.
- Redis / scale horizontal, authentification du dashboard, UI de configuration.
- Détection au-delà de FR/EN.

## Risques connus

- **Faux négatifs NER** : aucun NER ne détecte 100 % des PII. Le README et
  l'article doivent être honnêtes : pii-hole réduit l'exposition, il ne la
  garantit pas nulle.
- **Jetons altérés par le LLM** (réécriture `[PERSON_1]` → `[PERSON 1]`) :
  toléré au MVP, le jeton non résolu reste visible et loggé ; à mesurer en usage
  réel avant de complexifier.
- **Latence** : détection double langue sur gros historiques ; le mapping
  déterministe permet de mettre en cache l'anonymisation des messages déjà vus
  (optimisation prévue dans le design de `mapping.py`, à activer si besoin).
