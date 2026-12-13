# per-word parameters — say input notation

oz, dec 13 2026: "formalize a notion of being able to include a
specific per-word gap (or speed even) when notating the input. or
just per word parameters. like `word[param1=val1:param2=val2]`"
and "i know speed isn't really a thing yet but it would be cool to
add it in". this is that notation, v1, shared by the say cli and
the web api (one parser, `ransom_note.say.parse_input`).

## grammar

```
input   := chunk (whitespace chunk)*
chunk   := wordish [ "[" params "]" ] [punct]
         | wordish [punct] "[" params "]"
params  := param (":" param)*
param   := name "=" value
```

examples:

```
bitch[gap=0.5] bitch[speed=0.7] bitch[pitch=4]
we[artist=Adele] never love[gap=1.2:speed=0.8] the money[gain=3]
hello,[gap=0.8] water[hold=1.5]
```

rules:

- a param block attaches to the word it touches, no space before
  `[`. `word [gap=0.5]` is an error (a block with no word).
- punctuation may sit on either side of the block — `word,[gap=1]`
  and `word[gap=1],` mean the same thing, and the comma still feeds
  the timing model as before.
- hyphenated words split as always (`well-known` = two tokens);
  a param block on a hyphenated chunk attaches to its **last**
  token: `well-known[gap=1]` puts the gap after "known".
- plain words are unchanged. no escaping in v1: `[` and `]` are
  reserved characters in say input; a stray one is an error, not
  literal text. (the corpus has no bracket words to lose.)
- param names are lowercase; values are plain numbers (no units)
  except `artist`.

## parameters

| name | value | meaning |
|---|---|---|
| `gap` | seconds, −0.5…5 | silence **after** this word, before the next said word. overrides the timing model / constant gap for that one boundary. negative overlaps the next word into this one's tail (renderer crossfades). on the last word it does nothing. |
| `speed` | multiplier, 0.5…2.0 | playback rate of this word: `speed=2` twice as fast, `speed=0.5` half speed. implemented as edl `stretch_ratio = 1/speed` through the selected engine, pitch preserved (rubberband/phasevocoder; ffmpeg engine moves formants as always). |
| `hold` | seconds, 0.05…5 | stretch this word's core to exactly this duration (edl `stretch_to_s`). mutually exclusive with `speed` on the same word. |
| `pitch` | semitones, −12…12 | pitch offset for this word, added to the global `--pitch` and any pitch-vary wobble. |
| `gain` | db, −30…30 | gain for this word (edl `gain_db`), on top of loudness matching. |
| `artist` | name, `_` for spaces | pin this word to that artist: only their instances are candidates. case-insensitive (`artist=tommy_wright_iii`). if that artist has no instance of the word, the word is skipped like any missing word and named in the report — no silent fallback to another voice. |

semantics worth knowing:

- `gap` is after-the-word because that's how you think while
  typing a sentence ("pause here"), even though the edl stores
  gap-before-the-event; the builder translates. if the next word
  is skipped (not in corpus), the gap lands before the next word
  that actually sounds.
- explicit `gap` beats everything for that boundary: timing model,
  punctuation pause, `--gap` offset, speechiness. other boundaries
  are untouched.
- `speed`/`hold` change the word's rendered duration, so the
  following gap is measured from the stretched end.
- params on a skipped word are inert except `artist` (which may be
  *why* it skipped). they are still validated.

## errors

loud, never silent. unknown param, bad/out-of-range value,
duplicate param, empty block, unclosed bracket, block with no
word, `speed`+`hold` together: the whole render refuses with an
error naming the offending token, e.g.
`word-params: unknown param 'gpa' in token 'money[gpa=1]' (known: artist, gain, gap, hold, pitch, speed)`.
cli exits 2; web api returns 400 with the same message. a typo
must never quietly render the un-parameterized sentence.

## not in v1

escaping, per-word engine/crossfade/duck (edl already supports
them; add when wanted), phrase-level blocks, param inheritance
across words, relative values (`gap=+0.2` meaning model+0.2).
