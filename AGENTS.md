# Working rules for this repository

Phone captions for live theatre, built for Odyssey Theatre (Ottawa). These are the
rules for anyone, person or AI coding helper, who changes the code. Each rule records a
decision made while testing with real staff and audiences, with its date (2026).

The people who run this are theatre staff and volunteers, not programmers. Keep screens
plain, in everyday words, and write any messages to staff the same way.

## What the app does

- Captions are automated. The service listens with Mistral (voxtral-mini-transcribe-realtime-3-0,
  live stream), follows the script and advances the captions. Mistral became the standard on
  10 December ("yes make mistral the standard choice") after the same Molière video
  through both: Mistral missed 9 of 52 lines at first, ElevenLabs 14, and heard far more whole,
  correct French; English (Pyramus and Thisbe) missed 1 of 35. Mistral's paid API does not train on
  the sound and keeps it up to 30 days; the account's training switch is off. Mistral sends pieces
  of words: `WordJoiner` in `app/speech.py` joins them before the follower. ElevenLabs Scribe v3 Live
  (keeps audio, no end date; training switched off on Odyssey's account) and OpenRouter clips stay
  available by setting SPEECH_SERVICE. "Filter background noise" works with ElevenLabs only.
  Human captioning (backup Next) is hidden unless switched on in Settings.
- A phone follows the play that is on: if its own play is not running and exactly one other play
  is, it moves there within about 8 seconds, keeping its language and style (19 November:
  a test phone kept an old production's captions after a new one started).
- When two or more plays are running (4 December: "There may be two demos going on at the
  same time."), the guest language and settings screens show a "Changer de pièce · Change play" link
  to the list of running plays. Plays that are not running never appear (20 November: "the
  performances may be in different theatres!").
- Staff sign-in is a button at the top right of the guest start screens (4 December: the operator missed the
  link at the bottom). The QR code, sign and address use whichever *.odysseytheatre.ca name the setup
  page was opened at; other names fall back to PUBLIC_URL. Odyssey uses cc.odysseytheatre.ca
  (10 December: "we will use cc.odysseytheatre.ca for cname").
- Phones (10 December demo: older, hard-of-hearing guests were confused when the button
  needed scrolling): one decision per screen, button right under the choices. Tap a language (one
  big button each: French and English always, plus any extra columns in the caption table), then
  a text size (Small, Medium, Large; Large by default) with an example line, then Start captions.
  Tips are on the captions screen while waiting.
- The newest caption line always shows in full (10 December: "how do we ensure that even
  large captions can fit on a phone?"). The captions screen is exactly the screen's height; earlier
  lines are dropped from the top first, then only a too-long newest line is shown smaller (not
  below 20 px). Re-fitted when the phone turns. See `fit` in `app/static/phone.js`. Guests see "Captions" / "Sous-titres", not "Script".
- Phones must not machine-translate the page (`translate="no"` and the Google notranslate tag in
  phone.html): a guest who chose French saw English because their phone translated it (10 December).
- AI guesses are off for everyone, hidden on phones and in Advanced settings (10 December:
  "i don't want to offer AI guesses at all at this stage of the app. hide it for everyone including
  settings"). `AI_GUESSES_AVAILABLE = False` in `app/show.py`; the code stays and its test still runs.
  Turning it back on needs the maintainer's decision. What follows describes it for when it returns.
- AI guesses is labelled "AI version · may differ from the script" (18 November),
  filtered for swearing, names and numbers. The language model (OpenRouter, Gemini Flash-Lite
  by default) gets the nearby uploaded lines and their uploaded translations and follows them,
  keeping what the speaker changed ("it should be based on the script but make room for
  variations"; may be a play, sermon or speech). Sending these lines to OpenRouter was approved
  on 18 November.
  Speed (18 November: "maximum accuracy for improved variations"; cost matters less):
  a clear match (`clear_match` in `app/guesses.py`) shows the whole uploaded line at once,
  without the model; otherwise up to 3 model requests run at once and the
  newest answer wins; pieces end at 8 words or a 0.7 s pause; OpenRouter is asked for the
  fastest provider. Phones show one plain line: no quotation marks, labels, colours or
  repeated pieces (18 November: "the AI scripting is very confusing with different
  colours, repetition").
- Delay per stage (speech service, app, phone) is on `/api/timing`; phones send a "shown"
  note used only for this.
- Test record (18 November, to compare runs): `/api/timing` keeps a summary of the last
  6 runs per play; `/api/heard` (signed in, hidden) shows the words the speech service sent and
  each Script move for the current run. Server memory only, cleared at each Start; never on
  staff screens.
- Translation times for model tests: signed in, open `/api/timing` (hidden, not
  linked from any screen; one entry per play, reset at each Start). The server log also records each
  time with the model name. Keep this off staff screens (18 November).
- The translation model can be tried and switched in Settings on the setup page (no redeploy;
  saved in settings.json; blank means TRANSLATE_MODEL). "Try it" shows sample translations only, no
  times, so timing stays on /api/timing (staff asked for an easier switch than environment variables, 18 November).

- Try-it mode (10 December: "i agree with 1"): only with TRY_IT=1, never by accident (a real
  copy whose key is missing must not invent captions). `ScriptReplay` in `app/speech.py` plays back
  the play's own lines at a speaking pace; an empty data folder gets the made-up practice scene
  (`app/samples/red-umbrella.csv`); the setup page shows a Practice mode banner and needs no sound.

- No tutorial video (10 December: "Theatre professionals are suspicious of AI and
  resentful of AI-produced voices"). Instructions are written Help, and later a guide inside the
  app.

- Phones and tablets can't share a page's sound (Chrome on Android refuses screen and tab
  capture). On them the setup page turns off "The video on this page", uses the microphone, keeps
  the video showing so it can be played out loud, and says why (9 December, Pixel 9: the
  video played but "What phones see" never changed). See `CAN_SHARE_TAB` in `app/static/setup.js`.

- Forgotten captions stop by themselves (19 November, after a demo kept running on silence:
  "users will never remember the habit. yes make those safeguards"): after 45 minutes with no words
  heard, or 4 hours in all. Intervals (10 December: the stage manager's laptop runs captions
  unattended): after 3 minutes with no words the app rests, closing the speech service so nothing is
  charged, and wakes by itself when the laptop sends sound again (`_rest`, `_wake`, `WAKE_PEAK` in
  `app/show.py`); phones keep "Live" and the last line. The server closes the sound link with the reason, so the setup page does
  not reconnect, and the reason stays on the status. See `Show.forgotten` and `_watch_forgotten`.
- Sound link (19 November: "Fix all", after a code review): if the link from the setup
  page drops, the page reconnects by itself for up to 2 minutes and the server keeps captions
  going for 20 seconds; Stop ends them at once. Sign-in: 5 wrong passwords in 15 minutes from one
  connection must wait. Pages carry a Content-Security-Policy: no scripts inside pages (use files
  in app/static), no framing by other sites.

## Rules that must not change without the maintainer's decision

- Never advance captions on a clock or a guess. Forward moves need an identifying
  word; big jumps (more than 4 lines) need a second match. See `app/textmatch.py`.
  Finding our place (chosen 18 November: "as automated as possible and
  self-correcting"): with nothing shown yet, or nothing matched for 10 seconds, the whole
  script is searched and the app moves only when two matches agree. See `app/follower.py`.
  Poor sound (18 November, Molière "quite inaccurate, missing many lines"): heard words
  are compared without accents and put right to the nearest script word when close (80%); the
  next 4 lines may be shown on 2 words heard just now, in order, one identifying (further than the
  next line: both 3+ letters, the identifying one 4+), tuned on a real recorded Molière run with
  /api/heard; up to 4 passed-over lines are shown above the new one.
  Settings has "Filter background noise" (ElevenLabs filter_background_audio), off by default.
- Everything phones and the printed sign show before a language is chosen must be in French and
  English (19 November: "all screens must be bilingual before the language is selected").
  A production has an English name (`title`, also used on staff screens) and a French name
  (`title_fr`); phones and the sign show the name only when both are filled in. Staff screens show
  the name in the language the actors speak (the English Molière names were
  "unrecognizable"). An optional author or speaker, in English (`author`) and French (`author_fr`; empty
  uses the other, 21 November: "many authors are different in French and English"), is
  shown in brackets after the title in the same language, before any " – " detail:
  "Le Médecin malgré lui (Molière) – Dario Fo (6 min)". Names in other languages are not
  stored, because no screen shows the play's name after a language is chosen.
- Character names come only from the caption table: a `speaker <language>` column beside each
  language (staff prepare the tables; 21 November: remove the typing boxes). A plain
  `speaker` column is the fallback. The upload check lists each character's names and notes
  missing or mixed names without blocking. Names typed on the setup page before then are used
  until the next upload. See `check_table` and `line_names` in `app/captions.py`.
- A caption table has one or more languages (10 December: "all agencies should be able to
  use one language only including odyssey"). It must include the language the actors speak, because
  captions move by matching their words to that column; every language in the table is needed on
  every line. Refuse otherwise; never fill a missing language by machine translation. With one
  language, phones skip the language screen and show the play's name in that language.
- Phones are read-only and need no sign-in. Everything else needs a sign-in with a user name and
  that role's password (10 December: "we can't use one password for all"; "option a"):
  operator (run captions, choose the play, print the sign, backup Next, sound link), manager (also
  plays, caption uploads, template, the operator password), admin (Odyssey only: also Advanced
  settings, /api/timing, /api/heard, /api/compare, every password). Admin is the server's
  SETUP_PASSWORD; manager and operator passwords are set on /setup/passwords and kept only as
  salted scrypt hashes in passwords.json in the data folder. Changing a password ends that role's
  earlier sign-ins. One operator and one manager password per copy of the app (one copy per
  theatre), covering all its productions. See `needs`, `manager_only`, `admin_only` in
  `app/main.py`. Nothing is trusted because of where it comes from.
- No sound is saved. Scripts live only in the server's data folder, never in Git.
  Test files are made up (`tests/fixtures/`).
- Secrets only in the server's environment settings, never in Git or chat.
- No new paid service, account, data destination or public sharing without
  the theatre's approval.

## Checks

`pip install -r requirements-dev.txt` then `python -m pytest -q`. Stop and
reassess with the maintainer after two failed attempts at the same milestone.

## Odyssey-specific settings

- `OWN_DOMAIN` in `app/main.py` is Odyssey's web address (`.odysseytheatre.ca`). Another theatre
  changes it to its own, or relies on `PUBLIC_URL`.
- The name "Odyssey Theatre" appears in the page headers in `app/static/*.html`.
