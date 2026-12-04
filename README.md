# SecondBrain

A local-first Windows desktop workspace for shifts, notes, tasks, and Gmail,
built with PySide6 and SQLite.

## What is included

- A polished, clickable dashboard with task quick-capture, a weekly shift
  overview, and task, note, and new-email previews.
- A weekly shift planner with manual entry, overnight shift support, and
  estimated earnings based on the saved hourly rate.
- Optional on-device schedule-image text recognition with editable, reviewable
  shift suggestions.
- Dedicated searchable Notes and Tasks pages.
- A full month Calendar tab with a theme-aware today highlight, daily agenda,
  editable local events, and read-only `.ics` imports.
- A local Focus page with work/break timers, task pairing, and saved session
  counts.
- Manual text import/export for transferring notes to and from iCloud Notes,
  plus a shortcut to open iCloud Notes in your browser.
- An on-dashboard editor for reordering, hiding, resizing, and adding supported
  widgets, plus current weather and a six-hour forecast for a user-entered city.
- Reorderable sidebar navigation, saved per local Windows profile.
- Gmail inbox access through Google's OAuth consent screen and read-only Gmail
  API scope, with a dashboard count of messages received since the prior launch.
- A Spotify Web API Music page for current playback, search, queue, and private
  playlist additions. Apple Music is not connected.
- Collapsible, reorderable icon navigation, eleven curated color palettes,
  shareable Community themes, and a configurable startup page. Theme changes
  apply immediately; page changes and sidebar collapse use brief animations.
- Task and note searches filter cached records after typing pauses, avoiding
  database reads and full list rebuilds for every keystroke.
- SQLite backups and restores for your local app data.
- The supplied SecondBrain logo in the desktop app.
- A confirmed reset action for clearing the local profile and Google/Spotify
  sign-in.

The old keyword-based Assistant page is no longer shown. It was not an AI
assistant and could not safely take actions in connected services.

## Install and run

```powershell
python -m pip install -r requirements.txt
python main.py
```

## Gmail setup

SecondBrain is a native Desktop app. It opens Google's consent screen in your
system browser, uses authorization code + PKCE, and receives the redirect on a
temporary loopback listener bound to `127.0.0.1`. The operating system chooses
the port at runtime, so no fixed redirect URI needs to be registered for the
Desktop OAuth client.

In Google Cloud:

1. Enable the **Gmail API** for the project that owns the OAuth client.
2. Complete **Google Auth Platform → Branding** with an app name, support email,
   and developer contact.
3. Under **Audience**, choose **External** for a personal Gmail account and add
   that account as a test user. Use **Internal** only for an organization-only
   Workspace app.
4. Under **Data Access**, request only
   `https://www.googleapis.com/auth/gmail.readonly`.
5. Confirm the supplied client ID is a **Desktop app** client. Do not create a
   Web application client or add a static redirect URI.

SecondBrain uses the Desktop client's authorization-code flow with PKCE. The
Google token endpoint for this client is rejecting token exchanges without its
client secret. In Google Cloud, open **APIs & Services → Credentials**, select
your Desktop OAuth client, and download its JSON credentials. Keep that file
private and out of the project. On the first Gmail connection, enter the
`client_secret` from that file in the app's password prompt. SecondBrain saves
it in Windows Credential Manager for your Windows user, so you do not need to
enter it each time you launch the app.

Alternatively, you can set it in the PowerShell session before running:

```powershell
$env:GOOGLE_CLIENT_SECRET = "<client_secret from the downloaded JSON>"
python main.py
```

Do not paste the secret into chat, source code, or a committed `.env` file.
Google classifies desktop apps as public clients: Credential Manager protects
the value at rest for your Windows account, but no client secret embedded in or
used by a desktop app can be kept confidential from someone who controls that
computer. OAuth tokens are also stored per Windows user in Windows Credential
Manager. Once Gmail is connected, normal app launches do not require entering
the client secret again.

OAuth credentials are stored per Windows user in Windows Credential Manager.
Message headers and snippets are cached locally; email bodies are fetched only
when opened. At startup, SecondBrain checks Gmail for messages received since
the previous app launch. It uses Gmail's `after:` query and stores only matching
headers; the dashboard lists up to three new messages. To limit Gmail API quota
use, manual inbox sync fetches metadata in pages of 25; use **Load older
messages** in the Email page to continue through the inbox. If Google reports a
per-minute quota error, wait about a minute and sync again. Disconnect removes
the local credential and asks Google to revoke access. SecondBrain does not send
email.

## Spotify Music setup

The Music page connects to Spotify through the Web API. The Spotify Client ID is
a public application identifier and is configured in SecondBrain; never send or
add a Spotify Client Secret. This native desktop app uses Authorization Code
with PKCE, which does not require a client secret or Spotify SDK. Spotify access
tokens are saved per Windows user in Windows Credential Manager.

In the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard):

1. Create an app and open **Edit Settings**.
2. Add this exact Redirect URI:
   `http://127.0.0.1:8888/callback`. Do not change it to `localhost`.
3. Select **Web API**. The app does not use the Web Playback SDK, Ads API, iOS,
   or Android SDKs.
4. Agree to Spotify's terms and save the app settings.

