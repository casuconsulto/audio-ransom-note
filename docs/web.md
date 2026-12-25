# ransom web — architecture note

oz, dec 12 2026: "i need a way to use the driver lol. this needs a
web interface at ransom.casuconsulto.click (and a preview variant
too)."

## shape

```
phone browser
  -> caddy (cloudzy box, tls)
       ransom.casuconsulto.click          \
       ransom.preview.casuconsulto.click   > reverse_proxy 127.0.0.1:8077
  -> web/server.py (stdlib http, systemd unit ransom.service;
       also a lazy-python-host tenant via web/tenant.py, cap 40mb)
       api only: auth, shell, coverage/flag/corpus reads.
       say spawns web/render_worker.py (K subprocess, one at a
       time via flock) — choose+render+numpy live there and exit
       with it, so the api footprint is not the largest render
       ever (one-box wave 3; chunked dsp, MALLOC_ARENA_MAX=2)
       ransom.db + blobs/ + renders/ live in /srv/projects/ransom
```

one service, two vhosts. preview is not a separate build: the same
service answers both names, and the ui shows the pink preview pill
when the hostname contains `.preview.`. that keeps "preview" honest
as an address, not a second copy of a 931mb corpus. deploys go
through the deployment driver service channel (manifest in
deploy-budget registry.json, slug `ransom`); the deploy token is
served at `/.deploy-token` and verified at the preview host.

why not vercel: say/render need ransom.db, the blob store, and
ffmpeg with the rubberband filter. the cloudzy box already has
ffmpeg+rubberband; python3-numpy + python3-yaml were apt-installed
dec 12 2026 for this service. renders are serialized behind a lock
(1gb ram box) and cached by edl hash in renders/.

## access model

all corpus material is `private_only` (spec §11), so this must not
be a public jukebox:

- public: `/` shell, `/og-image.png`, `/health`, `/.deploy-token`
  (link previews work; nothing plays, no vocabulary leaks).
- gated: `/api/say`, `/api/coverage`, `/renders/<hash>.wav` —
  401 without a session cookie.
- `POST /api/auth` checks the passcode against
  `RANSOM_PASSCODE_HASH` (sha256 hex, same passcode as oz's other
  properties; hash lives in the box `.env` written by the driver
  from `~/.config/ransom/passcode-hash`, never in git) or
  `RANSOM_GUEST_PASSCODE_HASH` (a second, separately revocable
  passcode oz can hand out — dec 13 2026, one for his child;
  hash from `~/.config/ransom/guest-passcode-hash`, revoke by
  dropping that env entry and redeploying). session is
  a stateless signed-expiry cookie, 30 days, httponly/secure/lax.
  login failures rate-limited per ip.
- the login form follows the bitwarden rule: no
  `autocomplete="off"`, password field
  `autocomplete="current-password"`, hidden username `oz`. bitwarden
  autofill works when bitwarden itself detects+saves on first
  login — oz logs in once manually per property, lets it save.

## corpus sync (data, not deploy)

db + blobs are data and never ride a deploy sync set. sync from
the vm after ingest grows the corpus (content-addressed blobs make
rsync incremental):

```
cd ~/workspace/audio-ransom-note
rsync -az -e "ssh -i /home/hatch/.ssh/id_ed25519 -o IdentitiesOnly=yes -o ProxyCommand=none -p 22" \
  ransom.db tacitus@cloud.casuconsulto.click:/srv/projects/ransom/
rsync -az -e "ssh -i /home/hatch/.ssh/id_ed25519 -o IdentitiesOnly=yes -o ProxyCommand=none -p 22" \
  blobs/ tacitus@cloud.casuconsulto.click:/srv/projects/ransom/blobs/
```

note: the service writes edl rows into its copy of ransom.db on
each render; a corpus sync overwrites that copy. edl history on
the box is disposable cache, the vm db is canonical.

## api

- `GET /api/me` -> `{authed}`
- `POST /api/auth {passcode}` -> session cookie | 401 | 429
- `POST /api/logout`
- `POST /api/say {text, gap, pitch, pitch_vary, seed, engine, artist}`
  -> `{audio_url, duration_s, coverage_pct, said, total, skipped,
  words:[{token, skipped, artist, song, confidence}]}`.
  missing words silently skipped in audio, named in the payload.
- `GET /api/coverage` -> coverage_stats json (unique words,
  distribution, per-artist, core-english probe + missing list).

## owed checks

- oz iphone tap-through + bitwarden first-login save.
- prod dns: ransom.casuconsulto.click A -> box ip via porkbun;
  until then only the preview vhost resolves (wildcard dns).

## api host + env override (dec 13, 2026)

oz: content served via an api on api.casuconsulto.click, and
`?env=preview` must work on canonical. shape now:

- `api.casuconsulto.click/ransom/*` and `/ransom-preview/*` are
  caddy `handle_path` routes on the ec2 box proxying (prefix
  stripped) to the cloudzy ransom service prod/preview vhosts.
  the backend/corpus stay on cloudzy; the api host is the public
  content address.
- the canonical page is a shell: its js calls the api host
  (`/ransom`, or `/ransom-preview` in preview mode) with
  `credentials: include`. server answers credentialed cors for
  exactly the two ransom origins.
- env override follows the site toggle contract: `?env=preview|prod`
  sticks via `casu-env-ransom` cookie (30d), `?env=clear` drops it,
  precedence query > cookie > preview hostname > prod, responses
  carry `x-served-from` + `x-env-source`, pink pill shows in
  preview mode and tap clears. still one backend behind both
  modes — a second preview instance is the owed phase-5 slice.

## word-instance feedback flags (dec 13, 2026)

oz: a sample that doesn't say the word (tommy wright iii "bitch")
kept getting picked — flag it from the render report and weight
against it. shape:

- each said-word row in the report has a `flag` button (44px tap
  target); tap posts `POST /api/flag {word_id, verdict:"wrong"}`
  (authed, 401 without session), row shows `flagged`, no reload.
  `/api/say` words[] carry `word_id` + `flagged_fallback`.
- verdicts: `wrong` (hard exclusion while any unflagged instance
  exists; if all instances are wrong, least-flagged fallback,
  marked in the report), `cut_off` (-0.35), `great` (+0.15).
  append-only rows, latest verdict per instance is effective.
  only `wrong` has ui so far; the others are api-ready.
- storage: `flags.db` beside the *resolved* ransom.db, never
  inside it — corpus sync replaces the box ransom.db vm -> box, so
  flags in ransom.db would be clobbered. sync-corpus.sh and driver
  deploy sets never touch flags.db; preview shares prod's via the
  corpus symlink resolution; sync pulls box flags back and merges
  (union by row id) into the vm copy for cli ranking + backup.
  see ransom_note/flags.py.

## service token (mu /ransom, dec 14 2026)

server-to-server callers (mu, the gigglebitch discord bot) cannot hold
a browser session, so `/api/say`, `/api/coverage`, `/api/corpus`, and
`/renders/*.wav` also accept a shared secret: header
`X-Ransom-Service-Token` (or `Authorization: Bearer`), compared
constant-time against `RANSOM_SERVICE_TOKEN` in the service env
(mode 600, value never in git/logs). unset env = service auth
disabled, deploying the code alone opens nothing. browser session
auth is unchanged. `/api/flag` stays session-only — the bot renders,
it does not curate. service renders are rate-capped at 30/min
(sliding window, 429 past it) on top of the one-render-at-a-time
lock. rotate by changing the env value on both boxes and restarting
both services.
