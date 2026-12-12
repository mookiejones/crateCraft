# Privacy

Sharing is off until you turn it on. Setup asks on its own step:

> Share anonymous usage stats and crash reports?

**No, don't share** and **Yes, share** have the same weight. **No, don't share** is first. Esc or **Cancel** closes setup and does not save a sharing choice. Nothing is sent before you choose **Yes, share**, and nothing is sent while the choice stays off. Settings in the sidebar can change it later. If the setup script did not load, the older dialog still focuses **Don't share**, and closing that dialog or pressing Esc saves that decline.

## What can be sent

A report leaves the machine only after you opt in, and only when this copy of the app has a key for that service.

Usage counts go to PostHog. The events are `app_opened`, `library_scanned`, `crate_created`, `backup_made`, `tags_read`, `files_changed`, `related_link_saved`, `related_link_removed`, `related_crate_written`, and `duplicates_merged`. `library_scanned` includes a track-count range such as `100-499`, not the exact number. `files_changed` includes a file-count range, a change type (`rename`, `rename_from_tags`, `move`, `move_folder`, `replace`, `relink`, or `delete`), and, for a replacement, whether cue points were copied (`copied`, `kept`, `skipped`, `unsupported`, or `failed`). It does not include a path or a file name. `related_link_saved` includes `link_direction` set to `one_way` or `two_way`. It does not include a note, a rating, a title, or a path. `duplicates_merged` is only the fact that a duplicate merge finished. It does not include how many tracks moved, which file was kept, or any title or path. Each event includes `app` set to `crateCraft`, the app version (the same string as `GET /api/version`), and the operating system. Crash reports use that same version as the Sentry release. The PostHog library also attaches its own Python and library version fields. GeoIP is disabled.

Crash reports go to Sentry. A report is the exception type and a stack trace. The tag `app` is `crateCraft`. A file path in that report is replaced with `[path]`. A Python file is kept as its name only, such as `server.py`. The machine hostname is not sent. Request bodies and local variables are not sent.

The install is identified by a random id created when you save a choice. That id is not your name, and it is not a Serato account.

## Update check

The app can tell you when a newer release is on GitHub. That check is **off** until you turn it on. Setup asks **Check for new versions?** on its own step, with **No, don't check** first, and Settings has **Check GitHub for a newer version once a day**. While it is off, or before you have answered, the app does not contact GitHub. If setup cannot read the current choice, it does not ask, and the check stays off.

When it is on, the Python process asks `https://api.github.com/repos/mookiejones/crateCraft/releases` at most once every 24 hours. GitHub sees your IP address and a User-Agent of `crateCraft/<version>`. Nothing else is sent: no install id, no path, no track, crate, or library data. Only each release's tag, its pre-release and draft flags, and its page address are kept. Pre-releases are offered only if you opt in. A version you skip is not offered again. **Download** opens that release's page on github.com in your browser; the app does not download or install anything itself.

The choice, the skipped version, and the last answer are stored in `updates.json` beside `settings.json`. They stay on this machine.

## Album art lookup

**Find art** on Overview asks MusicBrainz for recordings that match the track title and artist, then fetches a cover from Cover Art Archive. Those hosts see your IP address, a User-Agent of `crateCraft/<version>`, and the search text. Cover URLs are built from a MusicBrainz release id; the app does not follow a cover URL supplied by the client. Covers are written into the audio file on this machine. The lookup is not a usage report and does not use PostHog or Sentry.

## AcoustID key

**Your AcoustID key** in Settings is optional. It stays in `settings.json` on this computer. The page can say that a key is saved. It does not show the key, and `GET /api/settings` does not return it. **Save the saved key** on Backups starts off. When you check it, that backup also stores the key on this computer. A restore receipt and a restore note do not include the key. A key typed into the note is removed before the note is stored. Those files stay beside settings. They are not uploaded.

A lookup sends that key to AcoustID (`https://api.acoustid.org`) only after you confirm. The request also sends a fingerprint string you already have, and a duration when one was supplied. No audio is uploaded. Crash reports and anonymous stats do not include the key. Recording ids from a confirmed lookup stay in `acoustid-cache.json` beside settings. They are not a usage report. There is no paid AcoustID plan.

## What is never sent

Track titles, artists, crate names, file paths, playlist text, and the rows in `master.sqlite` are not usage properties. The page does not load a PostHog or Sentry script. Reports leave from the Python process only.

