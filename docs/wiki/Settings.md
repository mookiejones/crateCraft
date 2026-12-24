# Settings

<figure>
  <img alt="Settings with sharing off, and Run setup again, Open logs folder, Copy logs, and Close." src="images/features/settings.png">
  <figcaption>Example data. Sharing is off. This copy has no telemetry keys.</figcaption>
</figure>

```mermaid
flowchart TD
  rail["Settings, bottom of the sidebar"] --> box["Share anonymous usage stats and crash reports"]
  box --> off["Clear: Nothing is sent"]
  box --> on["Ticked: counts and crash reports, only with a key"]
  rail --> theme["Theme: Serato-like, Dark Club, Light, or Classic"]
  theme --> icon["App icon follows the theme, on unless you clear it"]
  rail --> keys["Keyboard shortcuts. Change a key. ? opens this list"]
  rail --> language["Language: Same as the system, English, or Español"]
  rail --> copies["Verified copies before delete, and untrusted volume names"]
  rail --> acoustid["Your AcoustID key. Save AcoustID key. Empty clears it"]
  rail --> again["Run setup again"]
  rail --> logs["Open logs folder, or Copy logs"]
  rail --> about["About: the app version, the library-stays badge, and Copy version"]
  rail --> close["Close"]
```

**Settings** is at the bottom of the left sidebar. It opens as a page in the main area, not a popup. Sharing is off until you turn it on. Track titles, crate names, file paths, and the rows in the library are not usage reports.

Tick **Share anonymous usage stats and crash reports** to turn sharing on. Clear it to turn sharing off.

| Line under the tick | Meaning |
| --- | --- |
| **This copy has no telemetry keys, so nothing is sent either way.** | The choice is saved. This copy has nothing to send. |
| **Anonymous counts and crash reports can be sent.** | Sharing is on, and a key is present. |
| **Nothing is sent.** | Sharing is off. |

What can leave, and only after you choose share and only when a key is present, is a count of an action, a track-count range, the app name, the app version, the operating system, a random install id, and a crash report with file paths removed. Titles, artists, crate names, notes, and paths stay on this computer. The full list is [PRIVACY.md](https://github.com/mookiejones/crateCraft/blob/main/PRIVACY.md).

**Theme** is Serato-like (the default), Dark Club, Light, or Classic. The whole page uses that token set. The sidebar stripe and the icon preview follow it. **App icon follows the theme** is on unless you clear it. On a Mac the Dock icon of the running app changes. On Windows the window and taskbar icon change. The Finder icon and the Windows program icon stay the baked default from launch. On another system the line says the choice is saved for Mac and Windows.

**Keyboard shortcuts** lists Serato DJ Pro defaults. **Change** remaps a live key. **Reset all** restores the defaults. **?** opens this list. The full page is [Keyboard shortcuts](Keyboard-Shortcuts).

**Language** switches the whole page at once. **Same as the system** follows your computer's language. English and Spanish are included.

**Never export** keeps tracks in named crates, folders, or tags out of M3U, Rekordbox, USB stick presets, and refreshable copy crates. A folder uses the stored path from its start, such as `Music/Incoming`. Another spelling of the same file stays out too. The export preview names each track left out and the rule. **Include Never export tracks this time** applies to one export. A renamed or missing crate is named. The library and your own crates stay as they are.

**Verified copies before delete** is how many complete copies must remain before **Prune** or a duplicate-group delete (2 unless you change it, 1 to 9). Unplugged or untrusted drives, and a snapshot whose hash check failed, do not count. **Untrusted volume names** is a comma-separated list of drive names that never count. A unique file delete on Organize files is not gated that way.

**Your AcoustID key** is a password field. **Save AcoustID key** stores it on this computer, or removes it when the field is empty. Until a key is saved, the line under the field says **Add your free AcoustID key.** Nothing is sent until you confirm a lookup. No audio is uploaded. There is no paid plan. The key is not shown again after you save it.

**Run setup again** opens [first-run setup](First-Run-Wizard). **Cancel** there does not forget that setup already finished.

**Open logs folder** says **Opened the logs folder.** or **Couldn't open the logs folder.** **Copy logs** says **Copied the logs.** A long log says **Copied the latest log entries. Older entries were left out.** An empty log says **No log entries yet.** A snackbar that names a file and points at this log is a write that could not put that file back. The full path stays in the log.

**About** shows the version of this copy, such as **v1.4.2**. A badge under that line says **Your library never leaves your machine**. Hover it, or tab to it. The tip says update checks and crash reports are separate, opt-in, and do not upload the library. A cover lookup sends a title and artist only when you ask. **Copy version** puts the version line on the clipboard and the next line says **Copied**. When the version cannot be read, About says **Version unavailable**. The sidebar does not repeat the version.

To check the page rule: reload crateCraft, open developer tools, and read `Content-Security-Policy` on the document. `connect-src` is `'self'` only. That is the desktop stand-in for `connect-src 'none'`. The page may call this computer and may not call another machine. `default-src` is `'self'`, `object-src` is `'none'`, and `base-uri` is `'none'`.

The same settings file remembers the window, the track-list width, the language, the theme, whether the app icon follows that theme, remapped keyboard shortcuts, verified copies before delete, untrusted volume names, that setup finished, and the Rekordbox dialog: Memory cues, Hot loops, Leave third-party cues out, and the key notation. If setup was pointed at a library that is not in the usual folder, `library.json` in that same folder remembers the file. The path stays on this computer.

| System | Settings | Logs |
| --- | --- | --- |
| Mac | `~/Library/Application Support/crateCraft/settings.json` | `~/Library/Logs/crateCraft/` |
| Windows | `%APPDATA%\crateCraft\settings.json` | `%LOCALAPPDATA%\crateCraft\Logs\` |

**crateCraft** is this app's folder. `Serato/Library` is Serato's database. An install from before the rename keeps its old **Serato Library** folder; crateCraft copies it once and leaves the original in place. [Where Serato data lives](Where-Serato-Data-Lives).
