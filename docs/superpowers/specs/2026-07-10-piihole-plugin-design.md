# pii-hole — plugin Claude Code (phase 2)

Date : 2026-07-10
Statut : validé (brainstorming du 2026-07-10)

## Contexte et objectif

Plugin Claude Code, couche de confort et garde-fou au-dessus du proxy pii-hole
(MVP livré, cf. `2026-07-09-pii-hole-design.md`). Il donne trois choses :

- `/piihole:start` : lancer le proxy local et rappeler la configuration.
- `/piihole:status` : voir l'état du proxy et les compteurs d'anonymisation.
- `/piihole:log` : voir dans le terminal les dernières valeurs censurées
  (PII en clair, secrets tronqués), à partir du journal d'audit du proxy.
- un hook DLP (`UserPromptSubmit`) qui bloque un prompt contenant un secret en
  clair **quand le proxy n'est pas là pour l'anonymiser**.

Le plugin ne remplace pas le proxy : le proxy fait l'anonymisation réversible,
le plugin est l'interface + un filet anti-catastrophe.

## Décisions de cadrage

| Sujet | Décision |
|---|---|
| Emplacement | `plugin/` dans le repo pii-hole ; `marketplace.json` reste à la racine du repo |
| Format | Calqué sur green-code : `.claude-plugin/plugin.json`, `hooks/hooks.json`, `skills/<nom>/SKILL.md`, `scripts/*.sh` |
| Nom du plugin | `piihole` (skills invoquées `/piihole:start`, `/piihole:status`) |
| Hook self-contained | `dlp-guard.sh` en bash pur (regex + curl), aucune dépendance au paquet Python `piihole` : le garde-fou marche même sans le proxy installé |
| Détection du hook | Secrets haute confiance uniquement (regex), pas la NER Presidio (impraticable dans un hook, timeout court, faux positifs bloquants) |
| Action du hook | Bloquer (`decision: block`) + message explicatif |
| Portée du hook | Actif seulement si le proxy est down (probe `/health`) ; silencieux si le proxy tourne |
| Licence | MIT (comme le repo) |

## Architecture

```
plugin/
├── .claude-plugin/plugin.json    # métadonnées plugin (name: piihole)
├── hooks/hooks.json              # UserPromptSubmit -> dlp-guard.sh ; SessionStart -> session-start.sh
├── scripts/
│   ├── dlp-guard.sh              # hook DLP : probe proxy, scan secrets, block
│   └── session-start.sh          # notice ambiante au démarrage de session
└── skills/
    ├── start/SKILL.md            # /piihole:start
    ├── status/SKILL.md           # /piihole:status
    └── log/SKILL.md              # /piihole:log
```

### skills/log/SKILL.md — /piihole:log

Instructions pour que Claude :
1. probe `/health` ; si down, dire que le log live est indisponible et pointer la
   base d'audit + le dashboard, puis s'arrêter.
2. `GET /api/events?limit=20` (tableau JSON, plus récent d'abord : `ts`,
   `entity_type`, `value`, `token`, `lang`, `direction`).
