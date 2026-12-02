# Played tonight

<figure>
  <img alt="A crate list with Played tonight on the original and the acapella of the same song." src="images/features/played-tonight.png">
  <figcaption>Example data. Midnight is marked, and the acapella is marked with it.</figcaption>
</figure>

```mermaid
flowchart TD
  mark["Mark played tonight"] --> session["played-tonight.json, beside settings"]
  history["Serato play since local midnight"] --> show["Show the mark"]
  session --> versions["Linked versions"]
  versions --> show
  show --> save["Save played tonight crate"]
  save --> quit["Quit Serato DJ Pro first"]
  quit --> crate["Played tonight under _crateCraft generated"]
  crate --> undo["Undo puts that snapshot back"]
```

**Played tonight** keeps you from playing the same song again as a different version. The mark covers the track you choose and its linked versions: the original, the acapella, the instrumental, a clean or dirty edit, and a radio edit of that same title. A remix with a different title stays out.

The mark also follows a play Serato already recorded today. Today is the local calendar day, from midnight to the next midnight.

1. Open a track in **Crates**, or start it in the player.
2. Click **Mark played tonight**.

The title shows **Played tonight**. Every linked version shows it too. **Clear played tonight** removes that crateCraft mark. A play Serato recorded today stays visible. Serato's play count stays as it was. This step does not write the library, so it works while Serato DJ Pro is open.

The links come from **Find versions** and from a related track whose note is **Version**. Save that link first when the versions are not the same title.

## Save a crate Serato can see

This step writes Serato's library. Quit Serato first.

1. Open the track.
2. Click **Save played tonight crate**.
3. Read the count, then confirm.

The crate is named `Played tonight` and sits under `_crateCraft generated`. It holds the marked tracks and the versions of tracks played since midnight. Click it again when that crate already matches. Nothing changes. An empty list does not write. A crate you made yourself with the same name, outside that folder, is left as it is.

**Undo played tonight crate** puts the library back to the snapshot taken before that write. The session mark stays. History rows are not added, and the play count is not changed.

| System | File |
| --- | --- |
| Mac | `~/Library/Application Support/crateCraft/played-tonight.json` |
| Windows | `%APPDATA%\crateCraft\played-tonight.json` |

That folder is **crateCraft**. It is not `Serato/Library`. [Where Serato data lives](Where-Serato-Data-Lives).
