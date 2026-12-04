# djay view

**djay view** is under **Gig**. It shows what djay Pro's **External Apps** view will leave out of your Serato library: crates djay does not show or shows empty, tracks djay does not list, and, for one crate, cues djay may not show. It only reads. Nothing in Serato, in djay, or in your audio is written.

![djay view listing a Serato Video crate, an empty crate, two hidden tracks, and AIFF cues](images/features/djay-view.png)

Example data. A library has a **Visuals** crate in Serato Video and a **Ghosts** crate whose two tracks have no stored file path. **djay view** lists **Visuals** (djay reads only Serato Library) and **Ghosts** (shows empty), then names the two tracks. Pick a crate with an AIFF that has four cues, and the cue list says djay reading those is not confirmed.

```mermaid
flowchart LR
  library["Serato library"] --> rules["djay 6.0.1 rules"]
  rules --> list["Crates, tracks, and cues djay leaves out"]
```

**All tracks** checks crates and tracks. Click a crate to also read that crate's cues. The rules come from djay Pro 6.0.1 for macOS. A later djay may read more or less.

djay reads rating and play count from Serato. It does not read BPM, colour, label, remixer, or the beatgrid.