3. rendre un tableau : Heure, Type, Valeur, Jeton, Direction.
   - **PII (PERSON, EMAIL_ADDRESS, PHONE_NUMBER, IP_ADDRESS, IBAN_CODE,
     CREDIT_CARD) : valeur en clair** (c'est le but, voir ce qui a été enlevé).
   - **`SECRET` : valeur tronquée** (4 premiers caractères + `…`) pour ne pas
     réexposer clés/tokens/mots de passe dans la conversation.
   - `DETECTION_FAILURE` : événement de bypass, afficher la raison, pas de jeton.
4. tableau vide → rien n'a encore été censuré.
5. finir par l'URL du dashboard.

Ne jamais afficher une valeur `SECRET` complète.

Le `marketplace.json` racine (déjà prévu au MVP) référence ce plugin via
`"source": "./plugin"`, pour `claude plugin marketplace add JeremieSamson/pii-hole`.

## Composants

### dlp-guard.sh — hook UserPromptSubmit

Entrée : JSON du hook sur stdin (champ `.prompt`). Séquence :

1. **Probe proxy** : `curl -s -m 1 http://127.0.0.1:${PIIHOLE_PORT:-8055}/health`.
   Si réponse OK → `exit 0` silencieux (le proxy anonymise déjà).
2. **Scan secrets** du prompt contre les patterns du détecteur Python, pour
   cohérence :
   - `sk-[A-Za-z0-9_-]{16,}` (clés Anthropic/OpenAI)
   - `gh[pousr]_[A-Za-z0-9]{20,}` et `github_pat_[A-Za-z0-9_]{20,}`
   - `AKIA[0-9A-Z]{16}` (AWS)
   - `eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+` (JWT)
   - `password\s*[=:]\s*\S+` (mot de passe en clair)
3. **Secret trouvé** → stdout JSON `{"decision": "block", "reason": "…"}`.
   Le `reason` nomme le type de secret et un extrait tronqué (4 premiers
   caractères + `…`), **jamais** la valeur complète. Il propose : lancer
   `/piihole:start` puis exporter `ANTHROPIC_BASE_URL`, ou reformuler.
4. **Rien trouvé** → `exit 0`.

Le hook ne traite QUE les secrets (pas noms/emails) : le filtrage PII fin est le
job du proxy ; en bash la NER produirait trop de faux positifs bloquants.

Dégradation : si `jq`/`curl` manquent, le hook `exit 0` sans bloquer (ne jamais
casser tous les prompts sur une erreur d'outil). La valeur du secret n'apparaît
jamais dans un log.

### session-start.sh — hook SessionStart

Matcher `startup|clear|compact|resume` (comme green-code). Une ligne discrète :

- proxy up → « pii-hole actif · N valeurs masquées » (lit `/api/stats`).
- proxy down mais `ANTHROPIC_BASE_URL` pointe sur `127.0.0.1:${PIIHOLE_PORT}` →
  avertissement rouge : proxy configuré mais éteint (les requêtes échouent en
  mode strict, ou partent sans filtre selon le client).
- sinon → silencieux (`exit 0`).

Émission via `hookSpecificOutput.additionalContext` + `systemMessage` (motif
green-code).

### skills/start/SKILL.md — /piihole:start

Instructions pour que Claude :
1. probe `/health` ; si up, ne rien lancer, juste confirmer.
2. sinon détecter le lanceur : `command -v piihole` → `nohup piihole serve &` ;
   sinon image Docker `piihole`/`ghcr.io/jeremiesamson/pii-hole` présente →
   `docker run -d -p 127.0.0.1:8055:8055 …`.
3. attendre `/health` = `detector_ready: true` (poll, ~60-90 s au 1er lancement,
   chargement des modèles).
4. rappeler à l'utilisateur d'exporter
   `ANTHROPIC_BASE_URL=http://127.0.0.1:8055` (un skill ne modifie pas l'env du
   shell parent, on le lui dit).
5. donner l'URL du dashboard.
6. si ni CLI ni image : message d'installation (pipx / docker).

### skills/status/SKILL.md — /piihole:status

Instructions pour que Claude :
1. probe `/health` → up/down + `detector_ready`.
2. si up, lire `/api/stats` → total masqué + répartition par type + compteur de
   `DETECTION_FAILURE`.
3. indiquer si `ANTHROPIC_BASE_URL` pointe bien sur le proxy.
4. rappeler l'URL du dashboard.

## Gestion d'erreurs

- Hook : toute erreur d'environnement (jq/curl absent, proxy injoignable,
  timeout) → `exit 0` (fail-open côté hook : ne jamais bloquer les prompts par
  accident). Le hook bloque UNIQUEMENT sur un secret positivement détecté.
- Skills : si le lancement échoue (port occupé, docker indisponible), Claude
  rapporte l'erreur et propose l'alternative, ne laisse pas un état ambigu.
- Aucune valeur de secret/PII n'est jamais écrite dans un log ou un message.

## Tests

Green-code n'a pas de tests, mais `dlp-guard.sh` peut bloquer tous les prompts :
il mérite une couverture ciblée. Suite bash (bats si dispo, sinon script
d'assertions) :

1. secret présent + proxy down → sortie `decision: block`, le reason ne contient
   pas la valeur complète.
2. prompt propre + proxy down → `exit 0`, pas de block.
3. proxy up (mock `/health` via un mini serveur local ou variable d'injection
   d'URL) → `exit 0` silencieux même si un secret est présent.
4. `jq` absent (PATH réduit) → `exit 0`, pas de block.
5. un cas par famille de secret (sk-, ghp_, AKIA, JWT, password=).

Pour rendre le script testable, l'URL de probe est dérivée de
`PIIHOLE_PORT`/`PIIHOLE_HEALTH_URL` (override en test).

## Packaging et publication

- `plugin.json` : `name: piihole`, version `0.1.0`, author, repository, license
  MIT, keywords (`claude-code`, `privacy`, `pii`, `dlp`, `anonymization`).
- `marketplace.json` racine : entrée pointant `"source": "./plugin"`.
- Installation : `claude plugin marketplace add JeremieSamson/pii-hole` puis
  `claude plugin install piihole`.
- Section « Plugin Claude Code » ajoutée au README du repo.

## Hors périmètre (phase 2 plugin)

- Détection NER (noms, emails) dans le hook : c'est le rôle du proxy.
- Config persistante du plugin (fichier de réglages bloc/warn) : YAGNI au v1, le
  comportement est bloquant, la portée est « proxy down ». Réévaluable si besoin.
- Publication PyPI du proxy et article symfolidity : phases distinctes.
- Réécriture du prompt par le hook : impossible (un hook ne peut que bloquer ou
  ajouter du contexte, pas réécrire), d'où le proxy.

## Risques connus

- Un hook `UserPromptSubmit` ne voit que le texte du prompt utilisateur, pas les
  fichiers que Claude lira ensuite : un secret dans un `.env` lu par un outil
  n'est pas couvert par le hook (le proxy, lui, le masque à l'envoi). À dire
  honnêtement dans la doc.
- Regex secrets = faux négatifs possibles (formats non standard). Le hook réduit
  le risque d'un copier-coller malheureux, il ne le supprime pas.
