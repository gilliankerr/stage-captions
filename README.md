# Stage captions

Live captions for theatre, on phones and screens.

Live captions on audience members' own phones, in one or more languages. Built by and
for [Odyssey Theatre](https://odysseytheatre.ca), an outdoor professional theatre company
in Ottawa, Canada. *[Version française : LISEZ-MOI](README.fr.md)*

Guests scan a QR code, pick their language and text size, and read the lines on their
phone as the actors speak them. No app to install, no account, nothing to buy.

| Guests choose a language | The captions | The printed QR sign |
| --- | --- | --- |
| ![Phone: choose a language](docs/screenshots/phone-choose-language.png) | ![Phone: captions](docs/screenshots/phone-captions.png) | ![QR sign](docs/screenshots/qr-sign.png) |

> **Pilot software, offered as is.** Odyssey Theatre is testing this in 2026 and 2027. It
> has been used in demonstrations and on recordings of stage performances, not yet through
> a full run of live shows. There is no guarantee and no support. Test each production at
> a rehearsal before offering captions to an audience.

**You are welcome to try it, take it apart and build on it.**

## How it works

1. **Before the show**, the theatre's manager uploads the script as a table: one row per
   line, one column per language.
2. **During the show**, the stage manager's laptop sends the sound from the sound desk or a
   stage microphone to the server. A speech-to-text service turns it into words.
3. **The app follows the script.** It compares the words it hears with the uploaded lines
   and moves forward only when it is sure where the actors are. It never moves on a timer
   or a guess: if the sound is poor, captions wait rather than jump ahead. Actors who skip
   lines are found again automatically.
4. **Phones show the current line** in each guest's language, in large type.

Because the captions are the uploaded script, the wording and translations are exactly
what the theatre approved. Nothing is machine-translated.

![The setup page during practice mode](docs/screenshots/setup-page.png)

## Try it on your own computer, free

Practice mode needs no speech-service account and costs nothing. It doesn't listen: it
plays back a made-up scene's own lines, so you can watch captions move on your phone.

You need [Python](https://www.python.org/downloads/) 3.12 or newer.

1. Download this repository (green **Code** button, then **Download ZIP**) and unzip it.
2. Open a terminal in the folder and install what it needs:

   ```
   python -m venv .venv
   .venv/bin/pip install -r requirements.txt        (Mac or Linux)
   .venv\Scripts\pip install -r requirements.txt    (Windows)
   ```

3. Start it in practice mode, with an admin password of your choice (at least 10 characters):

   Mac or Linux:
   ```
   TRY_IT=1 SETUP_PASSWORD=try-it-out-123 DATA_DIR=./data INSECURE_COOKIES=1 .venv/bin/python -m app.main
   ```

   Windows (PowerShell):
   ```
   $env:TRY_IT="1"; $env:SETUP_PASSWORD="try-it-out-123"; $env:DATA_DIR="./data"; $env:INSECURE_COOKIES="1"
   .venv\Scripts\python -m app.main
   ```

4. Open <http://localhost:8080/setup>, choose the role **Admin** and type your password.
5. Press **Start captions**.
6. Open <http://localhost:8080> in another window, or on a phone on the same Wi-Fi (use your
   computer's address instead of `localhost`), choose a language and watch the scene.

To hear real speech instead, leave out `TRY_IT=1` and add a speech key, for example
`MISTRAL_API_KEY=your-key`. Then play a video or speak into the microphone.

## What a theatre needs

- **A sound desk or stage microphone** that can be connected to the laptop. A laptop's
  built-in microphone is not good enough in a theatre. Send the laptop **the actors' voices
  only**: a separate mix (an "aux send") of the actors' microphones, without music, sound
  effects or audience noise. Those make captions less accurate and cost listening time.
- **A laptop with Google Chrome or Microsoft Edge** and reliable internet during the show.
  This can be the stage manager's own Mac: captions run in the background.
- **The script as a spreadsheet**, one row per line, in the language or languages to offer.
- **The right to use the script** and any translations this way.
- **A server** that can run a Docker container (Odyssey uses [Elestio](https://elest.io),
  about US$11 to $21 a month), and **a speech-to-text account**: [Mistral](https://mistral.ai)
  by default (about US$0.48 an hour of listening in December 2026), or ElevenLabs.

## Who signs in

Guests never sign in. Staff choose a **role** and type that role's password:

| Role | Can do |
| --- | --- |
| Operator | Run the captions during the show, print the QR sign |
| Manager | Also add plays, upload caption tables, set the operator password |
| Admin | Also advanced settings and every password (the server's `SETUP_PASSWORD`) |

The admin sets the manager and operator passwords on the **Passwords** page. They are
stored only in scrambled form. Changing one signs out everyone using the old one.

## Caption tables

One row per line, as Excel (.xlsx) or CSV. Save CSV files as **CSV UTF-8** so accents and
other alphabets survive.

| Column | What goes in it |
| --- | --- |
| `Français`, `English`, `Español`, `中文`, `العربية`… | The line in that language. One language is enough. Right-to-left languages work. |
| `speaker Français`, `speaker English`… | Optional: the character's name in that language |
| `speaker` | Optional: one name used for any language without its own name column |

Two rules: the table must include **the language the actors speak** (the app follows them
by matching their words to that column), and **every language in the table must be filled
in on every line** (the app never fills a gap by machine translation). With one language,
guests skip the language choice. A blank template is on the **Productions and captions** page.

## Intervals and forgotten laptops

After about 3 minutes with no words, the app rests: it stops sending sound to the speech
service, so nothing is charged, and starts again by itself when sound returns. Guests'
phones keep the last line. If nobody presses Stop, captions end by themselves after 45
minutes of silence, or 4 hours in all.

## Putting it on a server

The repository includes a `Dockerfile` and `docker-compose.yml`.

1. Copy `.env.example` to `.env` and fill in the settings below. **Never put real keys or
   passwords in Git.** On Elestio, type them in the pipeline's environment variables instead.
2. In `docker-compose.yml`, the line `"172.17.0.1:8080:8080"` suits Elestio. On another host,
   change it to `"8080:8080"` and put the server behind HTTPS (for example Caddy or nginx).
   Browsers only share sound over HTTPS.
3. Run `docker compose up -d --build`.

Plays, caption tables and the manager and operator passwords are kept in the `data` folder
on the server. Back it up. Odyssey runs **one copy of the app per theatre**, each with its
own address, passwords and plays.

### Settings

| Name | What it is |
| --- | --- |
| `SETUP_PASSWORD` | The admin password (at least 10 characters) |
| `SESSION_SECRET` | Any long random text; keeps people signed in after a restart |
| `PUBLIC_URL` | The address guests use, for the QR code, for example `https://captions.example.org` |
| `THEATRE_NAME` | The name shown on every screen and the sign (the admin can also change it in the app) |
| `OWN_DOMAIN` | Optional: your domain, so any of its addresses works for the QR code (default `odysseytheatre.ca`) |
| `SPEECH_SERVICE` | `mistral` (default), `elevenlabs` or `openrouter` |
| `MISTRAL_API_KEY` | Key for Mistral speech-to-text (use Mistral's paid "Scale" API plan) |
| `MISTRAL_STT_MODEL` | Optional; default `voxtral-mini-transcribe-realtime-3-0` |
| `ELEVENLABS_API_KEY` | Only if `SPEECH_SERVICE=elevenlabs` |
| `TRY_IT` | `1` for practice mode only. Never set it on a server used for real shows. |

## Where sound and text go

- The laptop sends the stage sound to the server, which passes it to the speech service.
  **This app records and saves no sound.** Mistral's paid API does not use the sound for
  training and keeps it for up to 30 days to check for abuse (its free plan may use it for
  training). ElevenLabs keeps what it receives, and may use it to train its AI unless the
  account owner turns that off. Check the policy of whichever service you choose.
- Phones receive only caption text. Guests need no account, and the app collects nothing
  about them.
- Scripts and translations stay on your server, never in this repository.
- The code includes an experimental "AI guesses" feature that translates what was heard
  with a language model. It is switched off (`AI_GUESSES_AVAILABLE` in `app/show.py`).

## Pages

| Address | Who | What |
| --- | --- | --- |
| `/` | Guests | The phone captions (no sign-in) |
| `/setup` (also `/staff`) | Operator | Run a show: sound, Start captions, QR code |
| `/setup/sign` | Operator | Printable QR sign |
| `/setup/captions` | Manager | Add plays and upload caption tables |
| `/setup/passwords` | Manager, admin | Set passwords |
| `/help` | Everyone | Step-by-step instructions |
| `/next` | Operator | Manual Next and Back, if switched on in advanced settings |

## Ideas to play with

- **Run it with your own scene.** Make a small caption table, read it aloud with a speech
  key set, and watch the captions follow you. Try skipping a line.
- **Add a language.** Add a column such as `Deutsch` or `日本語` and see it appear on phones.
- **Look at how it follows the script.** The logic is in `app/textmatch.py` and
  `app/follower.py`, with tests in `tests/`. Better handling of noisy outdoor sound,
  accents and ad-libs would help every theatre.
- **Design a display for a screen beside the stage.** Odyssey would like one that shows
  two languages together.

## Changing it for your theatre

- Set `THEATRE_NAME`, `PUBLIC_URL` and, if you like, `OWN_DOMAIN`.
- The screens guests see before choosing a language are in French and English, because
  Odyssey's audiences are bilingual. Changing that means editing `app/static/phone.html`
  and `app/static/sign.html`.

`AGENTS.md` lists the design rules and the reasons behind them. Please read it before
changing how captions move: those rules came from testing with real staff and audiences.
It is also written so AI coding helpers can follow it.

## Running the tests

```
pip install -r requirements-dev.txt
python -m pytest -q
```

## Questions, ideas and problems

Please open an [issue](../../issues). To report a security problem privately, see
[SECURITY.md](SECURITY.md). If your theatre tries it, we would love to hear how it went.

## Credits

- The idea and first prototype were tested with
  [Live Surtitles](https://github.com/vdk888/live-surtitles) (MIT licence). This service was
  written separately; it does not include Live Surtitles code. Thank you to its contributors.
- [NoSleep.js](https://github.com/richtr/NoSleep.js), MIT licence, keeps phones awake.
- Fonts: [Atkinson Hyperlegible](https://www.brailleinstitute.org/freefont/) and Space
  Grotesk, SIL Open Font Licence (`app/static/fonts/`).

## Licence

MIT. See [LICENSE](LICENSE). Copyright (c) 2026 Odyssey Theatre. Version 0.1 (pilot); see
[CHANGELOG.md](CHANGELOG.md).