Settings → About shows **Your library never leaves your machine**. The tip says update checks and crash reports are separate, opt-in, and do not upload the library. The page's `Content-Security-Policy` uses `connect-src 'self'`, so the browser may call this computer and may not call another machine. That does not upload `master.sqlite`. A cover lookup still sends a title and artist only when you ask.

**Backup Mac** can send selected crates and their audio to another computer running crateCraft on the same local network. The browser still only talks to this computer. The app opens that connection after you confirm a preview. It is a one-time staged copy. It does not start a sync, and it does not upload the library to a cloud account. Adding those crates on the receiving computer writes that computer's library only after a separate confirm, and only while Serato is quit.

A missing `SENTRY_DSN` keeps crash reports off even after you opt in. A missing `POSTHOG_KEY` keeps usage counts off. `POSTHOG_HOST` defaults to `https://us.i.posthog.com` when a project key is set and no host is configured.

## Where the choice is stored

| System | Settings | Logs |
|--------|----------|------|
| macOS | `~/Library/Application Support/crateCraft/settings.json`, `library.json`, `related.sqlite`, and `preset-crates.json` | `~/Library/Logs/crateCraft/` |
| Windows | `%APPDATA%\crateCraft\settings.json`, `library.json`, `related.sqlite`, and `preset-crates.json` | `%LOCALAPPDATA%\crateCraft\Logs\` |
| Linux | `$XDG_CONFIG_HOME/cratecraft/settings.json`, `library.json`, `related.sqlite`, and `preset-crates.json`, or `~/.config/cratecraft/` | `$XDG_STATE_HOME/cratecraft/logs`, or `~/.local/state/cratecraft/logs` |

`settings.json` also stores the Rekordbox dialog choices: whether hot loops and memory cues are on, and which key notation was chosen. It can also store your optional AcoustID user key. Those choices are not sent. The key is sent only to AcoustID when you confirm a lookup, as described above. `acoustid-cache.json` in that same folder stores recording ids from those lookups. It stays on this machine.

Gig checklist notes and manual ticks are `gig-checklist.json` in that same folder. They stay on this machine and are not uploaded. The checklist does not send the library or a stick anywhere.

`library.json` is written only when setup is pointed at a library that is not in the usual folder. It stores that file's path. The path stays on this machine. It is not a usage report. `settings.json` does not include it.

`related.sqlite` stores which tracks you marked as going well together, including file paths, titles, artists, lengths, notes, and ratings. That file stays on this machine. It is not a usage report. The schema is in [docs/related-tracks.md](docs/related-tracks.md).

The log file is `cratecraft.log`. It rotates at 1 MiB and keeps three older files. Logs stay on this machine. They can include the path of the library database. They are not uploaded. Settings has **Open logs folder** and **Copy logs**.

`preset-crates.json` remembers which crates were made from a crate preset: the library file's path, the crate id and added time, and the preset (key, BPM range, or months, and the crate it is limited to). It stays on this machine. It is not a usage report.

**Help** can open your browser to a new GitHub issue that you review and submit yourself. The app does not post the issue and does not call the GitHub API. The form can include the app version, commit, operating system, Python version, Serato version and build, and whether Protect Library is on. Your home folder is written as `~`. Track and crate names from the log are left out unless you tick that box. If the link would be too long, the text is copied instead of opened.


Each library write and each restore appends one JSON line to `operations.jsonl` under the app data folder (`write-checks` inside the same directory as `settings.json`). It is not written beside `master.sqlite`. That line names the operation, a crate, track, or file name, or a snapshot id, the files that were snapshotted, and whether the change was checked or put back. A file outside the library folder is stored as its name only. The Snapshots page reads that file on this computer. The line stays on this machine. It is not a usage report, and it is not uploaded.

## Release builds

A tagged release writes `SENTRY_DSN`, `POSTHOG_KEY`, and `POSTHOG_HOST` from GitHub Actions secrets into `_build_config.py` before the app is frozen. A manual run of that workflow does not. An empty secret leaves that service off. The copy of `_build_config.py` in git is empty, and a build from source uses that empty file. Do not commit a filled-in key file.

Those values are client keys. They end up inside the unsigned build. They do not grant access to the Serato library. For a local run, set the same variable names in the environment. An environment value overrides the baked file.