The Web API scopes are limited to reading current playback, controlling an
active Spotify device, reading private playlists, and adding tracks to private
playlists. Spotify's Web API controls a Spotify device; it does not stream audio
inside SecondBrain. Playback controls and queueing require an active Spotify
device and Spotify Premium. Disconnect removes the saved local tokens; to also
revoke the app's permission, remove SecondBrain from your Spotify account's
connected-app settings. Apple Music would require a separate MusicKit
integration.

While an external consent screen is in **Testing**, Google-issued refresh
tokens for Gmail scopes expire after seven days, so you may need to reconnect
weekly. Publishing to users outside the test list may require Google OAuth
verification for the restricted Gmail scope.

## Notes transfer

iCloud Notes does not provide a supported public API for direct syncing from
this desktop app. **Open iCloud Notes** launches Apple's Notes website in your
default browser; SecondBrain does not collect your Apple password or read the
website's contents. Use **Export for iCloud** to create one `.txt` file per
note, then copy/paste their contents into iCloud Notes. Use **Import text notes**
to bring `.txt` files into SecondBrain; already-present identical notes are
skipped. This is manual transfer, not automatic two-way synchronization.

## Calendar

The Calendar tab uses a themed month grid, highlights today, and shows the
selected day's agenda. Local events support all-day dates, location, a web link,
reminders, and an optional color; they can be edited, removed, and exported as
iCalendar `.ics` files. Imported `.ics` files and web calendar feeds are
read-only, and recurring iCalendar events are expanded as the visible month
changes. Use **Add feed URL** to add a `webcal://` or HTTPS iCalendar feed; feeds
are refreshed manually and cached locally. Private feed URLs are stored in
Windows Credential Manager, not in the database or backups. Feed addresses are
upgraded to HTTPS, must resolve to public internet addresses, and redirects are
not followed. Native Apple/Google sign-in is not implemented.

The **Subscriptions** tab tracks monthly charges. Enter the first bill date and
amount; active charges repeat on that calendar day, using the last day of a
shorter month when needed. Subscriptions can be paused, resumed, edited, or
deleted. CSV import/export supports both the app's `name,amount,first_due_date,active`
format and Orbit Subscription Export files. Orbit rows import their name, USD
price, monthly billing cycle, purchase date, and archived state. The purchase
date is used as the recurring bill-day anchor; review first-bill dates for any
free-trial entries. The app's CSV amount values are in dollars and dates use
`YYYY-MM-DD`; its `active` column is optional when importing.

## Weather

Enter a city, state (for example, `Denison, TX`), or postal code and choose
Fahrenheit or Celsius under **Settings → Weather**. The dashboard fetches
current conditions and the next
six hourly forecasts from [Open-Meteo](https://open-meteo.com/) after geocoding
the location; the location is sent to that service, and Windows location access
is not used. Weather data is cached in memory for 20 minutes. The dashboard's
**Edit dashboard** button exposes controls on the dashboard to reorder widgets,
hide/show them, set each widget's width and height independently, and add
supported widgets. Choose half/full width and small/medium/large height;
older saved widget sizes are migrated automatically. Changes save automatically.
**Edit tabs** at the bottom of the sidebar reorders navigation; both layouts are
saved in the local profile.

Under **Settings → Community themes**, create a named palette, edit its text,
background, surface, border, button, and accent colors, and save it as a
shareable JSON file. Import another theme file or open the local `community
themes` folder to share files. Theme files contain validated color data only;
they do not execute code.

## Local data and backups

New data is saved in `%LOCALAPPDATA%\SecondBrain\data\secondbrain.db`; the
directory and database are created automatically. On first launch after this
update, an existing database at the previous `Documents\data` location is copied
into the new per-Windows-user data folder and left intact at the old location.
Each Windows account gets a separate local database and credential vault.

Use **Settings → Local data & backups** to create or restore a SQLite backup.
Backups contain notes, tasks, calendar events, subscriptions and cached
imported calendars, shifts, schedule images, preferences, and cached email
previews, but never OAuth tokens or private calendar feed URLs.
Each person should connect their own Google account on their Windows profile.
**Reset all personal data** clears the active local profile, including calendar
events, subscriptions, and imported calendars, and removes saved Google and
Spotify sign-ins after confirmation; backup files created elsewhere are
intentionally left untouched.

## Shift planner and local OCR

The Shifts page is the second navigation item. Add shifts manually or select a
schedule image and use **Read image locally**. The image and recognized text
stay in the local profile database and are included in app backups. OCR
suggestions must be reviewed before they are added. For weekly grid schedules,
the importer locates the configured name, reads each weekday cell on that row,
and uses the printed week range when available. Cells without two recognizable
times are skipped rather than guessed. Schedules with other layouts can still
be entered manually.

Image recognition uses the local Tesseract OCR application. Install the Windows
build from the [UB Mannheim Tesseract page](https://github.com/UB-Mannheim/tesseract/wiki),
ensure `tesseract.exe` is on PATH (or installed in its default Program Files
folder), then restart SecondBrain. The Python wrapper and Pillow are installed
with `requirements.txt`; without the Tesseract application, manual shift entry
continues to work and image OCR reports a setup message. No schedule images are
sent to a cloud service. The estimate uses the current saved hourly wage,
deducts no breaks, and treats the week as Monday through Sunday. GroupMe is not
connected; the current workflow is local/manual as requested.
