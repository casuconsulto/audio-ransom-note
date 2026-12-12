# audio ransom note

a vocal splice engine: a database of vocal stems chopped — non-destructively,
as offset ranges — into phrases and words, so new vocal performances can be
assembled over other music.

two modes, one database:

- **phrase mode** — dialogue mashups. a host song stays musically intact; an
  intruder singer answers, contradicts, and derails it line by line, spliced
  onto the host's grid. first test case: "rolling in the deep" (Adele) x
  "creep" (Radiohead) — "we could have had it all" / "but i'm a creep".
- **ransom mode** — type a sentence, get it performed word by word by different
  singers, magazine cut-out style. pitch and timing align to the host;
  timbre, reverb, and era mismatch is the aesthetic and stays.

the matcher proposes splices that fit musically (prosody, pitch, duration,
energy) and rhetorically (answer, contradiction, callback); oz auditions them
in context and curates. verdicts teach the matcher taste. the curation loop is
arguably the real product.

status: spec v0, discussion stage, no engine code yet. see [SPEC.md](SPEC.md).

no audio lives in this repo — no stems, no renders, no commercial lyric sheets.
code, spec, tests, and synthetic fixtures only. stems and the database stay on
oz's machines; commercial material is private-generation only by design
(SPEC.md §11).

sibling idea, kept in the spec: "roland in the deep" — a cover made only with
Roland instruments named letters-dash-numbers (tb-303, tr-808, sh-101, d-50,
vp-330, re-201). boss pedals don't say Roland, so they're out.
